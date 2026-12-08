import pandas as pd
import streamlit as st

import api_client as api
from components.widgets import citations, similar_cases

st.title("Staff Chatbot")
st.caption("Read-only. Ask about procedures and closed cases (with citations) or about tickets you may see. "
           "It cannot approve, send or change anything.")

hist = st.session_state.setdefault("chat", [])
for role, content in hist:
    with st.chat_message(role):
        if isinstance(content, str):
            st.markdown(content)
        else:
            st.markdown(content["answer"])
            if content.get("tickets"):
                st.dataframe(pd.DataFrame(content["tickets"]), hide_index=True)
            if content.get("citations"):
                st.markdown("**Sources**")
                citations(content["citations"])
            similar_cases(content.get("similar_cases"))

q = st.chat_input("e.g. What do we do when a permit is pending?  /  Which tickets are overdue?")
if q:
    hist.append(("user", q))
    try:
        res = api.post("/staff-chat/query", json={"question": q})
    except api.ApiError as e:
        res = {"answer": f"Error: {e.detail}"}
    hist.append(("assistant", res))
    st.rerun()
