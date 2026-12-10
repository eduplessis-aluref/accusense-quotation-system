
import os
import json
import streamlit as st
import gspread
import pandas as pd

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


# ============================================================
# GOOGLE SHEETS CONFIGURATION
# ============================================================

SPREADSHEET_NAME = "AccuSense Quote Database"

SPREADSHEET_ID = "16ch_vgWWpf_ZxD64aAWCMUd2TyPJhv-QcCai0m7l3pI"

QUOTE_DRIVE_FOLDER_ID = "1jB8i_B3uUW4tQHoQYfyEmgGoq9q1ItRd"

scope = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]


# ============================================================
# GOOGLE CREDENTIALS
# ============================================================

def get_credentials():

    if "gcp_service_account_json" in st.secrets:

        service_account_info = json.loads(
            st.secrets["gcp_service_account_json"]
        )

        return Credentials.from_service_account_info(
            service_account_info,
            scopes=scope
        )

    if "gcp_service_account" in st.secrets:

        service_account_info = dict(
            st.secrets["gcp_service_account"]
        )

        return Credentials.from_service_account_info(
            service_account_info,
            scopes=scope
        )

    if os.path.exists("credentials.json"):

        return Credentials.from_service_account_file(
            "credentials.json",
            scopes=scope
        )

    st.error(
        "Google credentials not found. "
        "Add credentials in Streamlit Cloud secrets."
    )

    st.stop()


creds = get_credentials()
client = gspread.authorize(creds)


# ============================================================
# DATABASE CONNECTION
# ============================================================

def get_spreadsheet():

    return client.open_by_key(SPREADSHEET_ID)


def get_worksheet(worksheet_name):

    return get_spreadsheet().worksheet(worksheet_name)


# ============================================================
# GENERAL WORKSHEET READER
# ============================================================

def read_worksheet(worksheet_name):

    sheet = get_worksheet(worksheet_name)

    data = sheet.get_all_values()

    if not data:
        return pd.DataFrame()

    headers = [
        str(h).strip()
        for h in data[0]
    ]

    df = pd.DataFrame(
        data[1:],
        columns=headers
    )

    # Remove completely empty rows
    df = df.replace(r"^\s*$", pd.NA, regex=True)
    df = df.dropna(how="all")
    df = df.fillna("")

    return df


def clean_text_column(df, column):

    if column in df.columns:

        df[column] = (
            df[column]
            .fillna("")
            .astype(str)
            .str.strip()
        )

    return df


def validate_required_columns(df, required_columns, sheet_name):

    missing_columns = [
        col for col in required_columns
        if col not in df.columns
    ]

    if missing_columns:

        raise ValueError(
            f"{sheet_name} is missing required columns: "
            + ", ".join(missing_columns)
        )


# ============================================================
# LOAD PRODUCTS
# ============================================================

def load_products():

    try:

        df = read_worksheet("Products")

        required_columns = [
            "Identification",
            "Short Name",
            "Description",
            "UOM",
            "Selling Price",
            "Billing",
            "Supplier Standard",
            "Supplier Discount",
            "Final Cost before profit",
            "Profit margin %",
            "Product ID"
        ]

        validate_required_columns(
            df,
            required_columns,
            "Products"
        )

        if df.empty:
            return df

        text_columns = [
            "Identification",
            "Short Name",
            "Description",
            "UOM",
            "Billing",
            "Product ID"
        ]

        for col in text_columns:
            df = clean_text_column(df, col)

        # Ignore empty or non-product rows
        df = df[
            (df["Short Name"] != "") |
            (df["Product ID"] != "")
        ].copy()

        # Standardise Product IDs
        df["Product ID"] = (
            df["Product ID"]
            .str.upper()
            .str.strip()
        )

        # Check for missing Product IDs
        missing_ids = df[
            df["Product ID"] == ""
        ]

        if not missing_ids.empty:

            st.error(
                "Products without Product IDs: "
                + ", ".join(
                    missing_ids["Short Name"].tolist()
                )
            )

            return pd.DataFrame()

        # Check for duplicate Product IDs
        duplicate_ids = df[
            df["Product ID"].duplicated(keep=False)
        ]

        if not duplicate_ids.empty:

            duplicates = (
                duplicate_ids["Product ID"]
                .unique()
                .tolist()
            )

            st.error(
                "Duplicate Product IDs in Products sheet: "
                + ", ".join(duplicates)
            )

            return pd.DataFrame()

        # Convert Selling Price to numeric
        df["Selling Price"] = (
            df["Selling Price"]
            .astype(str)
            .str.replace(",", "", regex=False)
            .str.replace("R", "", regex=False)
            .str.strip()
        )

        df["Selling Price"] = pd.to_numeric(
            df["Selling Price"],
            errors="coerce"
        ).fillna(0)

        return df.reset_index(drop=True)

    except Exception as e:

        st.error(f"Product load error: {e}")

        return pd.DataFrame()


# ============================================================
# LOAD SOLUTION TEMPLATES
# ============================================================

def load_solution_templates():

    try:

        df = read_worksheet("SolutionTemplates")

        required_columns = [
            "Template Name",
            "Line No",
            "Short Name",
            "Description",
            "Qty",
            "Discount",
            "Locked",
            "Product ID"
        ]

        validate_required_columns(
            df,
            required_columns,
            "SolutionTemplates"
        )

        if df.empty:
            return df

        text_columns = [
            "Template Name",
            "Short Name",
            "Description",
            "Locked",
            "Product ID"
        ]

        for col in text_columns:
            df = clean_text_column(df, col)

        # Remove rows without a template name
        df = df[
            df["Template Name"] != ""
        ].copy()

        # Standardise Product IDs
        df["Product ID"] = (
            df["Product ID"]
            .str.upper()
            .str.strip()
        )

        # Check for missing Product IDs
        missing_ids = df[
            df["Product ID"] == ""
        ]

        if not missing_ids.empty:

            affected_templates = (
                missing_ids["Template Name"]
                .unique()
                .tolist()
            )

            st.error(
                "Missing Product IDs in solution templates: "
                + ", ".join(affected_templates)
            )

            return pd.DataFrame()

        # Convert quantity
        df["Qty"] = pd.to_numeric(
            df["Qty"],
            errors="coerce"
        ).fillna(1)

        # Convert discount
        df["Discount"] = pd.to_numeric(
            df["Discount"]
            .astype(str)
            .str.replace("%", "", regex=False)
            .str.strip(),
            errors="coerce"
        ).fillna(0)

        # Convert line number
        df["Line No"] = pd.to_numeric(
            df["Line No"],
            errors="coerce"
        ).fillna(0)

        df = df.sort_values(
            by=[
                "Template Name",
                "Line No"
            ]
        )

        return df.reset_index(drop=True)

    except Exception as e:

        st.error(f"Template load error: {e}")

        return pd.DataFrame()


# ============================================================
# LOAD TERMS AND CONDITIONS
# ============================================================

def load_terms():

    try:

        sheet = get_worksheet("Terms")

        data = sheet.get_all_values()

        terms = ""

        for row in data[1:]:

            if len(row) > 0:

                text = str(row[0]).strip()

                if text != "":

                    terms += f"• {text}<br/>"

        return terms

    except Exception:

        return """
        • Prices exclude VAT<br/>
        • Valid for 30 days<br/>
        • Delivery subject to stock availability<br/>
        """


# ============================================================
# SAVE QUOTATION
# ============================================================

def save_quote(
    quote_number,
    customer,
    company,
    salesperson,
    subtotal,
    vat,
    total,
    quote_df
):

    try:

        quotes_sheet = get_worksheet("QuoteRegister")

        quotes_sheet.append_row([
            quote_number,
            customer,
            company,
            salesperson,
            subtotal,
            vat,
            total
        ])

        return True

    except Exception as e:

        print(f"Save quote error: {e}")

        return False


# ============================================================
# LOAD USERS
# ============================================================

def load_users():

    try:

        df = read_worksheet("Users")

        return df

    except Exception as e:

        st.error(f"User load error: {e}")

        return pd.DataFrame()


# ============================================================
# SAVE APPROVAL REQUEST
# ============================================================

def save_approval_request(
    quote_number,
    customer,
    company,
    salesperson,
    salesperson_email,
    quote_total,
    approval_limit
):

    try:

        from datetime import datetime

        sheet = get_worksheet("ApprovalRequests")

        sheet.append_row([
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            quote_number,
            customer,
            company,
            salesperson,
            salesperson_email,
            quote_total,
            approval_limit,
            "Pending",
            "",
            "",
            ""
        ])

        return True

    except Exception as e:

        st.error(f"Approval request save error: {e}")

        return False


# ============================================================
# LOAD APPROVAL REQUESTS
# ============================================================

def load_approval_requests():

    sheet = get_worksheet("ApprovalRequests")

    data = sheet.get_all_records()

    return pd.DataFrame(data)


# ============================================================
# UPDATE APPROVAL STATUS
# ============================================================

def update_approval_status(
    row_number,
    status,
    approved_by,
    notes=""
):

    from datetime import datetime

    sheet = get_worksheet("ApprovalRequests")

    sheet.update_cell(
        row_number,
        9,
        status
    )

    sheet.update_cell(
        row_number,
        10,
        approved_by
    )

    sheet.update_cell(
        row_number,
        11,
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )

    sheet.update_cell(
        row_number,
        12,
        notes
    )

    return True


# ============================================================
# GET QUOTE APPROVAL STATUS
# ============================================================

def get_quote_approval_status(quote_number):

    try:

        sheet = get_worksheet("ApprovalRequests")

        data = sheet.get_all_records()

        df = pd.DataFrame(data)

        if df.empty:
            return None

        matches = df[
            df["Quote Number"].astype(str)
            == str(quote_number)
        ]

        if matches.empty:
            return None

        latest = matches.iloc[-1]

        return {
            "Status": latest.get("Status", ""),
            "Approved By": latest.get("Approved By", ""),
            "Approved Date": latest.get("Approved Date", ""),
            "Notes": latest.get("Notes", "")
        }

    except Exception:

        return None


# ============================================================
# UPLOAD PDF TO GOOGLE DRIVE
# ============================================================

def upload_pdf_to_drive(pdf_path, quote_number):

    try:

        drive_service = build(
            "drive",
            "v3",
            credentials=creds
        )

        file_metadata = {
            "name": f"{quote_number}.pdf",
            "parents": [QUOTE_DRIVE_FOLDER_ID]
        }

        media = MediaFileUpload(
            pdf_path,
            mimetype="application/pdf"
        )

        uploaded_file = drive_service.files().create(
            body=file_metadata,
            media_body=media,
            fields="id, webViewLink",
            supportsAllDrives=True
        ).execute()

        return uploaded_file.get(
            "webViewLink",
            ""
        )

    except Exception as e:

        print(f"Drive upload error: {e}")

        return ""

# ============================================================
# RETRIEVE ORIGINAL QUOTATION PDF FROM GOOGLE DRIVE
# ============================================================

def download_quote_pdf(quote_number):

    import io
    from googleapiclient.http import MediaIoBaseDownload

    try:

        quote_number = str(quote_number).strip()

        if not quote_number:
            return None

        drive_service = build(
            "drive",
            "v3",
            credentials=creds
        )

        filename = f"{quote_number}.pdf"

        safe_filename = (
            filename
            .replace("\\", "\\\\")
            .replace("'", "\\'")
        )

        query = (
            f"'{QUOTE_DRIVE_FOLDER_ID}' in parents "
            f"and name = '{safe_filename}' "
            "and mimeType = 'application/pdf' "
            "and trashed = false"
        )

        results = drive_service.files().list(
            q=query,
            fields="nextPageToken, files(id, name, createdTime)",
            pageSize=100,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()

        files = results.get("files", [])

        if not files:
            return None

        if len(files) > 1 or results.get("nextPageToken"):

            st.error(
                f"Multiple PDF files exist for {quote_number}. "
                "Please verify the original quotation in Google Drive."
            )

            return None

        file_id = files[0]["id"]

        request = drive_service.files().get_media(
            fileId=file_id,
            supportsAllDrives=True
        )

        file_buffer = io.BytesIO()

        downloader = MediaIoBaseDownload(
            file_buffer,
            request
        )

        done = False

        while not done:

            status, done = downloader.next_chunk()

        return file_buffer.getvalue()

    except Exception as e:

        st.error(
            f"Unable to retrieve original quotation PDF: {e}"
        )

        return None
