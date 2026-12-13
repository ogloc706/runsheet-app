import streamlit as st
import pandas as pd
import re
import os
import io
import zipfile
import pypdf
import urllib.parse
from fpdf import FPDF

try:
    from streamlit_sortables import sort_items
    HAS_SORTABLES = True
except ImportError:
    HAS_SORTABLES = False

# ==========================================
# CONFIGURATION — PASTE YOUR GOOGLE SHEET LINK HERE
# ==========================================
# 1. Create a Google Sheet with tabs named: Wellington, Christchurch, Auckland
# 2. Share -> General Access -> "Anyone with the link" (Viewer)
# 3. Paste the full URL between the quotes below:
GOOGLE_SHEET_URL = "https://docs.google.com/spreadsheets/d/1KqJvpl6Lm-q5XpKPFmpwM6-6c-wxCMjYNVgC9Ro8kpc/edit?usp=sharing"

CITIES = ["Wellington", "Christchurch", "Auckland"]

st.set_page_config(page_title="Run Sheet & Washup Optimizer", layout="wide")


# ==========================================
# SHARED HELPER FUNCTIONS
# ==========================================

def extract_pdf_text(uploaded_file):
    uploaded_file.seek(0)
    reader = pypdf.PdfReader(io.BytesIO(uploaded_file.read()))
    return "\n".join([page.extract_text() or "" for page in reader.pages])


def clean_txt(s):
    if not isinstance(s, str):
        s = str(s)
    replacements = {
        '—': '-', '–': '-', '’': "'", '‘': "'",
        '“': '"', '”': '"', '…': '...', '🚨': '[!]',
        '⚠️': '[!]', '\xa0': ' '
    }
    for orig, repl in replacements.items():
        s = s.replace(orig, repl)
    return s.encode('latin-1', 'replace').decode('latin-1')


def safe_int(val, default=1):
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return default


def is_a0_or_super_a0(job):
    """Returns True if the job is an A0 or Super A0 poster."""
    size_l = str(job.get('size', '')).lower()
    media_l = str(job.get('media', '')).lower()
    return ('a0' in size_l or 'super' in size_l or 'a0' in media_l or 'super' in media_l)


@st.cache_data(ttl=300)
def load_google_sheet_tab(sheet_url, tab_name):
    """Loads a specific tab from a public/link-shared Google Sheet as a DataFrame."""
    match = re.search(r'/d/([a-zA-Z0-9-_]+)', sheet_url)
    if not match:
        raise ValueError("Invalid Google Sheet URL. Make sure it contains '/d/...'")
    sheet_id = match.group(1)
    encoded_tab = urllib.parse.quote(tab_name)
    csv_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&sheet={encoded_tab}"
    return pd.read_csv(csv_url)


def show_paste_help(title, image_prefix, fallback_steps):
    """Displays all matching screenshots in order (case-insensitive), plus text steps."""
    with st.expander(f"📸 Need help finding this in Paste? ({title})", expanded=False):
        for step in fallback_steps:
            st.markdown(f"- {step}")

        matched_images = []
        if os.path.isdir("images"):
            for fname in os.listdir("images"):
                lower_name = fname.lower()
                if lower_name.startswith(image_prefix.lower()) and lower_name.endswith((".png", ".jpg", ".jpeg")):
                    matched_images.append(os.path.join("images", fname))
        matched_images = sorted(matched_images)

        if matched_images:
            for idx, img_path in enumerate(matched_images, start=1):
                st.image(img_path, caption=f"Step {idx}", use_container_width=True)
        else:
            st.caption(f"*(Admin tip: Upload screenshots named `images/{image_prefix}_1.png`, `images/{image_prefix}_2.png`, etc. to GitHub to display them here automatically.)*")


def detect_csv_columns(df):
    code_col = next((c for c in df.columns if str(c).strip().lower() in ['code', 'site code', 'sitecode', 'site_code', 'id']), df.columns[1])
    coding_col = next((c for c in df.columns if str(c).strip().lower() in ['coding', 'code order', 'order', 'sequence', 'rank', 'route']), df.columns[-2])
    territory_col = next((c for c in df.columns if str(c).strip().lower() in ['zone', 'territory', 'area', 'region', 'sheet']), None)
    return code_col, coding_col, territory_col


def get_mapping_for_pdf(df, pdf_filename, pdf_text):
    code_col, coding_col, territory_col = detect_csv_columns(df)

    if territory_col:
        first_line = pdf_text.strip().split('\n')[0] if pdf_text else ""
        unique_territories = df[territory_col].dropna().unique()

        matched_t = None
        for t in unique_territories:
            t_str = str(t).strip()
            identifier = t_str.split()[-1].lower()
            pdf_norm = re.sub(r'[^a-z0-9]', ' ', pdf_filename.lower())

            if (f"wellington {identifier}" in pdf_norm or
                f"christchurch {identifier}" in pdf_norm or
                f"auckland {identifier}" in pdf_norm or
                f"territory {identifier}" in pdf_norm or
                f" {identifier} " in f" {pdf_norm} " or
                t_str.lower() in pdf_filename.lower() or
                t_str.lower() in first_line.lower()):
                matched_t = t
                break

        if matched_t:
            st.info(f"📍 Matched zone **'{matched_t}'** for `{pdf_filename}`")
            filtered_df = df[df[territory_col] == matched_t]
            return dict(zip(filtered_df[code_col].astype(str).str.strip(), filtered_df[coding_col]))

    return dict(zip(df[code_col].astype(str).str.strip(), df[coding_col]))


def get_all_city_mapping(df):
    """Returns dict mapping site_code -> (territory_str, numeric_coding)"""
    code_col, coding_col, territory_col = detect_csv_columns(df)
    mapping = {}
    for _, row in df.iterrows():
        c = str(row[code_col]).strip()
        try:
            order_val = float(row[coding_col])
        except (ValueError, TypeError):
            order_val = 9999.0
        terr = str(row[territory_col]).strip() if territory_col and pd.notna(row[territory_col]) else "Unassigned"
        mapping[c] = (terr, order_val)
    return mapping


def find_csv_code(raw_code, csv_mapping):
    raw_code = raw_code.strip()
    if raw_code in csv_mapping:
        return raw_code, csv_mapping[raw_code]
    for csv_c in csv_mapping:
        if csv_c.replace(" ", "").upper() == raw_code.replace(" ", "").upper():
            return csv_c, csv_mapping[csv_c]
        base_raw = raw_code.split()[0].upper()
        base_csv = csv_c.split()[0].upper()
        if base_raw == base_csv:
            return csv_c, csv_mapping[csv_c]
    return None, 9999


def find_city_site_info(raw_code, all_city_mapping):
    """Returns (territory, order_val, is_matched)"""
    raw_code = raw_code.strip()
    if raw_code in all_city_mapping:
        terr, order_val = all_city_mapping[raw_code]
        return (terr, order_val, True)
    for csv_c, (terr, order_val) in all_city_mapping.items():
        if csv_c.replace(" ", "").upper() == raw_code.replace(" ", "").upper():
            return (terr, order_val, True)
        if raw_code.split()[0].upper() == csv_c.split()[0].upper():
            return (terr, order_val, True)
    return ("Unassigned", 9999.0, False)


def parse_job_block(lines):
    first_line = lines[0]
    match = re.match(r'^([QIqi]?)([A-Za-z]{2,4}\d{5,8})(.*)', first_line)
    clean_id = match.group(2).upper() if match else ""
    rest_first = match.group(3).strip() if match else first_line

    media = ""
    notes = []
    action = "INSTALL"
    size = ""
    qty = "1"
    title_parts = [rest_first] if rest_first else []

    current_section = "title"

    for l in lines[1:]:
        l_str = l.strip()
        action_match = re.match(r'^(install|maintain|replace)(.*)', l_str, re.IGNORECASE)

        if l_str.lower().startswith("media:"):
            media = l_str
            current_section = "media"
        elif l_str.lower().startswith("note:"):
            notes.append(l_str)
            current_section = "note"
        elif "cover up required" in l_str.lower():
            notes.append(l_str)
            current_section = "note"
        elif action_match:
            current_section = "action"
            action = action_match.group(1).upper()
            rest_of_line = action_match.group(2).strip()

            if rest_of_line:
                parts = rest_of_line.split()
                if re.match(r'^\d+$', parts[-1]):
                    qty = parts[-1]
                    size = " ".join(parts[:-1])
                else:
                    size = rest_of_line
        else:
            if current_section == "title":
                title_parts.append(l_str)
            elif current_section == "media":
                media += " " + l_str
            elif current_section == "note":
                notes[-1] += " " + l_str
            elif current_section == "action":
                if re.match(r'^\d+$', l_str):
                    qty = l_str
                else:
                    size += " " + l_str

    return {
        'job_id': clean_id,
        'title': " ".join(title_parts).strip(),
        'media': media,
        'note': " | ".join(notes),
        'action': action,
        'size': size.strip(),
        'qty': qty
    }


def extract_site_blocks(pdf_text):
    """Parses raw PDF text into structured site dictionaries with parsed job lists."""
    lines = pdf_text.strip().split('\n')
    headers_found = []
    # Supports commas and multiple parentheses like WLG0218.3 (SUP, Right) and WLG0197 (SUP) (LED)
    line_start_site_pattern = re.compile(r'^(?:\|\s*)?\b((?:WLG|PB|AL|CHCK|CHC|AKK|AK)\d+[\d\.]*(?:\s*\([^)]+\))*)\s*-')
    job_id_pattern = re.compile(r'^[QIqi]?[A-Z]{2,4}\d{5,8}')

    for i, line in enumerate(lines):
        match = line_start_site_pattern.search(line)
        if match:
            headers_found.append((i, line, match.group(1)))

    structured_blocks = []
    for i in range(len(headers_found)):
        start_line = headers_found[i][0]
        end_line = headers_found[i+1][0] if i + 1 < len(headers_found) else len(lines)
        site_code_raw = headers_found[i][2].strip()
        block_lines = lines[start_line:end_line]

        raw_lines = [l.strip(" |") for l in block_lines if l.strip(" |")]
        if not raw_lines:
            continue

        site_header_text = raw_lines[0]
        sub_headers = []
        job_blocks = []
        current_job = None

        for line in raw_lines[1:]:
            if job_id_pattern.match(line):
                if current_job:
                    job_blocks.append(current_job)
                current_job = [line]
            else:
                if current_job:
                    current_job.append(line)
                else:
                    sub_headers.append(line)

        if current_job:
            job_blocks.append(current_job)

        structured_blocks.append({
            'site_code': site_code_raw,
            'site_header': site_header_text,
            'sub_str': " | ".join(sub_headers) if sub_headers else "",
            'jobs': [parse_job_block(j_raw) for j_raw in job_blocks]
        })

    return structured_blocks


def normalize_job_id(code_str):
    s = str(code_str).strip().upper()
    m = re.match(r'^[QI]?([A-Z]{2,4}\d{5,8})$', s)
    return m.group(1) if m else s


def render_reorder_and_editor(blocks_list, key_prefix, show_territory_col=True):
    """Renders drag-and-drop + editable notes table for a list of blocks and returns the edited final blocks."""
    ordered_blocks = blocks_list

    if HAS_SORTABLES:
        with st.expander("✋ Drag & Drop to Reorder Sites (Click & Hold)", expanded=True):
            st.caption("Grab any site below and drag it to a new position. Sequence numbers update automatically.")
            label_to_block = {}
            sortable_labels = []
            for idx, wb in enumerate(blocks_list):
                poster_cnt = sum(safe_int(j['qty']) for j in wb['jobs'])
                if show_territory_col:
                    label = f"[{wb['territory']}] {wb['site_header']} ({poster_cnt} posters)"
                else:
                    label = f"{wb['site_header']} ({poster_cnt} posters)"
                if label in label_to_block:
                    label = f"{label} #{idx+1}"
                label_to_block[label] = wb
                sortable_labels.append(label)

            sorted_labels = sort_items(sortable_labels, direction="vertical", key=f"sort_{key_prefix}")
            ordered_blocks = [label_to_block[lbl] for lbl in sorted_labels]
    else:
        st.info("💡 Add `streamlit-sortables` to `requirements.txt` to enable drag-and-drop reordering.")

    st.caption("Uncheck **Include** to skip a site, or type a **Washup / Maintenance Note** to highlight it on the PDF.")

    editor_rows = []
    for idx, wb in enumerate(ordered_blocks, start=1):
        poster_cnt = sum(safe_int(j['qty']) for j in wb['jobs'])
        row_data = {
            "Include": True,
            "Order": idx,
            "Site": wb['site_header'],
            "Posters": poster_cnt,
            "Washup / Maintenance Note": "",
            "_block_idx": idx - 1
        }
        if show_territory_col:
            row_data["Territory"] = wb['territory']
        editor_rows.append(row_data)

    editor_df = pd.DataFrame(editor_rows)

    if show_territory_col:
        display_cols = ["Include", "Order", "Territory", "Site", "Posters", "Washup / Maintenance Note"]
    else:
        display_cols = ["Include", "Order", "Site", "Posters", "Washup / Maintenance Note"]

    edited_df = st.data_editor(
        editor_df[display_cols],
        hide_index=True,
        use_container_width=True,
        disabled=["Order", "Site", "Posters"],
        column_config={
            "Include": st.column_config.CheckboxColumn("Include", default=True),
            "Order": st.column_config.NumberColumn("Order", step=1),
            "Territory": st.column_config.TextColumn("Territory"),
            "Site": st.column_config.TextColumn("Site"),
            "Posters": st.column_config.NumberColumn("Posters"),
            "Washup / Maintenance Note": st.column_config.TextColumn("Washup / Maintenance Note", width="large")
        },
        key=f"editor_{key_prefix}"
    )

    edited_df["_block_idx"] = editor_df["_block_idx"].values
    included_df = edited_df[edited_df["Include"] == True].copy().sort_values(by=["Order"])

    final_blocks = []
    for _, row in included_df.iterrows():
        orig = ordered_blocks[int(row["_block_idx"])].copy()
        if show_territory_col and "Territory" in row:
            orig['territory'] = str(row["Territory"]).strip()
        orig['washup_note'] = str(row["Washup / Maintenance Note"]).strip() if pd.notna(row["Washup / Maintenance Note"]) else ""
        final_blocks.append(orig)

    return final_blocks


# ==========================================
# PDF GENERATOR CLASS
# ==========================================

class CompactRunSheetFPDF(FPDF):
    def __init__(self, doc_title):
        super().__init__()
        self.doc_title = clean_txt(doc_title)
        self.set_auto_page_break(True, margin=15)

    def header(self):
        if self.page_no() == 1:
            self.set_font("Helvetica", "B", 12)
            self.set_text_color(15, 23, 42)
            self.cell(0, 7, f"{self.doc_title}", ln=1)
            self.ln(2)

    def draw_washup_summary(self, blocks):
        """Draws an at-a-glance site count and Lead/Size/Qty table at the top of Washup PDFs."""
        total_sites = len(blocks)
        total_posters = sum(safe_int(j['qty']) for b in blocks for j in b['jobs'])

        # Summary header bar
        self.set_fill_color(241, 245, 249)
        self.set_draw_color(203, 213, 225)
        self.set_text_color(15, 23, 42)
        self.set_font("Helvetica", "B", 9.5)
        self.cell(0, 6.5, f" AT A GLANCE:   Total Sites: {total_sites}    |    Total Posters: {total_posters}", border=1, fill=True, ln=1)
        self.ln(1.5)

        # Aggregate by (Lead, Size)
        totals = {}
        for b in blocks:
            for j in b['jobs']:
                lead = clean_txt(j['title']).strip() or "Unnamed Campaign"
                size = clean_txt(j['size']).strip() or "-"
                key = (lead, size)
                totals[key] = totals.get(key, 0) + safe_int(j['qty'])

        if totals:
            col_w = [130, 40, 20]
            self.set_fill_color(30, 41, 59)
            self.set_text_color(255, 255, 255)
            self.set_font("Helvetica", "B", 8)
            self.cell(col_w[0], 5, " LEAD / CAMPAIGN", border=1, fill=True)
            self.cell(col_w[1], 5, " SIZE", border=1, fill=True)
            self.cell(col_w[2], 5, "QTY", border=1, fill=True, align="C")
            self.ln()

            self.set_font("Helvetica", "", 8)
            self.set_draw_color(226, 232, 240)
            self.set_text_color(30, 41, 59)

            for idx, ((lead, size), qty) in enumerate(sorted(totals.items(), key=lambda x: (x[0][0].lower(), x[0][1].lower()))):
                if self.get_y() > 268:
                    self.add_page()
                fill_row = (idx % 2 == 1)
                self.set_fill_color(248, 250, 252)
                lead_disp = (lead[:78] + "...") if len(lead) > 81 else lead
                self.cell(col_w[0], 4.8, f" {lead_disp}", border="B", fill=fill_row)
                self.cell(col_w[1], 4.8, f" {size}", border="B", fill=fill_row)
                self.set_font("Helvetica", "B", 8)
                self.cell(col_w[2], 4.8, str(qty), border="B", fill=fill_row, align="C")
                self.set_font("Helvetica", "", 8)
                self.ln()

        self.ln(4)

    def draw_row_fixed(self, col_w, cell_texts, is_maintain_blue, job_url=None):
        self.set_font("Helvetica", "B", 8)
        lines_col0 = len(self.multi_cell(col_w[0], 4, cell_texts[0], split_only=True))
        self.set_font("Helvetica", "", 7.5)
        lines_col1 = len(self.multi_cell(col_w[1], 4, cell_texts[1], split_only=True))

        needed_h = max(lines_col0, lines_col1) * 4 + 1.5

        if self.get_y() + needed_h > 270:
            self.add_page()

        y_start = self.get_y()
        x_start = self.get_x()

        self.set_auto_page_break(False)

        # Col 0: Campaign Title & Notes
        self.set_font("Helvetica", "B", 8)
        if job_url:
            self.set_text_color(37, 99, 235)
        else:
            self.set_text_color(30, 41, 59)

        self.multi_cell(col_w[0], 4, cell_texts[0], border=0)
        y_col0 = self.get_y()

        if job_url:
            self.link(x_start, y_start, col_w[0], y_col0 - y_start, job_url)

        # Col 1: Media Details
        self.set_xy(x_start + col_w[0], y_start)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(71, 85, 105)
        self.multi_cell(col_w[1], 4, cell_texts[1], border=0)
        y_col1 = self.get_y()

        max_y = max(y_col0, y_col1, y_start + 5)

        # Col 2: Action
        self.set_xy(x_start + col_w[0] + col_w[1], y_start)
        self.set_font("Helvetica", "B", 8)
        action_upper = cell_texts[2].strip().upper()
        if action_upper == "REPLACE":
            self.set_text_color(194, 65, 12)   # Burnt orange for Maintain Replacements
        elif is_maintain_blue:
            self.set_text_color(29, 78, 216)   # Blue for Max A0 Maintain
        else:
            self.set_text_color(21, 128, 61)   # Green for Install
        self.cell(col_w[2], 4.5, cell_texts[2], align="C")

        # Col 3: Size
        self.set_xy(x_start + col_w[0] + col_w[1] + col_w[2], y_start)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(51, 65, 85)
        self.cell(col_w[3], 4.5, cell_texts[3])

        # Col 4: Qty
        self.set_xy(x_start + col_w[0] + col_w[1] + col_w[2] + col_w[3], y_start)
        self.set_font("Helvetica", "B", 8.5)
        self.set_text_color(15, 23, 42)
        self.cell(col_w[4], 4.5, cell_texts[4], align="C")

        self.set_auto_page_break(True, margin=15)

        self.set_xy(x_start, max_y)
        self.set_draw_color(226, 232, 240)
        self.line(x_start, max_y, x_start + sum(col_w), max_y)
        self.set_y(max_y + 0.5)

    def draw_site_block(self, site_header, sub_str, jobs, enable_trello, washup_note=""):
        estimated_block_h = 8 + (6 if sub_str else 0) + (6 if washup_note else 0) + (10 if jobs else 0)
        if self.get_y() + estimated_block_h > 270:
            self.add_page()

        self.set_fill_color(30, 41, 59)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 9.5)
        self.cell(0, 6, f" {clean_txt(site_header)}", fill=True, ln=1)

        if washup_note:
            self.set_fill_color(254, 243, 199)
            self.set_text_color(146, 64, 14)
            self.set_font("Helvetica", "B", 8.5)
            self.cell(0, 5, f" [WASHUP / MAINT NOTE]: {clean_txt(washup_note)}", fill=True, ln=1)

        if sub_str:
            self.set_text_color(71, 85, 105)
            self.set_font("Helvetica", "I", 8)
            self.cell(0, 4.5, f" Location: {clean_txt(sub_str)}", ln=1)

        if jobs:
            col_w = [75, 55, 22, 25, 13]

            self.set_fill_color(248, 250, 252)
            self.set_draw_color(203, 213, 225)
            self.set_text_color(71, 85, 105)
            self.set_font("Helvetica", "B", 7.5)

            headers = ["CAMPAIGN", "MEDIA DETAILS", "ACTION", "SIZE", "QTY"]
            for w, h in zip(col_w, headers):
                self.cell(w, 4.5, h, border="B", fill=True)
            self.ln()

            for j in jobs:
                title_txt = clean_txt(j['title'])
                note_txt = clean_txt(j['note'])
                media_txt = clean_txt(j['media'])

                full_camp = title_txt
                job_url = None

                if note_txt:
                    full_camp += f"\n[!] {note_txt}"

                    if enable_trello and "placement guide" in note_txt.lower():
                        q = re.sub(r'\(.*?\)', '', title_txt)
                        q = re.sub(r'\[.*?\]', '', q)
                        q = re.split(r'\||-', q)[0]
                        q = re.sub(r'[^a-zA-Z0-9\s]', '', q)
                        words = q.split()[:4]
                        safe_query = urllib.parse.quote(" ".join(words))

                        job_url = f"https://trello.com/search?q={safe_query}"
                        full_camp += "\n>>> (Tap to Search Trello) <<<"

                is_maintain_blue = (j['action'] == "MAINTAIN" and "max a0" in media_txt.lower())

                self.draw_row_fixed(
                    col_w,
                    [full_camp, media_txt, clean_txt(j['action']), clean_txt(j['size']), clean_txt(j['qty'])],
                    is_maintain_blue,
                    job_url
                )

        self.ln(2.5)


def build_pdf_from_blocks(blocks, doc_title, enable_trello, include_summary=False):
    pdf = CompactRunSheetFPDF(doc_title)
    pdf.add_page()
    if include_summary:
        pdf.draw_washup_summary(blocks)
    for b in blocks:
        pdf.draw_site_block(
            b['site_header'],
            b['sub_str'],
            b['jobs'],
            enable_trello,
            washup_note=b.get('washup_note', '')
        )
    out_data = pdf.output(dest="S")
    if isinstance(out_data, str):
        return out_data.encode("latin1")
    return bytes(out_data)


# ==========================================
# GUIDED WIZARD UI
# ==========================================

st.title("🚚 Poster Run Sheet & Washup Optimizer")
st.write("Follow the simple steps below to generate route-optimized PDFs for your installers.")

# ------------------------------------------
# STEP 1: CITY & TASK
# ------------------------------------------
st.markdown("## Step 1: What are you creating today?")
col_s1, col_s2 = st.columns(2)
with col_s1:
    selected_city = st.selectbox("Which city?", CITIES, key="wizard_city")
with col_s2:
    selected_task = st.radio(
        "Which run sheet do you need?",
        ["📋 Weekly Run Sheets", "🧹 Washup List Generator"],
        horizontal=True,
        key="wizard_task"
    )

st.divider()

# ------------------------------------------
# STEP 2: MASTER ROUTE PLAN (ONLINE OR CUSTOM CSV)
# ------------------------------------------
st.markdown("## Step 2: Route Plan")

master_df = None
using_custom_csv = False

if GOOGLE_SHEET_URL.strip():
    col_r1, col_r2 = st.columns([3, 1])
    with col_r2:
        if st.button("🔄 Refresh Route from Google Sheets"):
            st.cache_data.clear()
            st.rerun()

    try:
        master_df = load_google_sheet_tab(GOOGLE_SHEET_URL.strip(), selected_city)
        with col_r1:
            st.success(f"✅ Loaded live **{selected_city}** Master Route from Google Sheets (**{len(master_df)} sites**).")
    except Exception as e:
        st.error(f"⚠️ Could not load the `{selected_city}` tab from Google Sheets: {str(e)}")
        st.caption("Check that your Google Sheet is shared as 'Anyone with the link can view' and has a tab named exactly `" + selected_city + "`.")

    with st.expander("⚙️ Optional: Upload a custom route CSV instead (e.g., for an installer's preferred order)"):
        custom_csv = st.file_uploader("Upload Custom Route CSV", type=["csv"], key="custom_csv_override")
        if custom_csv:
            custom_csv.seek(0)
            master_df = pd.read_csv(custom_csv)
            using_custom_csv = True
            st.info(f"📂 Using custom uploaded CSV (**{len(master_df)} sites**) instead of Google Sheets.")
else:
    st.info("💡 **Online Google Sheet not connected yet.** Upload your Master Route CSV below (or paste your Google Sheet link into `GOOGLE_SHEET_URL` in `app.py` to make this automatic).")
    manual_csv = st.file_uploader(f"Upload {selected_city} Master Route Plan CSV", type=["csv"], key="manual_csv_upload")
    if manual_csv:
        manual_csv.seek(0)
        master_df = pd.read_csv(manual_csv)
        using_custom_csv = True

if master_df is None:
    st.stop()

st.divider()

# ==========================================
# BRANCH A: WEEKLY RUN SHEETS
# ==========================================
if selected_task == "📋 Weekly Run Sheets":
    st.markdown("## Step 3: Upload Weekly PDF Run Sheets from Paste")
    show_paste_help(
        "Weekly Run Sheet PDFs",
        "paste_pdf",
        [
            "Log into **Paste** and go to **Install Instructions**.",
            f"Select **{selected_city}** and the current week's date.",
            "Download the PDF run sheet(s) for each territory and upload them below."
        ]
    )

    pdf_files = st.file_uploader("Drop your Weekly PDF run sheet(s) here", type=["pdf"], accept_multiple_files=True, key="weekly_pdfs")
    enable_trello_weekly = st.checkbox("Enable Trello Search Links for Placement Guides", key="trello_weekly")

    if pdf_files:
        st.divider()
        st.markdown("## Step 4: Generate & Download")
        if st.button("🚀 Process & Re-order PDFs", type="primary", key="btn_weekly"):
            with st.spinner("Processing files and optimizing routes..."):
                zip_buffer = io.BytesIO()
                processed_count = 0
                unmatched_sites_all = set()

                with zipfile.ZipFile(zip_buffer, "w") as zf:
                    for pdf_file in pdf_files:
                        try:
                            pdf_text = extract_pdf_text(pdf_file)
                            csv_mapping = get_mapping_for_pdf(master_df, pdf_file.name, pdf_text)
                            blocks = extract_site_blocks(pdf_text)

                            for b in blocks:
                                matched_code, coding = find_csv_code(b['site_code'], csv_mapping)
                                b['coding'] = coding
                                if matched_code is None:
                                    unmatched_sites_all.add(b['site_code'])

                            sorted_blocks = sorted(blocks, key=lambda x: x['coding'])
                            doc_title = f"{pdf_file.name.replace('.pdf', '')} (Optimized Route)"
                            pdf_bytes = build_pdf_from_blocks(sorted_blocks, doc_title, enable_trello_weekly, include_summary=False)

                            zf.writestr(f"Optimized_{pdf_file.name}", pdf_bytes)
                            processed_count += 1
                        except Exception as err:
                            st.error(f"❌ Error processing `{pdf_file.name}`: {str(err)}")

                if unmatched_sites_all:
                    st.warning(
                        f"⚠️ **New / Unmapped Site(s) Detected:** `{', '.join(sorted(unmatched_sites_all))}`. "
                        f"These were placed at the end of the run sheet. Add them to your **{selected_city}** Master Route Google Sheet so they route automatically next time."
                    )

                if processed_count > 0:
                    st.success(f"Successfully processed {processed_count} PDF(s)!")
                    st.download_button(
                        label="📦 Download Optimized PDFs (.zip)",
                        data=zip_buffer.getvalue(),
                        file_name=f"Optimized_{selected_city}_Run_Sheets.zip",
                        mime="application/zip"
                    )

# ==========================================
# BRANCH B: WASHUP LIST GENERATOR
# ==========================================
else:
    st.markdown("## Step 3: Upload Files from Paste")
    st.write("Upload the **Instructions PDF** and **Fulfilment Report CSV**, plus the optional **Maintains Replacement PDF** if you have A0 replacements to merge in.")

    col_u1, col_u2, col_u3 = st.columns(3)
    with col_u1:
        all_city_pdf = st.file_uploader("1. Instructions PDF (Required)", type=["pdf"], key="washup_pdf")
        show_paste_help(
            "Instructions PDF",
            "paste_pdf",
            [
                "Open **Paste** → **Install Instructions**.",
                f"Select **{selected_city} (All City)** for the current week.",
                "Export as PDF and upload it here."
            ]
        )
    with col_u2:
        fulfilment_csv = st.file_uploader("2. Fulfilment Report CSV (Required)", type=["csv"], key="washup_fulfilment")
        show_paste_help(
            "Fulfilment Report CSV",
            "paste_fulfilment",
            [
                "Open **Paste** → **Reports** → **Fulfilment Report**.",
                f"Filter by **{selected_city}** and the current week.",
                "Export as CSV and upload it here."
            ]
        )
    with col_u3:
        maintains_pdf = st.file_uploader("3. Maintains Replacement PDF (Optional)", type=["pdf"], key="washup_maintains")
        show_paste_help(
            "Maintains Replacement PDF",
            "paste_maintains",
            [
                "Open **Paste** → **Extra Instructions / Maintains**.",
                f"Select **{selected_city}** for the current week.",
                "Export as PDF and upload here (non-A0 posters are filtered out automatically)."
            ]
        )

    only_csv_sites = st.checkbox(
        "Only include sites found in the active Route Plan (useful when using a single-territory or custom installer CSV)",
        value=False,
        key="washup_only_csv"
    )

    if all_city_pdf and fulfilment_csv:
        try:
            all_city_mapping = get_all_city_mapping(master_df)

            fulfilment_csv.seek(0)
            ful_df = pd.read_csv(fulfilment_csv)

            ful_site_col = next((c for c in ful_df.columns if str(c).strip().lower() in ['site code', 'sitecode', 'site_code', 'code']), None)
            ful_item_col = next((c for c in ful_df.columns if str(c).strip().lower() in ['line item code', 'line_item_code', 'job id', 'job_id']), None)

            if not ful_site_col or not ful_item_col:
                st.error(f"Could not find 'Site code' or 'Line Item Code' columns in the Fulfilment CSV. Found columns: {list(ful_df.columns)}")
            else:
                fulfilled_set = set()
                for _, row in ful_df.iterrows():
                    s_base = str(row[ful_site_col]).strip().split()[0].upper()
                    j_clean = normalize_job_id(row[ful_item_col])
                    fulfilled_set.add((s_base, j_clean))

                pdf_text = extract_pdf_text(all_city_pdf)
                all_blocks = extract_site_blocks(pdf_text)

                washup_map = {}
                total_weekly_posters = 0
                skipped_out_of_csv = 0
                unmapped_washup_sites = set()

                for b in all_blocks:
                    terr, coding, is_matched = find_city_site_info(b['site_code'], all_city_mapping)
                    if only_csv_sites and not is_matched:
                        skipped_out_of_csv += 1
                        continue

                    s_base = b['site_code'].split()[0].upper()
                    for j in b['jobs']:
                        total_weekly_posters += safe_int(j['qty'])

                    unfulfilled_jobs = [
                        j for j in b['jobs']
                        if (s_base, j['job_id']) not in fulfilled_set
                    ]
                    if unfulfilled_jobs:
                        if not is_matched:
                            unmapped_washup_sites.add(b['site_code'])
                        site_washup_posters = sum(safe_int(j['qty']) for j in unfulfilled_jobs)
                        site_key = b['site_code'].strip().upper()
                        washup_map[site_key] = {
                            'site_code': b['site_code'],
                            'site_header': b['site_header'],
                            'sub_str': b['sub_str'],
                            'jobs': list(unfulfilled_jobs),
                            'territory': terr,
                            'coding': coding,
                            'poster_count': site_washup_posters
                        }

                # Merge Optional Maintains Replacement PDF (A0 & Super A0 only)
                maintains_added_posters = 0
                maintains_ignored_non_a0 = 0
                if maintains_pdf:
                    maint_text = extract_pdf_text(maintains_pdf)
                    maint_blocks = extract_site_blocks(maint_text)

                    for mb in maint_blocks:
                        terr, coding, is_matched = find_city_site_info(mb['site_code'], all_city_mapping)
                        if only_csv_sites and not is_matched:
                            skipped_out_of_csv += 1
                            continue

                        kept_maint_jobs = []
                        for j in mb['jobs']:
                            if is_a0_or_super_a0(j):
                                j_copy = j.copy()
                                j_copy['action'] = 'REPLACE'
                                kept_maint_jobs.append(j_copy)
                            else:
                                maintains_ignored_non_a0 += 1

                        if kept_maint_jobs:
                            if not is_matched:
                                unmapped_washup_sites.add(mb['site_code'])
                            m_posters = sum(safe_int(j['qty']) for j in kept_maint_jobs)
                            maintains_added_posters += m_posters

                            site_key = mb['site_code'].strip().upper()
                            if site_key in washup_map:
                                washup_map[site_key]['jobs'].extend(kept_maint_jobs)
                                washup_map[site_key]['poster_count'] += m_posters
                            else:
                                washup_map[site_key] = {
                                    'site_code': mb['site_code'],
                                    'site_header': mb['site_header'],
                                    'sub_str': mb['sub_str'],
                                    'jobs': kept_maint_jobs,
                                    'territory': terr,
                                    'coding': coding,
                                    'poster_count': m_posters
                                }

                    st.info(
                        f"🔄 **Maintains Merged:** Added **{maintains_added_posters}** A0 / Super A0 replacement poster(s). "
                        f"Ignored **{maintains_ignored_non_a0}** non-A0 job(s)."
                    )

                raw_washup_blocks = sorted(washup_map.values(), key=lambda x: (x['territory'], x['coding']))

                if only_csv_sites and skipped_out_of_csv > 0:
                    st.info(f"🔎 Filtered to your active Route Plan: ignored **{skipped_out_of_csv}** site(s) from the PDF that were not in the route.")

                if unmapped_washup_sites and not only_csv_sites:
                    st.warning(
                        f"⚠️ **New / Unmapped Site(s) Detected:** `{', '.join(sorted(unmapped_washup_sites))}`. "
                        f"These have been placed under **Unassigned**. Add them to your **{selected_city}** Master Route Google Sheet so they route automatically next time."
                    )

                st.divider()
                st.markdown("## Step 4: Review Insights, Reorder & Export")

                # ------------------------------------------
                # OPTIONAL: LATE ARRIVALS / SPLIT BY CAMPAIGN
                # ------------------------------------------
                washup_blocks = raw_washup_blocks
                filter_mode_tag = "all"
                pdf_title_tag = ""
                file_name_tag = ""
                campaign_filter_active = False

                if raw_washup_blocks:
                    camp_stats = {}
                    for wb in raw_washup_blocks:
                        for j in wb['jobs']:
                            c_title = j['title'].strip() or "Unnamed Campaign"
                            c_size = j['size'].strip()
                            if c_title not in camp_stats:
                                camp_stats[c_title] = {'qty': 0, 'sizes': set()}
                            camp_stats[c_title]['qty'] += safe_int(j['qty'])
                            if c_size:
                                camp_stats[c_title]['sizes'].add(c_size)

                    sorted_camps = sorted(camp_stats.items(), key=lambda x: (-x[1]['qty'], x[0].lower()))
                    label_to_title = {}
                    campaign_options = []
                    for c_title, info in sorted_camps:
                        sizes_str = ", ".join(sorted(info['sizes']))
                        lbl = f"{c_title} ({info['qty']} posters — {sizes_str})" if sizes_str else f"{c_title} ({info['qty']} posters)"
                        label_to_title[lbl] = c_title
                        campaign_options.append(lbl)

                    with st.expander("🕒 Late Arrivals / Split by Campaign (Optional)", expanded=False):
                        st.caption("Use this when late-arriving campaigns need to be run separately from the rest of the washup.")
                        selected_camp_labels = st.multiselect(
                            "Select late-arriving campaign(s):",
                            options=campaign_options,
                            key="washup_late_campaigns"
                        )
                        filter_mode = st.radio(
                            "How should the selected campaign(s) be handled?",
                            [
                                "Exclude selected campaigns (Part 1 — Standard Washup)",
                                "Only include selected campaigns (Part 2 — Late Arrivals)"
                            ],
                            horizontal=True,
                            key="washup_campaign_filter_mode"
                        )

                    if selected_camp_labels:
                        campaign_filter_active = True
                        selected_titles = {label_to_title[lbl] for lbl in selected_camp_labels}
                        is_exclude = filter_mode.startswith("Exclude")

                        filtered_blocks = []
                        for wb in raw_washup_blocks:
                            if is_exclude:
                                kept_jobs = [j for j in wb['jobs'] if (j['title'].strip() or "Unnamed Campaign") not in selected_titles]
                            else:
                                kept_jobs = [j for j in wb['jobs'] if (j['title'].strip() or "Unnamed Campaign") in selected_titles]

                            if kept_jobs:
                                wb_copy = wb.copy()
                                wb_copy['jobs'] = kept_jobs
                                wb_copy['poster_count'] = sum(safe_int(j['qty']) for j in kept_jobs)
                                filtered_blocks.append(wb_copy)

                        washup_blocks = filtered_blocks

                        if is_exclude:
                            filter_mode_tag = "std"
                            pdf_title_tag = " [Standard Washup]"
                            file_name_tag = "Standard_"
                            st.info(f"🕒 **Part 1 — Standard Washup Active:** Excluding **{len(selected_titles)}** selected late campaign(s).")
                        else:
                            filter_mode_tag = "late"
                            pdf_title_tag = " [Late Arrivals]"
                            file_name_tag = "LateArrivals_"
                            st.info(f"🕒 **Part 2 — Late Arrivals Active:** Showing **ONLY** the **{len(selected_titles)}** selected campaign(s).")

                total_washup_posters = sum(wb['poster_count'] for wb in washup_blocks)

                # ------------------------------------------
                # WASHUP INSIGHTS DASHBOARD
                # ------------------------------------------
                st.markdown("### 📊 Washup Insights")
                washup_pct = (total_washup_posters / total_weekly_posters * 100) if total_weekly_posters > 0 else 0.0

                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Washup Posters", f"{total_washup_posters}")
                m2.metric("% of Weekly Posters", f"{washup_pct:.1f}%")
                m3.metric("Total Weekly Posters", f"{total_weekly_posters}")
                m4.metric("Washup Sites", f"{len(washup_blocks)}")

                if washup_blocks:
                    terr_summary = {}
                    for wb in washup_blocks:
                        t = wb['territory']
                        if t not in terr_summary:
                            terr_summary[t] = {"Territory": t, "Sites": 0, "Posters": 0}
                        terr_summary[t]["Sites"] += 1
                        terr_summary[t]["Posters"] += wb['poster_count']

                    summary_rows = []
                    for t in sorted(terr_summary.keys()):
                        row = terr_summary[t]
                        share = (row["Posters"] / total_washup_posters * 100) if total_washup_posters > 0 else 0.0
                        row["% of Washup"] = f"{share:.1f}%"
                        summary_rows.append(row)

                    st.dataframe(pd.DataFrame(summary_rows), hide_index=True, use_container_width=True)

                    st.divider()

                    st.markdown("### How will this washup run be split?")
                    run_mode = st.radio(
                        "Choose Single Combined Run (1 installer) or Split by Territory (2+ installers):",
                        ["Single Combined Run (1 Installer)", "Split by Territory (2+ Installers)"],
                        horizontal=True,
                        key=f"washup_run_mode_{filter_mode_tag}"
                    )

                    base_name = all_city_pdf.name.replace(".pdf", "")

                    st.markdown("### Reorder Sites & Add Maintenance Notes")

                    if run_mode.startswith("Single"):
                        final_blocks = render_reorder_and_editor(
                            washup_blocks,
                            key_prefix=f"combined_{filter_mode_tag}",
                            show_territory_col=True
                        )

                        enable_trello_washup = st.checkbox("Enable Trello Search Links for Placement Guides", key=f"trello_washup_single_{filter_mode_tag}")

                        if st.button("🧹 Generate Combined Washup PDF", type="primary", key=f"btn_washup_single_{filter_mode_tag}"):
                            if not final_blocks:
                                st.warning("No sites selected. Please check at least one site.")
                            else:
                                pdf_bytes = build_pdf_from_blocks(
                                    final_blocks,
                                    f"Washup List{pdf_title_tag} - {base_name}",
                                    enable_trello_washup,
                                    include_summary=True
                                )
                                st.download_button(
                                    label="📄 Download Combined Washup PDF",
                                    data=pdf_bytes,
                                    file_name=f"Washup_{file_name_tag}{base_name}.pdf",
                                    mime="application/pdf"
                                )
                    else:
                        territories = sorted(list(set(wb['territory'] for wb in washup_blocks)))
                        tab_labels = [
                            f"{t} ({sum(wb['poster_count'] for wb in washup_blocks if wb['territory'] == t)} posters)"
                            for t in territories
                        ]
                        terr_tabs = st.tabs(tab_labels)
                        territory_final_blocks = {}

                        for idx, t in enumerate(territories):
                            with terr_tabs[idx]:
                                t_blocks = [wb for wb in washup_blocks if wb['territory'] == t]
                                safe_key = re.sub(r'[^A-Za-z0-9_]', '_', t)
                                territory_final_blocks[t] = render_reorder_and_editor(
                                    t_blocks,
                                    key_prefix=f"terr_{safe_key}_{filter_mode_tag}",
                                    show_territory_col=False
                                )

                        enable_trello_washup = st.checkbox("Enable Trello Search Links for Placement Guides", key=f"trello_washup_split_{filter_mode_tag}")

                        if st.button("🧹 Generate Split Washup PDFs (.zip)", type="primary", key=f"btn_washup_split_{filter_mode_tag}"):
                            non_empty = {t: blks for t, blks in territory_final_blocks.items() if blks}
                            if not non_empty:
                                st.warning("No sites selected across any territory.")
                            else:
                                zip_buf = io.BytesIO()
                                with zipfile.ZipFile(zip_buf, "w") as zf:
                                    for t, t_blocks in non_empty.items():
                                        safe_t = re.sub(r'[^A-Za-z0-9_-]', '_', t)
                                        pdf_bytes = build_pdf_from_blocks(
                                            t_blocks,
                                            f"Washup List{pdf_title_tag} ({t}) - {base_name}",
                                            enable_trello_washup,
                                            include_summary=True
                                        )
                                        zf.writestr(f"Washup_{file_name_tag}{safe_t}_{base_name}.pdf", pdf_bytes)

                                st.download_button(
                                    label="📦 Download Split Washup PDFs (.zip)",
                                    data=zip_buf.getvalue(),
                                    file_name=f"Washup_{file_name_tag}Split_{base_name}.zip",
                                    mime="application/zip"
                                )
                else:
                    if campaign_filter_active:
                        st.info("ℹ️ No posters remain after applying your campaign filter. Adjust your selection above to include jobs.")
                    else:
                        st.info("🎉 100% of scheduled posters are already fulfilled—no washup needed!")

        except Exception as e:
            st.error(f"❌ Error building washup list: {str(e)}")
