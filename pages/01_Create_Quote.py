import os
from pathlib import Path
from tempfile import TemporaryDirectory
import streamlit as st
import pandas as pd

from modules.ui import render_header
from modules.auth import require_login, logout_button
import modules.google_sheets as gs

from modules.quote_logic import (
    generate_quote_number,
    generate_revision_quote_number,
    calculate_totals,
    save_quote_json,
    load_saved_quotes,
    load_quote_json,
    quote_exists,
    get_spreadsheet,
    verify_rental_register,
)

from modules.pdf_generator import generate_pdf
from modules.rental_quote import MONITORING_ID, SUPPORT_ID, calculate_rental, read_settings


st.set_page_config(
    page_title="Create Quote",
    layout="wide"
)

current_user = require_login()


render_header()

st.sidebar.success(f"Logged in as: {current_user.get('Name', '')}")
logout_button()

st.sidebar.divider()

if st.sidebar.button("🔄 Refresh Google Sheets", use_container_width=True):
    st.cache_data.clear()
    st.sidebar.success("Google Sheet data refreshed")
    st.rerun()


os.makedirs("output/PDFs", exist_ok=True)
os.makedirs("output/Quotes", exist_ok=True)


@st.cache_data(ttl=60)
def get_cached_rental_settings():
    return read_settings(get_spreadsheet().worksheet("Settings"))


@st.cache_data(ttl=300)
def get_cached_products():
    return gs.load_products()


@st.cache_data(ttl=300)
def get_cached_terms():
    return gs.load_terms()


@st.cache_data(ttl=300)
def get_cached_templates():
    return gs.load_solution_templates()


def safe_text(value):
    if value is None:
        return ""
    return str(value)


def safe_float(value, default=0):
    try:
        if value is None or value == "":
            return default

        return float(
            str(value)
            .replace("R", "")
            .replace(",", "")
            .strip()
        )

    except Exception:
        return default


defaults = {
    "quote_items": [],
    "editor_epoch": 0,
    "saved_monitoring_rows": [],
    "loaded_quote_number": "",
    "base_quote_number": "",
    "revision_mode": False,
    "loaded_existing_quote": False,
    "dashboard_template_loaded": False,
    "current_quote_number": "",
    "customer_name": "",
    "company_name": "",
    "site_name": "",
    "salesperson": safe_text(current_user.get("Name", "")),
    "salesperson_phone": safe_text(current_user.get("Phone", "")),
    "salesperson_email": safe_text(current_user.get("Email", "")),
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


def calculate_line_values(product, qty, discount):
    unit_price = float(product["Selling Price"])
    cost_price = float(product["Final Cost before profit"])

    line_total = qty * unit_price * (1 - discount / 100)
    line_cost = qty * cost_price
    profit = line_total - line_cost

    if line_total > 0:
        profit_margin = (profit / line_total) * 100
    else:
        profit_margin = 0

    return unit_price, cost_price, line_total, line_cost, profit, profit_margin


def normalise_quote_df(df):
    required_quote_columns = [
        "Product ID",
        "Identification",
        "Product",
        "Description",
        "UOM",
        "Billing",
        "Qty",
        "Discount",
        "Unit Price",
        "Cost Price",
        "Line Cost",
        "Total",
        "Profit",
        "Profit Margin %",
        "Locked",
        "Template",
    ]

    for col in required_quote_columns:
        if col not in df.columns:
            if col in [
                "Qty",
                "Discount",
                "Unit Price",
                "Cost Price",
                "Line Cost",
                "Total",
                "Profit",
                "Profit Margin %",
            ]:
                df[col] = 0
            else:
                df[col] = ""

    numeric_cols = [
        "Qty",
        "Discount",
        "Unit Price",
        "Cost Price",
        "Line Cost",
        "Total",
        "Profit",
        "Profit Margin %",
    ]

    for col in numeric_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    return df[required_quote_columns]


def recalculate_quote_df(df):
    df = normalise_quote_df(df.copy())

    df["Qty"] = pd.to_numeric(df["Qty"], errors="coerce").fillna(1)
    df["Discount"] = pd.to_numeric(df["Discount"], errors="coerce").fillna(0)
    df["Unit Price"] = pd.to_numeric(df["Unit Price"], errors="coerce").fillna(0)
    df["Cost Price"] = pd.to_numeric(df["Cost Price"], errors="coerce").fillna(0)

    df["Total"] = (
        df["Qty"]
        * df["Unit Price"]
        * (1 - df["Discount"] / 100)
    )

    df["Line Cost"] = df["Qty"] * df["Cost Price"]
    df["Profit"] = df["Total"] - df["Line Cost"]

    df["Profit Margin %"] = df.apply(
        lambda row: (row["Profit"] / row["Total"] * 100)
        if row["Total"] > 0 else 0,
        axis=1
    )

    return df


def render_rental_breakdown(rental, items):
    st.subheader("Rental cost breakdown")
    columns = st.columns(3)
    for column, label, key in zip(
        columns,
        ("Rental per month", "Once-off upfront support", "Annual monitoring paid upfront"),
        ("monthly_incl_vat", "upfront_incl_vat", "annual_incl_vat"),
    ):
        column.metric(label, f"R {rental[key]:,.2f}")

    upfront_fees = rental["upfront_incl_vat"] + rental["annual_incl_vat"]
    st.write(f"**Total upfront fees:** R {upfront_fees:,.2f} (including VAT)")
    st.caption("All amounts include VAT. The monthly rental excludes the upfront fees.")

    if items.empty:
        return
    ids = items["Product ID"].fillna("").astype(str).str.strip().str.upper()
    breakdown = items[["Product", "Qty"]].rename(columns={"Qty": "Quantity"}).copy()
    breakdown["Charged as"] = ids.map({
        SUPPORT_ID: "Once-off upfront support",
        MONITORING_ID: "Annual monitoring paid upfront",
    }).fillna("Rental per month")
    st.dataframe(breakdown, hide_index=True, use_container_width=True)
    if not ids.eq(SUPPORT_ID).any():
        st.caption("No support item is included in this quote. Add Technical Support (G-SER-004) to charge it upfront.")


def quote_already_saved(quote_number):
    return quote_exists(quote_number)


def find_original_pdf(quote_number):
    # Unlike the legacy download helper, API errors must not be
    # interpreted as proof that no PDF exists.
    drive = gs.build("drive", "v3", credentials=gs.creds)
    filename = (str(quote_number) + ".pdf").replace("\\", "\\\\").replace("'", "\\'")
    result = drive.files().list(
        q=(f"'{gs.QUOTE_DRIVE_FOLDER_ID}' in parents "
           f"and name = '{filename}' and mimeType = 'application/pdf' and trashed = false"),
        fields="nextPageToken, files(id, webViewLink)", pageSize=100,
        supportsAllDrives=True, includeItemsFromAllDrives=True
    ).execute()
    files = result.get("files", [])
    if len(files) > 1 or result.get("nextPageToken"):
        raise ValueError("Multiple original PDFs found. Contact the administrator.")
    return files[0] if files else None


def record_issued_pdf(quote_number, link):
    sheet = gs.get_worksheet("QuoteRegister")
    rows = sheet.get_all_values()
    headers = rows[0]
    number_col = headers.index("Quote Number")
    pdf_col = headers.index("PDF Path") + 1
    matches = [i for i, row in enumerate(rows[1:], 2)
               if len(row) > number_col and row[number_col].strip() == quote_number]
    if len(matches) != 1:
        raise ValueError("Expected exactly one quotation register entry.")
    sheet.update_cell(matches[0], pdf_col, link)


def add_annual_monitoring_fee(df):
    df = df.copy()

    df = df[
        df["Product"].astype(str).str.strip() != "Annual_Monitoring"
    ].copy()

    sensor_rows = df[
        df["Identification"]
        .astype(str)
        .str.lower()
        .str.contains("sensor", na=False)
    ]

    total_sensors = float(sensor_rows["Qty"].sum())

    if total_sensors <= 0:
        return df

    monitoring_products = products_df[
        products_df["Product ID"].astype(str).str.strip().str.upper()
        == "G-SER-001"
    ]

    if monitoring_products.empty:
        st.warning(
            "Sensors were found, but no monitoring product with ID G-SER-001 exists in the Products sheet."
        )
        return df

    monitoring_product = monitoring_products.iloc[0]

    monthly_fee = float(monitoring_product["Selling Price"])
    monitoring_cost_price = float(monitoring_product["Final Cost before profit"])

    monitoring_total = total_sensors * monthly_fee * 12
    monitoring_cost = total_sensors * monitoring_cost_price * 12
    monitoring_profit = monitoring_total - monitoring_cost

    if monitoring_total > 0:
        monitoring_margin = (monitoring_profit / monitoring_total) * 100
    else:
        monitoring_margin = 0

    monitoring_row = {
        "Product ID": "G-SER-001",
        "Identification": str(
        monitoring_product["Identification"]
    ),
        "Product": "Annual_Monitoring",
        "Description": str(monitoring_product["Description"]),
        "UOM": "Year",
        "Billing": "12 Months Prepaid",
        "Qty": 1,
        "Discount": 0,
        "Unit Price": monitoring_total,
        "Cost Price": monitoring_cost,
        "Line Cost": monitoring_cost,
        "Total": monitoring_total,
        "Profit": monitoring_profit,
        "Profit Margin %": monitoring_margin,
        "Locked": "Yes",
        "Template": "Annual Monitoring"
    }

    df = pd.concat(
        [df, pd.DataFrame([monitoring_row])],
        ignore_index=True
    )

    return df

def load_template_into_quote(template_name):

    if templates_df.empty:
        st.warning("No solution templates found.")
        return

    template_lines = templates_df[
        templates_df["Template Name"] == template_name
    ].copy()

    if template_lines.empty:
        st.warning(f"Template not found: {template_name}")
        return

    product_index = products_df.set_index("Product ID", verify_integrity=True)
    pending_items = []
    missing_items = []

    for _, template_row in template_lines.iterrows():
        product_id = str(template_row["Product ID"]).strip().upper()
        if not product_id or product_id not in product_index.index:
            missing_items.append(product_id or "(blank ID)")
            continue

        product = product_index.loc[product_id]
        qty = float(template_row["Qty"])
        discount = float(template_row["Discount"])
        locked = str(template_row["Locked"]).strip()
        unit_price, cost_price, line_total, line_cost, profit, profit_margin = (
            calculate_line_values(product, qty, discount)
        )
        pending_items.append({
            "Product ID": product_id,
            "Identification": product["Identification"],
            "Product": product["Short Name"],
            "Description": product["Description"],
            "UOM": product["UOM"],
            "Billing": product["Billing"],
            "Qty": qty,
            "Discount": discount,
            "Unit Price": unit_price,
            "Cost Price": cost_price,
            "Line Cost": line_cost,
            "Total": line_total,
            "Profit": profit,
            "Profit Margin %": profit_margin,
            "Locked": locked,
            "Template": template_name,
        })

    if missing_items:
        st.error("Template not loaded. Missing Product IDs: " + ", ".join(missing_items))
        return False

    st.session_state.quote_items.extend(pending_items)
    st.success(f"Loaded template: {template_name} ({len(pending_items)} items)")
    return True


st.sidebar.header("Quote Options")

if st.sidebar.button("Clear Current Quote"):
    st.session_state.editor_epoch += 1

    st.session_state.quote_items = []
    for key in ("quote_kind", "rental_term_months", "rental_prime_pct"):
        st.session_state.pop(key, None)
    st.session_state.saved_monitoring_rows = []
    st.session_state.loaded_quote_number = ""
    st.session_state.base_quote_number = ""
    st.session_state.revision_mode = False
    st.session_state.loaded_existing_quote = False
    st.session_state.dashboard_template_loaded = False
    st.session_state.current_quote_number = ""
    st.session_state.pop("selected_template_from_dashboard", None)
    st.query_params.pop("template", None)
    st.rerun()


saved_quotes = load_saved_quotes()

selected_saved_quote = st.sidebar.selectbox(
    "Load Existing Quote",
    [""] + saved_quotes
)

if st.sidebar.button("Load Quote"):

    if selected_saved_quote:

        quote_data = load_quote_json(
            selected_saved_quote
        )

        st.session_state.editor_epoch += 1
        st.session_state.quote_items = (
            quote_data.get("items", [])
        )

        st.session_state.saved_monitoring_rows = [
            row for row in st.session_state.quote_items
            if str(row.get("Product", "")).strip() == "Annual_Monitoring"
        ]

        st.session_state.customer_name = (
            quote_data.get("customer_name", "")
        )

        st.session_state.company_name = (
            quote_data.get("company_name", "")
        )

        st.session_state.site_name = (
            quote_data.get("site_name", "")
        )

        st.session_state.salesperson = safe_text(
            quote_data.get(
                "salesperson",
                current_user.get("Name", "")
            )
        )

        st.session_state.salesperson_phone = safe_text(
            quote_data.get(
                "salesperson_phone",
                current_user.get("Phone", "")
            )
        )

        st.session_state.salesperson_email = safe_text(
            quote_data.get(
                "salesperson_email",
                current_user.get("Email", "")
            )
        )

        loaded_quote_number = quote_data.get(
            "quote_number",
            ""
        )

        st.session_state.loaded_quote_number = (
            loaded_quote_number
        )

        import re

        base_quote_number = re.sub(
            r"(-R\d+)+$",
            "",
            str(quote_data.get("base_quote_number", "") or loaded_quote_number).strip()
        )

        st.session_state.base_quote_number = (
            base_quote_number
        )
        st.session_state.current_quote_number = loaded_quote_number
        st.session_state.revision_mode = False
        st.session_state.loaded_existing_quote = True
        st.session_state.dashboard_template_loaded = True
        st.session_state.pop("selected_template_from_dashboard", None)
        st.query_params.pop("template", None)

        st.success(
            f"Loaded quote: {selected_saved_quote}"
        )

        st.rerun()


st.session_state.salesperson = safe_text(
    st.session_state.salesperson
)

st.session_state.salesperson_phone = safe_text(
    st.session_state.salesperson_phone
)

st.session_state.salesperson_email = safe_text(
    st.session_state.salesperson_email
)

if st.session_state.get("loaded_existing_quote", False):

    quote_number = st.session_state.current_quote_number

else:

    if st.session_state.revision_mode:

        if not st.session_state.current_quote_number:

            quote_number, revision = generate_revision_quote_number(
                st.session_state.base_quote_number
            )

            st.session_state.current_quote_number = quote_number

        else:

            quote_number = st.session_state.current_quote_number

    else:

        if not st.session_state.current_quote_number:

            quote_number = "Not generated yet"

        else:

            quote_number = st.session_state.current_quote_number


st.sidebar.write("### Quote Number")
st.sidebar.success(quote_number)

# Saved quotations never reach the editable form below.
if st.session_state.loaded_existing_quote or quote_already_saved(quote_number):
    try:
        original = load_quote_json(quote_number)
        approval = gs.get_quote_approval_status(quote_number) or {}
        status = str(approval.get("Status", "")).strip().lower()
        # Read approval records directly as the legacy helper suppresses errors.
        approvals = gs.load_approval_requests()
        if not approvals.empty:
            matches = approvals[approvals["Quote Number"].astype(str).str.strip() == quote_number]
            if not matches.empty:
                status = str(matches.iloc[-1]["Status"]).strip().lower()
        archived = find_original_pdf(quote_number)
    except Exception as exc:
        st.error(f"Cannot verify saved quotation: {exc}")
        st.stop()

    st.header(f"Existing Quotation: {quote_number}")
    st.info("Read only — create a revision to make changes.")
    st.caption(f"Original date: {original.get('date_created', '')}")
    for label, field in [("Customer", "customer_name"), ("Company", "company_name"),
                         ("Site", "site_name"), ("Salesperson", "salesperson")]:
        st.write(f"**{label}:** {original.get(field, '')}")
    original_df = pd.DataFrame(original.get("items", []))
    visible = [c for c in ["Identification", "Product", "Description", "UOM", "Billing",
                            "Qty", "Discount", "Unit Price", "Total"] if c in original_df.columns]
    st.dataframe(original_df[visible], hide_index=True, use_container_width=True)
    if original.get("rental"):
        render_rental_breakdown(original["rental"], original_df)
    for col, label, field in zip(st.columns(3), ["Subtotal", "VAT", "Grand Total"],
                                  ["subtotal", "vat", "total"]):
        col.metric(label, f"R {safe_float(original.get(field)):,.2f}")

    if status == "pending":
        st.warning("Awaiting approval. Printing and editing are disabled.")
    elif status == "rejected":
        st.error("Quotation rejected. Create a revision to resubmit.")
    elif archived:
        try:
            pdf_bytes = gs.download_quote_pdf(quote_number)
            if not pdf_bytes or not pdf_bytes.startswith(b"%PDF-"):
                raise ValueError("Original PDF could not be downloaded.")
            st.download_button("Reprint Original PDF", pdf_bytes,
                               file_name=f"{quote_number}.pdf", mime="application/pdf")
        except Exception as exc:
            st.error(str(exc))
    elif original.get("pdf_path"):
        st.error("The issued PDF is missing from Google Drive. Do not regenerate it; contact the administrator.")
    elif status == "approved":
        st.success("Approved — awaiting first PDF.")
        st.warning("Historical terms, contact details and output format were not fully saved. Verify these before first issue.")
        formats = ["Summarized Quote", "Detailed Quote"]
        original_rental = original.get("rental")
        saved_format = original_rental.get("quote_output_type", "Detailed Quote") if original_rental else formats[0]
        fmt = st.radio(
            "Quote format", formats, index=1 if saved_format == "Detailed Quote" else 0,
            key="approved_format",
        )
        phone = st.text_input("Original salesperson phone", value=original.get("salesperson_phone", ""))
        email = st.text_input("Original salesperson email", value=original.get("salesperson_email", ""))
        first_terms = get_cached_terms()
        st.write("Terms to be used:", first_terms.replace("<br/>", "\n"))
        confirm = st.checkbox("I verified the original contact details, terms and output format.")
        if st.button("Generate first approved PDF", disabled=not confirm or original_df.empty):
            try:
                if find_original_pdf(quote_number):
                    st.rerun()
                users = gs.load_users()
                matches = users[users["Name"].astype(str).str.strip() == str(original.get("salesperson", "")).strip()]
                if len(matches) != 1:
                    raise ValueError("Cannot uniquely identify original salesperson for signature.")
                signature = str(matches.iloc[0].get("Signature File", "")).strip()
                pdf_path = generate_pdf(
                    quote_number=quote_number, customer=original.get("customer_name", ""),
                    company=original.get("company_name", ""), site=original.get("site_name", ""),
                    customer_email=original.get("customer_email", ""), salesperson=original.get("salesperson", ""),
                    salesperson_phone=phone, salesperson_email=email, quote_df=normalise_quote_df(original_df.copy()),
                    subtotal=safe_float(original.get("subtotal")), vat=safe_float(original.get("vat")),
                    total=safe_float(original.get("total")), terms=first_terms,
                    signature_file=signature, quote_output_type=fmt, rental=original.get("rental"))
                link = gs.upload_pdf_to_drive(pdf_path, quote_number)
                if not link:
                    raise RuntimeError("Drive upload not confirmed. Check archive before retrying.")
                record_issued_pdf(quote_number, link)
                st.rerun()
            except Exception as exc:
                st.error(f"First issue failed: {exc}")
    else:
        st.error("No original PDF or confirmed approval found. Contact the administrator.")

    if status != "pending" and (archived or original.get("pdf_path") or status == "rejected"):
        if st.button("Create Revision"):
            st.session_state.editor_epoch += 1
            st.session_state.quote_items = original.get("items", [])
            original_rental = original.get("rental")
            st.session_state.quote_kind = "Rental" if original_rental else "Purchase"
            if original_rental:
                st.session_state.rental_quote_output_type = original_rental.get("quote_output_type", "Detailed Quote")
                st.session_state.rental_term_months = original_rental["term_months"]
                st.session_state.rental_prime_pct = original_rental["prime_pct"]
                st.session_state.quote_items = [
                    row for row in st.session_state.quote_items
                    if row.get("Product ID") != MONITORING_ID
                ]
            for field in ("customer_name", "company_name", "site_name", "salesperson", "salesperson_phone", "salesperson_email"):
                st.session_state[field] = safe_text(original.get(field, ""))
            st.session_state.base_quote_number = original["base_quote_number"]
            st.session_state.current_quote_number = ""
            st.session_state.loaded_existing_quote = False
            st.session_state.revision_mode = True
            st.session_state.dashboard_template_loaded = True
            st.rerun()
    st.stop()


try:
    products_df = get_cached_products()
    terms = get_cached_terms()
    templates_df = get_cached_templates()

except Exception as e:
    import traceback

    st.error(str(e))
    st.code(traceback.format_exc())
    st.stop()


if products_df.empty:
    st.error("No products found in Google Sheet.")
    st.stop()


required_columns = [
    "Product ID",
    "Identification",
    "Short Name",
    "Description",
    "UOM",
    "Selling Price",
    "Billing",
    "Final Cost before profit",
]

missing_columns = [
    col for col in required_columns
    if col not in products_df.columns
]

if missing_columns:
    st.error(f"Missing columns in Products sheet: {missing_columns}")
    st.write("Current columns found:")
    st.write(list(products_df.columns))
    st.stop()


products_df["Identification"] = (
    products_df["Identification"]
    .fillna("General")
    .astype(str)
    .str.strip()
    .replace("", "General")
)

products_df["Short Name"] = (
    products_df["Short Name"]
    .fillna("")
    .astype(str)
    .str.strip()
)

products_df["Description"] = (
    products_df["Description"]
    .fillna("")
    .astype(str)
    .str.strip()
)

products_df["UOM"] = (
    products_df["UOM"]
    .fillna("")
    .astype(str)
    .str.strip()
)

products_df["Billing"] = (
    products_df["Billing"]
    .fillna("")
    .astype(str)
    .str.strip()
)

products_df["Selling Price"] = (
    products_df["Selling Price"]
    .astype(str)
    .str.replace(",", "", regex=False)
    .str.replace("R", "", regex=False)
    .str.strip()
)

products_df["Selling Price"] = pd.to_numeric(
    products_df["Selling Price"],
    errors="coerce"
).fillna(0)

products_df["Final Cost before profit"] = (
    products_df["Final Cost before profit"]
    .astype(str)
    .str.replace(",", "", regex=False)
    .str.replace("R", "", regex=False)
    .str.strip()
)

products_df["Final Cost before profit"] = pd.to_numeric(
    products_df["Final Cost before profit"],
    errors="coerce"
).fillna(0)

query_template = st.query_params.get(
    "template",
    ""
)

session_template = st.session_state.get(
    "selected_template_from_dashboard",
    ""
)

template_to_load = (
    session_template
    or query_template
)

if (
    template_to_load
    and not st.session_state.dashboard_template_loaded
):

    st.session_state.dashboard_template_loaded = bool(
        load_template_into_quote(template_to_load)
    )

    if (
        "selected_template_from_dashboard"
        in st.session_state
    ):
        del st.session_state[
            "selected_template_from_dashboard"
        ]


# =====================================================
# QUOTE DETAILS
# =====================================================

st.header("Quote Details")


customer_col, company_col, site_col = st.columns(3)

with customer_col:
    customer_name = st.text_input(
        "Customer Name",
        key="customer_name"
    )

with company_col:
    company_name = st.text_input(
        "Company",
        key="company_name"
    )

with site_col:
    site_name = st.text_input(
        "Site",
        key="site_name"
    )


st.subheader("Salesperson Details")

sales_col1, sales_col2, sales_col3 = st.columns(3)

with sales_col1:
    salesperson = st.text_input(
        "Salesperson Name",
        key="salesperson"
    )

with sales_col2:
    salesperson_phone = st.text_input(
        "Salesperson Phone",
        key="salesperson_phone"
    )

with sales_col3:
    salesperson_email = st.text_input(
        "Salesperson Email",
        key="salesperson_email"
    )


# =====================================================
# LOAD TEMPLATE
# =====================================================

with st.expander("📦 Load Solution Template", expanded=False):

    if not templates_df.empty:

        template_names = sorted(
            templates_df["Template Name"]
            .dropna()
            .astype(str)
            .unique()
        )

        selected_template = st.selectbox(
            "Select Solution Template",
            [""] + template_names
        )

        if st.button("Load Template Into Quote") and selected_template:

            load_template_into_quote(selected_template)

    else:

        st.info(
            "No solution templates found. "
            "Add a SolutionTemplates tab in Google Sheets."
        )

# =====================================================
# ADD PRODUCTS
# =====================================================

with st.expander("➕ Add Products Manually", expanded=False):

        category_list = sorted(
            products_df["Identification"]
            .dropna()
            .astype(str)
            .unique()
        )

        selected_identification = st.selectbox(
            "Select Main Category",
            category_list
        )

        category_df = products_df[
            products_df["Identification"] == selected_identification
        ].copy()

        product_options = category_df.set_index("Product ID", verify_integrity=True)
        product_list = sorted(product_options.index, key=lambda pid: (
            str(product_options.loc[pid, "Short Name"]), pid
        ))
        selected_product_id = st.selectbox(
            "Select Product",
            product_list,
            format_func=lambda pid: f"{product_options.loc[pid, 'Short Name']} [{pid}]"
        )
        selected = product_options.loc[selected_product_id]

        col1, col2, col3 = st.columns(3)

        with col1:
            qty = st.number_input(
                "Quantity",
                min_value=1,
                value=1,
                step=1
            )

        with col2:
            discount = st.number_input(
                "Discount %",
                min_value=0.0,
                max_value=100.0,
                value=0.0,
                step=0.5
            )

        with col3:
            st.write("Selling Price")
            st.write(f"R {float(selected['Selling Price']):,.2f}")


        st.write("**Full Product Description:**")
        st.write(selected["Description"])


        if st.button("Add To Quote"):

            (
                unit_price,
                cost_price,
                line_total,
                line_cost,
                profit,
                profit_margin,
            ) = calculate_line_values(
                selected,
                qty,
                discount
            )


            
            st.session_state.quote_items.append(
                {
                    "Product ID": selected_product_id,
                    "Identification": selected["Identification"],
                    "Product": selected["Short Name"],
                    "Description": selected["Description"],
                    "UOM": selected.get("UOM", ""),
                    "Billing": selected["Billing"],
                    "Qty": qty,
                    "Discount": discount,
                    "Unit Price": unit_price,
                    "Cost Price": cost_price,
                    "Line Cost": line_cost,
                    "Total": line_total,
                    "Profit": profit,
                    "Profit Margin %": profit_margin,
                    "Locked": "No",
                    "Template": "",
                }
            )

            st.success("Product added")
            st.rerun()


# =====================================================
# QUOTE SUMMARY
# =====================================================

st.header("Quote Summary")

if st.session_state.quote_items:

    quote_df = pd.DataFrame(
    st.session_state.quote_items
    )

    quote_df = normalise_quote_df(quote_df)

    quote_df = quote_df[
        quote_df["Product"]
        .astype(str)
        .str.strip()
        != "Annual_Monitoring"
    ].copy()
    
    edited_df = st.data_editor(
        quote_df,
        use_container_width=True,
        num_rows="dynamic",
        key=f"quote_editor_{st.session_state.editor_epoch}",
        column_order=[
            "Identification",
            "Product",
            "Description",
            "UOM",
            "Billing",
            "Qty",
            "Discount",
            "Unit Price",
            "Total",
            "Profit",
        ],
    )

    edited_df = recalculate_quote_df(edited_df)

    st.session_state.quote_items = (
        edited_df.to_dict("records")
    )

    quote_kind = st.radio("Quote type", ["Purchase", "Rental"], horizontal=True, key="quote_kind")
    rental = None
    if quote_kind == "Rental":
        term_col, prime_col = st.columns(2)
        term = term_col.number_input("Rental period (months)", min_value=1, value=24, step=1,
                                     key="rental_term_months")
        prime = prime_col.number_input("Current prime lending rate (%)", min_value=0.0, value=10.5,
                                       step=0.25, key="rental_prime_pct",
                                       help="Starts with the Renting v3 example rate. Enter the applicable prime rate for this quote.")
        try:
            settings = get_cached_rental_settings()
            ids = edited_df["Product ID"].fillna("").astype(str).str.strip().str.upper()
            explicit_monitoring = ids.eq(MONITORING_ID)
            if explicit_monitoring.any():
                final_df = edited_df.copy()
                final_df.loc[explicit_monitoring, ["Unit Price", "Cost Price"]] *= 12
                final_df.loc[explicit_monitoring, "Product"] = "Annual_Monitoring"
            else:
                final_df = add_annual_monitoring_fee(edited_df)
            final_df = recalculate_quote_df(final_df)
            rental = calculate_rental(final_df, term, prime, settings)
            subtotal, vat, grand_total = rental["subtotal"], rental["vat"], rental["total"]
        except Exception as exc:
            st.error(f"Cannot calculate rental: {exc}")
            st.stop()

        render_rental_breakdown(rental, final_df)
    else:
        final_df = recalculate_quote_df(add_annual_monitoring_fee(edited_df))
        subtotal, vat, grand_total = calculate_totals(final_df)

    col1, col2, col3 = st.columns(3)

    with col1:
        st.metric(
            "Subtotal",
            f"R {subtotal:,.2f}"
        )

    with col2:
        st.metric(
            "VAT",
            f"R {vat:,.2f}"
        )

    with col3:
        st.metric(
            "Initial-term total" if rental else "Grand Total",
            f"R {grand_total:,.2f}"
        )

    st.markdown("### Quote Output Type")

    quote_output_type = st.radio(
        "Select quote format",
        ["Summarized Quote", "Detailed Quote"],
        index=1 if rental else 0,
        horizontal=True,
        key="rental_quote_output_type" if rental else "quote_output_type",
    )
    if rental:
        rental["quote_output_type"] = quote_output_type

    # =====================================================
    # APPROVAL LOGIC
    # =====================================================

    can_approve = (
        str(current_user.get("Can Approve", "No"))
        .strip()
        .lower()
        == "yes"
    )

    approval_limit_raw = str(
        current_user.get("Approval Limit")
        or ""
    ).strip()

    if approval_limit_raw == "":

        if can_approve:
            user_approval_limit = float("inf")
        else:
            user_approval_limit = 0

    else:

        user_approval_limit = safe_float(
            approval_limit_raw,
            0
        )

    approval_required = (
        grand_total > user_approval_limit
    )

    approve_quote = False

    if approval_required:

        st.error(
            f"Approval required. "
            f"Quote total is R {grand_total:,.2f}, "
            f"but your approval limit is "
            f"R {user_approval_limit:,.2f}."
        )

        if can_approve:

            approve_quote = st.checkbox(
                "Approve this quote"
            )

        else:

            st.warning(
                "You are not authorised to approve this quote."
            )

    else:

        approve_quote = True


    is_test_quote = customer_name.strip().casefold() == "test"
    if is_test_quote:
        configured_owner = st.secrets.get("rental_settings_owner_email")
        if not isinstance(configured_owner, str) or not configured_owner.strip():
            st.error(
                "Test preview unavailable. This deployment could not read a nonempty "
                "rental_settings_owner_email from the top level of Streamlit Secrets."
            )
            st.stop()

        signed_in_email = str(current_user.get("Email") or "").strip().casefold()
        if not signed_in_email:
            st.error(
                "Test preview unavailable. The current app login session has no email. "
                "Sign out and back in using the quotation app’s login."
            )
            st.stop()

        if signed_in_email != configured_owner.strip().casefold():
            st.error(
                "Test preview unavailable. The quotation app login email does not match "
                "the owner email configured for this deployment."
            )
            st.stop()

        st.info("Test quote. You can download a PDF preview here.")
        preview_inputs = (
            customer_name, company_name, site_name, salesperson, salesperson_phone,
            salesperson_email, terms, quote_output_type, rental, final_df.to_json(orient="split"),
        )
        if st.session_state.get("test_quote_pdf_inputs") != preview_inputs:
            st.session_state.pop("test_quote_pdf", None)
            st.session_state["test_quote_pdf_inputs"] = preview_inputs
        if st.button("Generate test PDF", key="generate_test_pdf"):
            try:
                with TemporaryDirectory(prefix="quote-preview-") as preview_dir:
                    pdf_path = generate_pdf(
                        quote_number="TEST - PREVIEW",
                        customer=customer_name,
                        company=company_name,
                        site=site_name,
                        customer_email="",
                        salesperson=salesperson,
                        salesperson_phone=salesperson_phone,
                        salesperson_email=salesperson_email,
                        quote_df=final_df,
                        subtotal=subtotal,
                        vat=vat,
                        total=grand_total,
                        terms=terms,
                        signature_file=str(current_user.get("Signature File", "")).strip(),
                        quote_output_type=quote_output_type,
                        output_dir=preview_dir,
                        rental=rental,
                    )
                    st.session_state["test_quote_pdf"] = Path(pdf_path).read_bytes()
            except Exception as exc:
                st.session_state.pop("test_quote_pdf", None)
                st.error(f"Could not generate the test PDF: {exc}")

        if st.session_state.get("test_quote_pdf"):
            st.download_button(
                "Download test PDF",
                data=st.session_state["test_quote_pdf"],
                file_name="TEST-quote-preview.pdf",
                mime="application/pdf",
            )
        st.stop()

    st.session_state.pop("test_quote_pdf", None)

    approval_status = None

    if quote_number != "Not generated yet":
        approval_status = gs.get_quote_approval_status(
            quote_number
        )

    if approval_status:

        status = str(
            approval_status.get("Status", "")
        ).strip().lower()

        if status == "pending":

            st.warning(
                "This quote is awaiting approval."
            )

        elif status == "rejected":

            st.error(
                "This quote was rejected."
            )

            rejection_notes = approval_status.get(
                "Notes",
                ""
            )

            if rejection_notes:

                st.write(
                    f"Reason: {rejection_notes}"
                )

        elif status == "approved":

            st.success(
                f"Quote approved by "
                f"{approval_status.get('Approved By', '')}"
            )


    already_saved = quote_already_saved(
        quote_number
    )

    if already_saved:

        st.warning(
            "This quote has already been generated and saved."
        )

    else:

        required_fields_missing = (
            not customer_name.strip()
            or not company_name.strip()
            or not salesperson.strip()
        )

        if required_fields_missing:

            st.error(
                "Customer Name, Company and Salesperson "
                "are required before saving a quote."
            )

        if st.button("Generate / Save PDF"):

            if required_fields_missing:
                st.stop()
            if rental:
                try:
                    verify_rental_register()
                except Exception as exc:
                    st.error(f"Cannot issue rental quote: {exc}")
                    st.stop()

            if not approve_quote:
            
                if not st.session_state.current_quote_number:

                    quote_number = generate_quote_number(
                        st.session_state.salesperson
                    )

                    st.session_state.current_quote_number = quote_number

                else:

                    quote_number = st.session_state.current_quote_number

                if quote_exists(quote_number) or find_original_pdf(quote_number):
                    st.error("Quotation number already exists. Reload it before proceeding.")
                    st.stop()

                saved_json_path = save_quote_json(
                    quote_number=quote_number,
                    customer_name=customer_name,
                    company_name=company_name,
                    site_name=site_name,
                    customer_email="",
                    salesperson=salesperson,
                    salesperson_phone=salesperson_phone,
                    salesperson_email=salesperson_email,
                    items=final_df.to_dict("records"),
                    subtotal=subtotal,
                    vat=vat,
                    total=grand_total,
                    pdf_path="",
                    rental=rental,
                )

                approval_saved = gs.save_approval_request(
                    quote_number=quote_number,
                    customer=customer_name,
                    company=company_name,
                    salesperson=salesperson,
                    salesperson_email=salesperson_email,
                    quote_total=grand_total,
                    approval_limit=user_approval_limit,
                )

                if approval_saved:

                    st.error(
                        "This quote exceeds your approval limit. "
                        "An approval request has been submitted."
                    )

                    st.info(
                        "Quote detail saved for approval review: "
                        f"{saved_json_path}"
                    )
                    st.rerun()

                else:

                    st.error(
                        "Approval request could not be submitted."
                    )

                st.stop()

            try:
                
                signature_file = str(
                    current_user.get("Signature File", "")
                ).strip()
                
                if not st.session_state.current_quote_number:

                    quote_number = generate_quote_number(
                        st.session_state.salesperson
                    )

                    st.session_state.current_quote_number = quote_number

                else:

                    quote_number = st.session_state.current_quote_number
                    
                if quote_exists(quote_number) or find_original_pdf(quote_number):
                    raise ValueError("Quotation number already exists. Reload it or create a revision.")

                pdf_path = generate_pdf(
                    quote_number=quote_number,
                    customer=customer_name,
                    company=company_name,
                    site=site_name,
                    customer_email="",
                    salesperson=salesperson,
                    salesperson_phone=salesperson_phone,
                    salesperson_email=salesperson_email,
                    quote_df=final_df,
                    subtotal=subtotal,
                    vat=vat,
                    total=grand_total,
                    terms=terms,
                    signature_file=signature_file,
                    quote_output_type=quote_output_type,
                    rental=rental,
                )
                                 
                drive_link = gs.upload_pdf_to_drive(
                    pdf_path,
                    quote_number
                )

                if not drive_link:
                    raise RuntimeError("Google Drive upload not confirmed. Check archive before retrying.")
                st.success("PDF uploaded to Google Drive")

                save_quote_json(
                    quote_number=quote_number,
                    customer_name=customer_name,
                    company_name=company_name,
                    site_name=site_name,
                    customer_email="",
                    salesperson=salesperson,
                    salesperson_phone=salesperson_phone,
                    salesperson_email=salesperson_email,
                    items=final_df.to_dict("records"),
                    subtotal=subtotal,
                    vat=vat,
                    total=grand_total,
                    pdf_path=drive_link,
                    rental=rental,
                )

                st.success(
                    "Quote saved successfully."
                )

                st.rerun()

            except Exception as e:

                import traceback

                st.error(str(e))
                st.code(traceback.format_exc())

else:

    st.info("No products added yet.")
