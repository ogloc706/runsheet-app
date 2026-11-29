import streamlit as st
import pandas as pd
import re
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

st.set_page_config(page_title="Run Sheet & Washup Optimizer", layout="wide")

st.title("🚚 Poster Run Sheet & Washup Optimizer")
st.write("Upload your **Master Territory CSV** once below, then choose **Weekly Run Sheets** or **Washup List Generator**.")

csv_file = st.file_uploader("1. Upload Master Route Plan CSV (used by both tabs)", type=["csv"])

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
        action_match = re.match(r'^(install|maintain)(.*)', l_str, re.IGNORECASE)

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
        'title': " ".join(title_parts),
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
    line_start_site_pattern = re.compile(r'^(?:\|\s*)?\b((?:WLG|PB|AL|CHCK|CHC|AKK|AK)\d+[\d\.]*(?:\s*\([A-Za-z\s]+\))?)\s*-')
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
        disabled_cols = ["Order", "Site", "Posters"]
    else:
        display_cols = ["Include", "Order", "Site", "Posters", "Washup / Maintenance Note"]
        disabled_cols = ["Order", "Site", "Posters"]

    edited_df = st.data_editor(
        editor_df[display_cols],
        hide_index=True,
        use_container_width=True,
        disabled=disabled_cols,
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
        if is_maintain_blue:
            self.set_text_color(29, 78, 216)
        else:
            self.set_text_color(21, 128, 61)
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


def build_pdf_from_blocks(blocks, doc_title, enable_trello):
    pdf = CompactRunSheetFPDF(doc_title)
    pdf.add_page()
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
# TABS UI
# ==========================================

tab1, tab2 = st.tabs(["📋 Weekly Run Sheets", "🧹 Washup List Generator"])

# ------------------------------------------
# TAB 1: WEEKLY RUN SHEETS
# ------------------------------------------
with tab1:
    st.subheader("Upload Weekly PDF Run Sheets")
    pdf_files = st.file_uploader("Choose your PDF run sheet(s)", type=["pdf"], accept_multiple_files=True, key="weekly_pdfs")
    enable_trello_weekly = st.checkbox("Enable Trello Search Links for Placement Guides (Wellington Beta test)", key="trello_weekly")

    if st.button("🚀 Process & Re-order PDFs", type="primary", key="btn_weekly"):
        if not csv_file:
            st.error("Please upload your Master Route CSV file at the top first.")
        elif not pdf_files:
            st.error("Please upload at least one PDF file.")
        else:
            with st.spinner("Processing files and optimizing routes..."):
                csv_file.seek(0)
                df = pd.read_csv(csv_file)

                zip_buffer = io.BytesIO()
                processed_count = 0

                with zipfile.ZipFile(zip_buffer, "w") as zf:
                    for pdf_file in pdf_files:
                        try:
                            pdf_text = extract_pdf_text(pdf_file)
                            csv_mapping = get_mapping_for_pdf(df, pdf_file.name, pdf_text)
                            blocks = extract_site_blocks(pdf_text)

                            for b in blocks:
                                _, coding = find_csv_code(b['site_code'], csv_mapping)
                                b['coding'] = coding

                            sorted_blocks = sorted(blocks, key=lambda x: x['coding'])
                            doc_title = f"{pdf_file.name.replace('.pdf', '')} (Optimized Route)"
                            pdf_bytes = build_pdf_from_blocks(sorted_blocks, doc_title, enable_trello_weekly)

                            zf.writestr(f"Optimized_{pdf_file.name}", pdf_bytes)
                            processed_count += 1
                        except Exception as err:
                            st.error(f"❌ Error processing `{pdf_file.name}`: {str(err)}")

                if processed_count > 0:
                    st.success(f"Successfully processed {processed_count} PDF(s)!")
                    st.download_button(
                        label="📦 Download Optimized PDFs (.zip)",
                        data=zip_buffer.getvalue(),
                        file_name="Optimized_Run_Sheets.zip",
                        mime="application/zip"
                    )

# ------------------------------------------
# TAB 2: WASHUP LIST GENERATOR
# ------------------------------------------
with tab2:
    st.subheader("Generate Washup Run Sheet")
    st.write("Upload the **All-City (or Territory) Instructions PDF** and the **Fulfilment Report CSV** to view washup insights, choose whether to split by territory, and customize your route.")

    col_u1, col_u2 = st.columns(2)
    with col_u1:
        all_city_pdf = st.file_uploader("Upload Instructions PDF (All-City or Single Territory)", type=["pdf"], key="washup_pdf")
    with col_u2:
        fulfilment_csv = st.file_uploader("Upload Fulfilment Report CSV", type=["csv"], key="washup_fulfilment")

    only_csv_sites = st.checkbox(
        "Only include sites found in the uploaded Route CSV (useful for single-territory or custom installer routes)",
        value=False,
        key="washup_only_csv"
    )

    if csv_file and all_city_pdf and fulfilment_csv:
        try:
            csv_file.seek(0)
            master_df = pd.read_csv(csv_file)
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

                washup_blocks = []
                total_weekly_posters = 0
                total_washup_posters = 0
                skipped_out_of_csv = 0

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
                        site_washup_posters = sum(safe_int(j['qty']) for j in unfulfilled_jobs)
                        total_washup_posters += site_washup_posters
                        washup_blocks.append({
                            'site_code': b['site_code'],
                            'site_header': b['site_header'],
                            'sub_str': b['sub_str'],
                            'jobs': unfulfilled_jobs,
                            'territory': terr,
                            'coding': coding,
                            'poster_count': site_washup_posters
                        })

                washup_blocks.sort(key=lambda x: (x['territory'], x['coding']))

                if only_csv_sites and skipped_out_of_csv > 0:
                    st.info(f"🔎 Filtered to your uploaded Route CSV: ignored **{skipped_out_of_csv}** site(s) from the PDF that were not in the CSV.")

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

                    # ------------------------------------------
                    # STEP 1: DECIDE SPLIT BEFORE REORDERING
                    # ------------------------------------------
                    st.markdown("### 1. Choose How to Split This Washup Run")
                    run_mode = st.radio(
                        "Will one installer do the whole city, or are you splitting by territory?",
                        ["Single Combined Run (1 Installer)", "Split by Territory (2+ Installers)"],
                        horizontal=True,
                        key="washup_run_mode"
                    )

                    base_name = all_city_pdf.name.replace(".pdf", "")

                    # ------------------------------------------
                    # STEP 2: REORDER & ADD NOTES
                    # ------------------------------------------
                    st.markdown("### 2. Reorder Sites & Add Maintenance Notes")

                    if run_mode.startswith("Single"):
                        final_blocks = render_reorder_and_editor(
                            washup_blocks,
                            key_prefix="combined",
                            show_territory_col=True
                        )

                        enable_trello_washup = st.checkbox("Enable Trello Search Links for Placement Guides", key="trello_washup_single")

                        if st.button("🧹 Generate Combined Washup PDF", type="primary", key="btn_washup_single"):
                            if not final_blocks:
                                st.warning("No sites selected. Please check at least one site.")
                            else:
                                pdf_bytes = build_pdf_from_blocks(
                                    final_blocks,
                                    f"Washup List - {base_name}",
                                    enable_trello_washup
                                )
                                st.download_button(
                                    label="📄 Download Combined Washup PDF",
                                    data=pdf_bytes,
                                    file_name=f"Washup_{base_name}.pdf",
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
                                    key_prefix=f"terr_{safe_key}",
                                    show_territory_col=False
                                )

                        enable_trello_washup = st.checkbox("Enable Trello Search Links for Placement Guides", key="trello_washup_split")

                        if st.button("🧹 Generate Split Washup PDFs (.zip)", type="primary", key="btn_washup_split"):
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
                                            f"Washup List ({t}) - {base_name}",
                                            enable_trello_washup
                                        )
                                        zf.writestr(f"Washup_{safe_t}_{base_name}.pdf", pdf_bytes)

                                st.download_button(
                                    label="📦 Download Split Washup PDFs (.zip)",
                                    data=zip_buf.getvalue(),
                                    file_name=f"Washup_Split_{base_name}.zip",
                                    mime="application/zip"
                                )
                else:
                    st.info("🎉 100% of scheduled posters are already fulfilled—no washup needed!")

        except Exception as e:
            st.error(f"❌ Error building washup list: {str(e)}")
    else:
        st.info("Upload your **Master Route CSV** (at the top), **Instructions PDF**, and **Fulfilment Report CSV** to view insights and build your washup list.")
