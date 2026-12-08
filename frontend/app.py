"""Freight Hold Assistant - staff application (Streamlit).

Run: streamlit run frontend/app.py
Navigation is built from the user's role; the API enforces every permission again.
"""
import streamlit as st

import api_client as api

st.set_page_config(page_title="Freight Hold Assistant", page_icon=":ship:", layout="wide")


def login_view():
    st.title("Freight Hold Assistant")
    st.caption("Selat Bestari Logistics - staff sign-in")
    with st.form("login"):
        u = st.text_input("Username")
        p = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            try:
                res = api.post("/auth/login", json={"username": u, "password": p})
                st.session_state.update(token=res["token"], user=res["user"])
                st.session_state["pending_at_login"] = res["pending_reviews"]
                st.rerun()
            except api.ApiError as e:
                st.error(e.detail)


def logout():
    try:
        api.post("/auth/logout")
    except api.ApiError:
        pass
    st.session_state.clear()
    st.rerun()


if "token" not in st.session_state:
    login_view()
    st.stop()

user = st.session_state["user"]
perms = set(user["permissions"])

with st.sidebar:
    st.markdown(f"**{user['full_name']}**  \n_{user['role']}_")
    try:
        me = api.get("/auth/me")
        n = me["pending_reviews"]
        if n:
            st.warning(f"{n} drafted repl{'y' if n == 1 else 'ies'} waiting for your approval")
    except api.ApiError:
        pass
    if st.button("Sign out"):
        logout()

pages = [st.Page("views/dashboard.py", title="Dashboard", icon=":material/dashboard:", default=True)]
if "shipments.investigate" in perms:
    pages.append(st.Page("views/investigation.py", title="Shipment Investigation", icon=":material/search:"))
if "drafts.view" in perms:
    pages.append(st.Page("views/tickets.py", title="Tickets", icon=":material/inbox:"))
    pages.append(st.Page("views/approval.py", title="Reply Approval", icon=":material/task_alt:"))
if "staff_chat.use" in perms:
    pages.append(st.Page("views/chatbot.py", title="Staff Chatbot", icon=":material/chat:"))
if "documents.view_masked" in perms:
    pages.append(st.Page("views/document_viewer.py", title="Document Viewer", icon=":material/description:"))
if perms & {"audit.view_all", "audit.view_admin", "audit.view_own"}:
    pages.append(st.Page("views/audit.py", title="Audit Logs", icon=":material/history:"))
if "users.manage" in perms:
    pages.append(st.Page("views/admin.py", title="Administration", icon=":material/admin_panel_settings:"))

st.navigation(pages).run()
