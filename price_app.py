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
# ==========================================
# 🌗 DARK MODE TOGGLE 
# ==========================================
with st.sidebar:
    st.write("---") # Visual separator
    dark_mode = st.toggle("🌙 Dark Mode", value=False)

if dark_mode:
    # This CSS forces the app into a Dark Theme visually
    st.markdown("""
    <style>
        /* Main Background */
        .stApp {
            background-color: #0E1117;
            color: #FAFAFA;
        }
        /* Sidebar Background */
        [data-testid="stSidebar"] {
            background-color: #262730;
        }
        /* Input Fields (Text boxes, number inputs) */
        .stTextInput input, .stNumberInput input, .stSelectbox, .stTextArea textarea {
            background-color: #262730 !important;
            color: white !important;
            border-color: #4b4b4b !important;
        }
        /* Tables */
        .dataframe {
            color: white !important; 
        }
    </style>
    """, unsafe_allow_html=True)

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
# TAB 1: PUBLIC VIEW (With Best Deal Highlight)
# ==========================================
with tab1:
    df = load_data()
    if not df.empty and 'needs_review' in df.columns:
        public_df = df[df['needs_review'] == False]
        public_df.columns = public_df.columns.str.strip().str.lower()
        
        # --- BASKET SESSION ---
        if 'basket' not in st.session_state: st.session_state['basket'] = []

        # --- SIDEBAR BASKET ---
        with st.sidebar:
            st.header("🛒 Basket")
            if st.session_state['basket']:
                total = sum(i['price'] for i in st.session_state['basket'])
                st.metric("Total Cost", f"£{total:.2f}")
                
                with st.expander("See Items"):
                    for item in st.session_state['basket']:
                        st.caption(f"{item['product']} - £{item['price']} ({item['store']})")
                
                if st.button("🗑️ Empty Basket"):
                    st.session_state['basket'] = []
                    st.rerun()
            else:
                st.info("Empty")

        # --- SEARCH UI ---
        col_search, col_filter = st.columns([3, 1])
        query = col_search.text_input("Find an item:", placeholder="e.g. Milk...")
        
        with col_filter.popover("Filters"):
            stores = public_df['store'].unique().tolist()
            sel_stores = st.multiselect("Stores", stores, default=stores)
            local = st.checkbox("Local Only")

        if query:
            res = public_df[public_df['product'].str.contains(query, case=False, na=False)]
            res = res[res['store'].isin(sel_stores)]
            if local: res = res[res['is_local'] == True]

            if not res.empty:
                res = res.sort_values("price")
                best_price = res.iloc[0]['price'] # Get the lowest price number
                
                # Winner Banner
                st.success(f"🏆 Best Price: **£{best_price:.2f}** at **{res.iloc[0]['store']}**")
                st.divider()

                # --- RESULTS LIST WITH HIGHLIGHTS ---
                for index, row in res.iterrows():
                    # Create a container for each row
                    c_name, c_price, c_store, c_btn = st.columns([3, 1.5, 2, 2])
                    
                    # 1. Product Name
                    c_name.write(f"**{row['product']}**")
                    
                    # 2. Price (Green if best, normal if not)
                    if row['price'] == best_price:
                        c_price.markdown(f":green[**£{row['price']:.2f}**]")
                    else:
                        c_price.write(f"£{row['price']:.2f}")
                        
                    # 3. Store Name
                    c_store.caption(row['store'])
                    
                    # 4. The Button (Highlight the winner!)
                    btn_key = f"add_{index}_{row['store']}"
                    
                    if row['price'] == best_price:
                        # PRIMARY BUTTON for the winner (Red/Filled)
                        if c_btn.button("⭐ Add Best Deal", key=btn_key, type="primary"):
                            st.session_state['basket'].append(row.to_dict())
                            st.toast(f"Saved £{row['price']} deal!")
                            st.rerun()
                    else:
                        # SECONDARY BUTTON for others (Grey/Outline)
                        if c_btn.button("➕ Add", key=btn_key):
                            st.session_state['basket'].append(row.to_dict())
                            st.toast("Added to basket")
                            st.rerun()
                            
            else:
                st.warning("No matches.")
                
        # --- BASKET ANALYSIS ---
        if st.session_state['basket']:
            st.divider()
            st.subheader("📊 Spending Analysis")
            basket_df = pd.DataFrame(st.session_state['basket'])
            
            # Show breakdown by store
            if not basket_df.empty:
                c_chart, c_stats = st.columns([2, 1])
                
                with c_chart:
                    store_totals = basket_df.groupby("store")['price'].sum().sort_values()
                    st.bar_chart(store_totals, color="#ff4b4b")
                
                with c_stats:
                    top_store = store_totals.idxmin()
                    top_price = store_totals.min()
                    st.success(f"💰 **{top_store}** is your cheapest store so far!")
                    st.metric("Running Total", f"£{top_price:.2f}")

    else:
        st.info("Database is empty or loading...")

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
        st.subheader("🛠️ Database M anagement")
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
