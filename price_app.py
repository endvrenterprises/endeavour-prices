import streamlit as st
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import requests
from bs4 import BeautifulSoup
import re
from urllib.parse import urlparse
import html

# --- PAGE SETUP ---
st.set_page_config(page_title="Endeavour Price Comparator", page_icon="🛍️", layout="wide")
st.title("🛍️ Endeavour Price Comparator")

# --- GOOGLE SHEETS CONNECTION ---
# We use caching so we don't spam Google with requests every second
@st.cache_resource
def get_google_sheet():
    # Define the scope (permissions)
    scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
    
    # Load credentials from secrets.toml
    creds = ServiceAccountCredentials.from_json_keyfile_dict(dict(st.secrets["gcp_service_account"]), scope)
    client = gspread.authorize(creds)
    
    # Open the sheet by name
    sheet = client.open("Endeavour Database").sheet1
    return sheet

# --- DATA FUNCTIONS ---

def load_data():
    try:
        sheet = get_google_sheet()
        data = sheet.get_all_records()
        
        if not data:
            return pd.DataFrame(columns=['product', 'price', 'store', 'is_local', 'url', 'needs_review'])
            
        df = pd.DataFrame(data)
        
        # Ensure correct types
        df['price'] = pd.to_numeric(df['price'], errors='coerce').fillna(0.00)
        
        # Handle Boolean columns (Google Sheets saves TRUE as text 'TRUE')
        if 'needs_review' in df.columns:
            df['needs_review'] = df['needs_review'].astype(str).str.upper() == 'TRUE'
        else:
            df['needs_review'] = False
            
        if 'is_local' in df.columns:
            df['is_local'] = df['is_local'].astype(str).str.upper() == 'TRUE'
            
        return df
    except Exception as e:
        st.error(f"Error connecting to Google Sheets: {e}")
        return pd.DataFrame()

def save_data(dataframe):
    try:
        sheet = get_google_sheet()
        
        # Formatting for Google Sheets
        dataframe['price'] = dataframe['price'].round(2)
        # Convert Booleans to strings for Sheets
        dataframe['needs_review'] = dataframe['needs_review'].astype(str).str.upper()
        dataframe['is_local'] = dataframe['is_local'].astype(str).str.upper()
        
        # CLEAR sheet and UPDATE with new data
        sheet.clear()
        # Update headers
        sheet.append_row(dataframe.columns.tolist())
        # Update data
        sheet.append_rows(dataframe.values.tolist())
        
        # Clear Streamlit cache so we see changes immediately
        st.cache_data.clear()
        return True
    except Exception as e:
        st.error(f"Error saving to Google Sheets: {e}")
        return False

# --- SCRAPER LOGIC (UNCHANGED) ---
def extract_store_from_url(url):
    try:
        domain = urlparse(url).netloc
        domain = domain.replace("www.", "").split('.')[0]
        return domain.capitalize()
    except:
        return "Unknown Store"

def bulk_scrape_url(url):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36"}
    found_items = []
    store_name = extract_store_from_url(url)
    logs = []
    try:
        response = requests.get(url, headers=headers, timeout=10)
        logs.append(f"Status Code: {response.status_code}")
        if response.status_code == 200:
            found_items, debug_msg = parse_html_logic(response.content, store_name, url)
            if not found_items: logs.append(debug_msg)
        else:
            logs.append("❌ Website blocked the scanner.")
    except Exception as e:
        logs.append(f"Error: {e}")
    return found_items, logs

def parse_html_logic(raw_input, store_name, source_url, debug=False):
    found_items = []
    if isinstance(raw_input, bytes): text_content = raw_input.decode('utf-8', errors='ignore')
    else: text_content = str(raw_input)
    text_content = html.unescape(text_content)
    
    if debug: st.write(f"DEBUG: Scanned {len(text_content)} chars.")

    # Strategy 1: HTML
    try:
        soup = BeautifulSoup(text_content, 'html.parser')
        price_nodes = soup.find_all(string=re.compile("£"))
        for node in price_nodes:
            price_str = node.strip()
            match = re.search(r"£\s*(\d+\.\d{2})", price_str)
            if match:
                price_val = float(match.group(1))
                name = "Unknown"
                parent = node.parent
                for _ in range(3):
                    if parent:
                        if parent.name == 'a': name = parent.get_text(strip=True)
                        elif parent.find('a'): name = parent.find('a').get_text(strip=True)
                        elif parent.name in ['h3','h4','span','div']: name = parent.get_text(strip=True)
                        parent = parent.parent
                        if name != "Unknown": break
                name = re.sub(r"£\s*\d+\.\d{2}", "", name).strip()
                if len(name)>60: name = name[:60]+"..."
                if price_val > 0 and len(name) > 2 and "subtotal" not in name.lower():
                    found_items.append({'product': name, 'price': price_val, 'store': store_name, 'is_local': False, 'url': source_url, 'needs_review': True})
    except: pass

    # Strategy 2: Text Scan
    if len(found_items) == 0:
        clean_text = soup.get_text("\n") if 'soup' in locals() else text_content
        for line in clean_text.split('\n'):
            line = line.strip()
            match = re.search(r"£\s*(\d+\.\d{2})", line)
            if match:
                price_val = float(match.group(1))
                name = line.replace(match.group(0), "").strip()
                if len(name) > 2 and "total" not in name.lower():
                    found_items.append({'product': name, 'price': price_val, 'store': store_name, 'is_local': False, 'url': source_url, 'needs_review': True})
    return found_items, "Scan complete"

# --- SESSION STATE ---
if 'logged_in' not in st.session_state: st.session_state['logged_in'] = False

# --- TABS ---
tab1, tab2 = st.tabs(["🔍 Public Search", "🔒 Admin Panel"])

# ==========================================
# TAB 1: DASHBOARD
# ==========================================
with tab1:
    df = load_data()
    if not df.empty and 'needs_review' in df.columns:
        public_df = df[df['needs_review'] == False]
        
        if not public_df.empty:
            public_df.columns = public_df.columns.str.strip().str.lower()
            with st.expander("Filter Options"):
                c1, c2 = st.columns(2)
                all_stores = public_df['store'].unique().tolist()
                selected_stores = c1.multiselect("Select Stores", all_stores, default=all_stores)
                local_only = c2.checkbox("Show Local Stores Only")

            st.divider()
            query = st.text_input("Find an item:", placeholder="e.g. Milk...")

            if query:
                res = public_df[public_df['product'].str.contains(query, case=False, na=False)]
                res = res[res['store'].isin(selected_stores)]
                if local_only: res = res[res['is_local'] == True]

                if not res.empty:
                    res = res.sort_values("price")
                    low = res.iloc[0]['price']; high = res.iloc[-1]['price']; savings = high - low
                    m1, m2, m3 = st.columns(3)
                    m1.metric("Best", f"£{low:.2f}"); m2.metric("High", f"£{high:.2f}"); m3.metric("Save", f"£{savings:.2f}")
                    st.divider()
                    
                    c1, c2 = st.columns([1, 2])
                    with c1:
                        st.subheader("🏆 Winner")
                        best = res.iloc[0]
                        st.info(f"**{best['store']}**")
                        st.write(f"# £{best['price']:.2f}")
                        link = best['url'] if str(best['url']).startswith('http') else "#"
                        st.link_button("Go to Store", link)
                    with c2:
                        st.bar_chart(res, x="store", y="price", color="#ff4b4b")
                    
                    st.write("### Full List")
                    st.dataframe(res[['product', 'price', 'store', 'url']], use_container_width=True, hide_index=True, column_config={"price": st.column_config.NumberColumn("Price", format="£%.2f"), "url": st.column_config.LinkColumn("Link")})
                else: st.warning("No matches.")
        else: st.info("Database is connected but has no approved items.")
    else: st.info("Connected to Google Sheets! Add items in Admin.")

# ==========================================
# TAB 2: ADMIN PANEL
# ==========================================
with tab2:
    if not st.session_state['logged_in']:
        user = st.text_input("Username"); pwd = st.text_input("Password", type="password")
        if st.button("Login") and user=="admin" and pwd=="admin": st.session_state['logged_in'] = True; st.rerun()
    else:
        st.success("Admin Mode (Google Sheets Connected)")
        if st.button("Logout"): st.session_state['logged_in'] = False; st.rerun()
        st.divider()

        st.subheader("📥 Import Prices")
        c1, c2 = st.columns(2)
        with c1:
            with st.container(border=True):
                st.write("### 🕷️ Method A: Auto-URL")
                url_in = st.text_input("Category URL")
                if st.button("🚀 Scan URL"):
                    with st.spinner("Scanning..."):
                        items, logs = bulk_scrape_url(url_in)
                        if items:
                            save_data(pd.concat([load_data(), pd.DataFrame(items)], ignore_index=True))
                            st.success(f"Found {len(items)} items!")
                            st.rerun()
                        else: st.error("No items found.")
        with c2:
            with st.container(border=True):
                st.write("### 💻 Method B: Paste HTML")
                store_in = st.text_input("Store Name", placeholder="e.g. Tesco")
                html_in = st.text_area("Paste HTML Here", height=100, max_chars=1000000)
                debug_mode = st.checkbox("Show Debug Info")
                if st.button("🧬 Parse HTML"):
                    if html_in and store_in:
                        items, msg = parse_html_logic(html_in, store_in, "HTML Paste", debug=debug_mode)
                        if items:
                            save_data(pd.concat([load_data(), pd.DataFrame(items)], ignore_index=True))
                            st.success(f"Found {len(items)} items!"); st.rerun()
                        else: st.warning("No prices found.")

        st.divider()
        st.subheader("🛠️ Database Management")
        admin_df = load_data()
        
        if not admin_df.empty:
            admin_df['is_ready'] = ~admin_df['needs_review']
            bad_rows = admin_df[admin_df['is_ready'] == False].copy()
            if not bad_rows.empty:
                st.error(f"🔴 Action Required ({len(bad_rows)})")
                cb, cd = st.columns([1,4])
                if cb.button("⚡ Approve ALL"):
                    admin_df.loc[admin_df['needs_review'] == True, 'needs_review'] = False
                    save_data(admin_df); st.success("Approved!"); st.rerun()
                
                edited_bad = st.data_editor(bad_rows, key="bad_editor", num_rows="dynamic", use_container_width=True, column_config={"is_ready": st.column_config.CheckboxColumn("Ready?"), "product": st.column_config.TextColumn("Product"), "price": st.column_config.NumberColumn("Price", format="£%.2f"), "url": st.column_config.LinkColumn("Link"), "needs_review": None, "is_local": None})
                if st.button("💾 Save Red Zone"):
                    edited_bad['needs_review'] = ~edited_bad['is_ready']
                    final_bad = edited_bad.drop(columns=['is_ready'])
                    good_orig = admin_df[admin_df['needs_review'] == False].drop(columns=['is_ready'])
                    save_data(pd.concat([good_orig, final_bad], ignore_index=True)); st.success("Updated!"); st.rerun()
            else: st.success("✅ No pending reviews.")

            st.markdown("---")
            good_rows = admin_df[admin_df['is_ready'] == True].copy()
            with st.expander(f"🟢 Live Database ({len(good_rows)})"):
                edited_good = st.data_editor(good_rows, key="good_editor", num_rows="dynamic", use_container_width=True, column_config={"is_ready": st.column_config.CheckboxColumn("Ready?"), "product": st.column_config.TextColumn("Product"), "price": st.column_config.NumberColumn("Price", format="£%.2f"), "url": st.column_config.LinkColumn("Link"), "needs_review": None})
                if st.button("💾 Save Live DB"):
                    edited_good['needs_review'] = ~edited_good['is_ready']
                    final_good = edited_good.drop(columns=['is_ready'])
                    bad_orig = admin_df[admin_df['needs_review'] == True].drop(columns=['is_ready'])
                    save_data(pd.concat([bad_orig, final_good], ignore_index=True)); st.success("Updated!"); st.rerun()
