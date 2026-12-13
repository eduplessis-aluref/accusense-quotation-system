
import os
import time
import json
import datetime
import re
import pandas as pd


QUOTE_FOLDER = "output/Quotes"

SPREADSHEET_NAME = "AccuSense Quote Database"

SPREADSHEET_ID = "16ch_vgWWpf_ZxD64aAWCMUd2TyPJhv-QcCai0m7l3pI"


# ============================================================
# ENSURE LOCAL QUOTATION FOLDER EXISTS
# ============================================================

def ensure_quote_folder():
    os.makedirs(QUOTE_FOLDER, exist_ok=True)


# ============================================================
# GOOGLE SHEETS CONNECTION
# ============================================================

def get_google_client():
    from modules.google_sheets import client
    return client


def get_spreadsheet():
    client = get_google_client()
    return client.open_by_key(SPREADSHEET_ID)


# ============================================================
# CHECK WHETHER QUOTATION ALREADY EXISTS
# ============================================================

def quote_exists(quote_number):

    quote_number = str(quote_number or "").strip()

    if not quote_number:
        return False

    if quote_number == "Not generated yet":
        return False

    spreadsheet = get_spreadsheet()

    register_sheet = spreadsheet.worksheet("QuoteRegister")

    rows = register_sheet.get_all_records()

    return any(
        str(row.get("Quote Number", "")).strip() == quote_number
        for row in rows
    )


# ============================================================
# GENERATE NEW QUOTATION NUMBER
# ============================================================

def generate_quote_number(salesperson=""):

    spreadsheet = get_spreadsheet()

    settings_sheet = spreadsheet.worksheet("Settings")

    current_number_raw = settings_sheet.acell("B1").value

    try:
        current_number = int(current_number_raw)

    except (ValueError, TypeError):
        raise ValueError(
            "Invalid quotation counter in Settings!B1."
        )

    if current_number < 1:
        raise ValueError(
            "Quotation counter must be greater than zero."
        )

    date_part = datetime.datetime.now().strftime("%Y%m%d")

    register_sheet = spreadsheet.worksheet("QuoteRegister")

    existing_numbers = {
        str(row.get("Quote Number", "")).strip()
        for row in register_sheet.get_all_records()
    }

    quote_number = f"Q-{date_part}-{current_number}"

    while quote_number in existing_numbers:

        current_number += 1

        quote_number = f"Q-{date_part}-{current_number}"

    next_number = current_number + 1

    settings_sheet.update(
        range_name="B1",
        values=[[next_number]]
    )

    return quote_number


# ============================================================
# GET BASE QUOTATION NUMBER
# ============================================================

def get_base_quote_number(quote_number):

    quote_number = str(quote_number or "").strip()

    return re.sub(
        r"(-R\d+)+$",
        "",
        quote_number
    )


# ============================================================
# GET REVISION LABEL
# ============================================================

def get_revision_label(quote_number):

    quote_number = str(quote_number or "").strip()

    revision_match = re.search(
        r"-R(\d+)$",
        quote_number
    )

    if revision_match:

        revision_number = int(
            revision_match.group(1)
        )

        return f"R{revision_number:02d}"

    return "ORIGINAL"


# ============================================================
# DETERMINE NEXT REVISION NUMBER
# ============================================================

def next_revision_number(base_quote_number):

    spreadsheet = get_spreadsheet()

    register_sheet = spreadsheet.worksheet("QuoteRegister")

    rows = register_sheet.get_all_records()

    clean_base = get_base_quote_number(
        base_quote_number
    )

    if not clean_base:
        raise ValueError(
            "A valid base quotation number is required."
        )

    highest_revision = 0

    for row in rows:

        quote_number = str(
            row.get("Quote Number", "")
        ).strip()

        row_base = get_base_quote_number(
            quote_number
        )

        if row_base == clean_base:

            match = re.search(
                r"-R(\d+)$",
                quote_number
            )

            if match:

                rev_num = int(
                    match.group(1)
                )

                highest_revision = max(
                    highest_revision,
                    rev_num
                )

    return highest_revision + 1


# ============================================================
# GENERATE REVISION QUOTATION NUMBER
# ============================================================

def generate_revision_quote_number(base_quote_number):

    base_quote_number = get_base_quote_number(
        base_quote_number
    )

    revision_number = next_revision_number(
        base_quote_number
    )

    revision_label = f"R{revision_number:02d}"

    revision_quote_number = (
        f"{base_quote_number}-{revision_label}"
    )

    return (
        revision_quote_number,
        revision_label
    )


# ============================================================
# CALCULATE QUOTATION TOTALS
# ============================================================

def calculate_totals(quote_df):

    if quote_df is None or quote_df.empty:

        return 0.0, 0.0, 0.0

    df = quote_df.copy()

    df["Qty"] = pd.to_numeric(
        df["Qty"],
        errors="coerce"
    ).fillna(0)

    df["Unit Price"] = pd.to_numeric(
        df["Unit Price"],
        errors="coerce"
    ).fillna(0)

    df["Discount"] = pd.to_numeric(
        df["Discount"],
        errors="coerce"
    ).fillna(0)

    df["Total"] = (
        df["Qty"]
        * df["Unit Price"]
        * (1 - df["Discount"] / 100)
    )

    subtotal = float(
        df["Total"].sum()
    )

    vat = subtotal * 0.15

    grand_total = subtotal + vat

    return subtotal, vat, grand_total


# ============================================================
# SAVE QUOTATION JSON
# ============================================================

def save_quote_json(
    quote_number,
    customer_name,
    company_name,
    site_name,
    customer_email,
    salesperson,
    salesperson_phone,
    salesperson_email,
    items,
    subtotal,
    vat,
    total,
    pdf_path,
    rental=None,
):

    ensure_quote_folder()

    quote_number = str(
        quote_number or ""
    ).strip()

    if not quote_number:
        raise ValueError(
            "A valid quotation number is required."
        )

    date_created = datetime.datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    base_quote_number = get_base_quote_number(
        quote_number
    )

    revision = get_revision_label(
        quote_number
    )

    quote_data = {
        "rental": rental,

        "quote_number": quote_number,

        "base_quote_number": base_quote_number,

        "revision": revision,

        "date_created": date_created,

        "customer_name": customer_name,

        "company_name": company_name,

        "site_name": site_name,

        "customer_email": customer_email,

        "salesperson": salesperson,

        "salesperson_phone": salesperson_phone,

        "salesperson_email": salesperson_email,

        "items": items,

        "subtotal": subtotal,

        "vat": vat,

        "total": total,

        "pdf_path": pdf_path

    }

    file_path = os.path.join(
        QUOTE_FOLDER,
        f"{quote_number}.json"
    )

    save_quote_to_google_sheets(
        quote_data
    )

    with open(
        file_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            quote_data,
            f,
            indent=4,
            ensure_ascii=False
        )

    return file_path


# ============================================================
# SAVE QUOTATION TO GOOGLE SHEETS
# ============================================================

RENTAL_REGISTER_HEADER = "Rental Details"


def verify_rental_register(register_sheet=None):
    if register_sheet is None:
        register_sheet = get_spreadsheet().worksheet("QuoteRegister")
    if register_sheet.acell("M1").value != RENTAL_REGISTER_HEADER:
        raise ValueError("Set QuoteRegister cell M1 to Rental Details before issuing a rental quote.")


def save_quote_to_google_sheets(quote_data):

    for attempt in range(3):

        try:

            spreadsheet = get_spreadsheet()

            register_sheet = spreadsheet.worksheet(
                "QuoteRegister"
            )

            items_sheet = spreadsheet.worksheet(
                "QuoteItems"
            )

            rental = quote_data.get("rental")
            if rental:
                verify_rental_register(register_sheet)
            register_row = [

                quote_data["quote_number"],

                quote_data["base_quote_number"],

                quote_data["revision"],

                quote_data["date_created"],

                quote_data["salesperson"],

                quote_data["customer_name"],

                quote_data["company_name"],

                quote_data["site_name"],

                round(
                    float(quote_data["subtotal"]),
                    2
                ),

                round(
                    float(quote_data["vat"]),
                    2
                ),

                round(
                    float(quote_data["total"]),
                    2
                ),

                quote_data["pdf_path"]

            ]
            if rental:
                register_row.append(json.dumps(rental, allow_nan=False))
            register_sheet.append_row(register_row)

            item_rows = []

            for idx, item in enumerate(
                quote_data["items"],
                start=1
            ):

                item_rows.append([

                    quote_data["quote_number"],

                    idx,

                    item.get("Identification", ""),

                    item.get("Product", ""),

                    item.get("Description", ""),

                    item.get("Billing", ""),

                    item.get("Qty", 0),

                    item.get("Discount", 0),

                    item.get("Unit Price", 0),

                    item.get("Cost Price", 0),

                    item.get("Line Cost", 0),

                    item.get("Total", 0),

                    item.get("Profit", 0),

                    item.get("Profit Margin %", 0),

                    item.get("Template", "")

                ])

            if item_rows:

                items_sheet.append_rows(
                    item_rows
                )

            return True

        except Exception as e:

            if "429" in str(e) and attempt < 2:

                time.sleep(10)

                continue

            raise


# ============================================================
# LOAD ALL PREVIOUS QUOTATION NUMBERS
# ============================================================

def load_saved_quotes():

    try:

        spreadsheet = get_spreadsheet()

        register_sheet = spreadsheet.worksheet(
            "QuoteRegister"
        )

        rows = register_sheet.get_all_records()

        quote_numbers = []

        for row in rows:

            quote_number = str(
                row.get("Quote Number", "")
            ).strip()

            if quote_number:

                quote_numbers.append(
                    quote_number
                )

        return sorted(
            list(set(quote_numbers)),
            reverse=True
        )

    except Exception as e:

        print(
            f"Load saved quotes error: {e}"
        )

        return []


# ============================================================
# LOAD HISTORICAL QUOTATION
# ============================================================

def load_quote_json(quote_number):

    quote_number = str(
        quote_number or ""
    ).strip()

    if not quote_number:

        raise ValueError(
            "No quotation number was supplied."
        )

    spreadsheet = get_spreadsheet()

    register_sheet = spreadsheet.worksheet(
        "QuoteRegister"
    )

    items_sheet = spreadsheet.worksheet(
        "QuoteItems"
    )

    register_rows = register_sheet.get_all_records()

    item_rows = items_sheet.get_all_records()

    selected_register = None

    for row in register_rows:

        saved_quote_number = str(
            row.get("Quote Number", "")
        ).strip()

        if saved_quote_number == quote_number:

            selected_register = row

            break

    if selected_register is None:

        raise ValueError(
            f"Quote not found: {quote_number}"
        )

    rental_text = selected_register.get(RENTAL_REGISTER_HEADER)
    rental = json.loads(rental_text) if rental_text else None
    items = []
    for row in item_rows:

        saved_quote_number = str(
            row.get("Quote Number", "")
        ).strip()

        if saved_quote_number == quote_number:
            product_id = row.get("Product ID", "")
            if rental:
                line_number = int(row["Line No"])
                if not 1 <= line_number <= len(rental["product_ids"]):
                    raise ValueError("Saved rental item number is outside the original quotation.")
                product_id = rental["product_ids"][line_number - 1]
            items.append({

                "Product ID": product_id,

                "Identification": row.get(
                    "Identification", ""
                ),

                "Product": row.get(
                    "Product", ""
                ),

                "Description": row.get(
                    "Description", ""
                ),

                "UOM": row.get(
                    "UOM", ""
                ),

                "Billing": row.get(
                    "Billing", ""
                ),

                "Qty": row.get(
                    "Qty", 1
                ),

                "Discount": row.get(
                    "Discount", 0
                ),

                "Unit Price": row.get(
                    "Unit Price", 0
                ),

                "Cost Price": row.get(
                    "Cost Price", 0
                ),

                "Line Cost": row.get(
                    "Line Cost", 0
                ),

                "Total": row.get(
                    "Total", 0
                ),

                "Profit": row.get(
                    "Profit", 0
                ),

                "Profit Margin %": row.get(
                    "Profit Margin %", 0
                ),

                "Locked": row.get(
                    "Locked", ""
                ),

                "Template": row.get(
                    "Template", ""
                )

            })

    return {

        "quote_number": quote_number,

        "base_quote_number": get_base_quote_number(
            quote_number
        ),

        "revision": get_revision_label(
            quote_number
        ),

        "date_created": selected_register.get(
            "Date Created", ""
        ),

        "customer_name": selected_register.get(
            "Customer", ""
        ),

        "company_name": selected_register.get(
            "Company", ""
        ),

        "site_name": selected_register.get(
            "Site", ""
        ),

        "customer_email": selected_register.get(
            "Customer Email", ""
        ),

        "salesperson": selected_register.get(
            "Salesperson", ""
        ),

        "salesperson_phone": selected_register.get(
            "Salesperson Phone", ""
        ),

        "salesperson_email": selected_register.get(
            "Salesperson Email", ""
        ),

        "items": items,
        "rental": rental,

        "subtotal": selected_register.get(
            "Subtotal", 0
        ),

        "vat": selected_register.get(
            "VAT", 0
        ),

        "total": selected_register.get(
            "Total", 0
        ),

        "pdf_path": selected_register.get(
            "PDF Path", ""
        )

    }


# ============================================================
# RETRIEVE ORIGINAL QUOTATION PDF
# ============================================================

def retrieve_original_quote_pdf(quote_number):

    quote_number = str(
        quote_number or ""
    ).strip()

    if not quote_number:

        raise ValueError(
            "No quotation number was supplied."
        )

    if not quote_exists(quote_number):

        raise ValueError(
            f"Quotation not found: {quote_number}"
        )

    from modules.google_sheets import download_quote_pdf

    pdf_data = download_quote_pdf(
        quote_number
    )

    if not pdf_data:

        raise FileNotFoundError(
            f"Original PDF not found for {quote_number}. "
            "The original quotation cannot be reprinted."
        )

    return pdf_data


# ============================================================
# CHECK WHETHER EXISTING QUOTATION CAN BE EDITED
# ============================================================

def validate_quote_edit(
    quote_number,
    revision_mode=False
):

    quote_number = str(
        quote_number or ""
    ).strip()

    if not quote_number:

        return True

    if quote_number == "Not generated yet":

        return True

    if quote_exists(quote_number):

        raise PermissionError(
            f"Quotation {quote_number} already exists "
            "and cannot be modified. "
            "Create a new revision to make changes."
        )

    return True
