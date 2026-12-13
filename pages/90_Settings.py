import logging
from math import isfinite

import streamlit as st

from modules.auth import logout_button, require_login
from modules.quote_logic import get_spreadsheet
from modules.ui import render_header


RENTAL_SETTINGS_RANGE = "D1:E3"
RENTAL_SETTING_KEYS = ("RentalPrimePlusPct", "RentalEarlyRecoveryMonths", "RentalSecondTerm")
DEFAULT_SETTINGS = (2.0, 12, "Extend")
SECOND_TERM_OPTIONS = ("Extend", "New")


def read_rental_settings(sheet):
    rows = sheet.get(RENTAL_SETTINGS_RANGE)
    if not rows:
        return DEFAULT_SETTINGS

    if (
        len(rows) != len(RENTAL_SETTING_KEYS)
        or any(len(row) != 2 for row in rows)
        or tuple(row[0] for row in rows) != RENTAL_SETTING_KEYS
    ):
        raise ValueError("The rental settings range contains unexpected entries.")

    spread = float(rows[0][1])
    recovery = float(rows[1][1])
    second_term = rows[2][1]
    if (
        not isfinite(spread) or spread < 0
        or not recovery.is_integer() or recovery < 0
        or second_term not in SECOND_TERM_OPTIONS
    ):
        raise ValueError("The saved rental settings contain an invalid value.")

    return spread, int(recovery), second_term


def main():
    st.set_page_config(page_title="Settings", layout="wide")
    user = require_login()
    render_header()
    logout_button()
    st.title("Settings")

    owner_email = str(st.secrets.get("eduplessis@accusense.net", "")).strip().casefold()
    user_email = str(user.get("Email", "")).strip().casefold()
    if not owner_email or user_email != owner_email:
        st.error("This page is restricted to the configured owner account.")
        st.stop()

    try:
        sheet = get_spreadsheet().worksheet("Settings")
        spread, recovery, second_term = read_rental_settings(sheet)
    except (TypeError, ValueError) as exc:
        st.error(str(exc))
        st.stop()
    except Exception:
        logging.exception("Could not read rental settings")
        st.error("Google Sheets could not load the rental settings.")
        st.stop()

    st.subheader("Rental defaults")
    with st.form("rental_defaults"):
        spread = st.number_input("Prime Plus (percentage points)", min_value=0.0, value=spread, step=0.25)
        recovery = st.number_input("Early recovery (months)", min_value=0, value=recovery, step=1)
        second_term = st.selectbox("Second-term option", SECOND_TERM_OPTIONS, index=SECOND_TERM_OPTIONS.index(second_term))
        submitted = st.form_submit_button("Save rental settings")

    if submitted:
        values = [[key, value] for key, value in zip(RENTAL_SETTING_KEYS, (spread, recovery, second_term))]
        try:
            sheet.update(range_name=RENTAL_SETTINGS_RANGE, values=values, raw=True)
        except Exception:
            logging.exception("Could not save rental settings")
            st.error("Google Sheets could not save the rental settings.")
        else:
            st.success("Rental settings saved.")

    st.markdown("#### Values calculated per quote")
    st.write("Customer rate = current prime + Prime Plus")
    st.write("Financing period = rental term")
    st.write("Customer payback period = rental term − early recovery")


if __name__ == "__main__":
    main()
