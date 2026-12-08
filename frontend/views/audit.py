import pandas as pd
import streamlit as st

import api_client as api

st.title("Audit Logs")
action = st.text_input("Filter by action (e.g. draft_approve, login, document_view_original)")
try:
    ev = api.get("/audit", params={"action": action} if action else {})["events"]
    st.dataframe(pd.DataFrame(ev), hide_index=True, use_container_width=True)
except api.ApiError as e:
    st.error(e.detail)
