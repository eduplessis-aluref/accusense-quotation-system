import streamlit as st

page = st.navigation([
    st.Page("dashboard_home.py", title="Dashboard", default=True),
    st.Page("pages/01_Create_Quote.py", title="Create Quote"),
    st.Page("pages/02_My_Pending_Quotes.py", title="My Pending Quotes"),
    st.Page("pages/03_Approvals.py", title="Approvals"),
    st.Page("pages/04_Sales_Report.py", title="Sales Report"),
    st.Page("pages/05_Help_User_Manual.py", title="Help & User Manual"),
    st.Page("pages/90_Settings.py", title="Settings"),
])

page.run()