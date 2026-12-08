import pandas as pd
import streamlit as st

import api_client as api

st.title("Administration")
st.caption("Admins manage users, roles, Telegram links and procedures. Admins cannot approve or send replies.")
t1, t2, t3 = st.tabs(["Users", "Telegram links", "Procedures"])
with t1:
    users = api.get("/admin/users")["users"]
    st.dataframe(pd.DataFrame(users), hide_index=True, use_container_width=True)
    with st.form("newuser"):
        st.markdown("**Create user**")
        c = st.columns(2)
        un = c[0].text_input("Username (lower-case)")
        fn = c[1].text_input("Full name")
        em = c[0].text_input("Work e-mail")
        role = c[1].selectbox("Role", ["operations", "supervisor", "admin"])
        pw = st.text_input("Initial password (min 12, letters+digits)", type="password")
        if st.form_submit_button("Create"):
            try:
                api.post("/admin/users", json={"username": un, "full_name": fn, "email": em, "role": role, "password": pw})
                st.success("User created")
            except api.ApiError as e:
                st.error(e.detail)
    with st.form("edituser"):
        st.markdown("**Change role / deactivate**")
        sel = st.selectbox("User", [f"{u['username']} (id {u['id']})" for u in users])
        new_role = st.selectbox("New role", ["(keep)", "operations", "supervisor", "admin"])
        active = st.selectbox("Active", ["(keep)", "yes", "no"])
        if st.form_submit_button("Apply"):
            uid = int(sel.split("id ")[1].rstrip(")"))
            body = {}
            if new_role != "(keep)":
                body["role"] = new_role
            if active != "(keep)":
                body["is_active"] = active == "yes"
            try:
                api.patch(f"/admin/users/{uid}", json=body)
                st.success("Updated (the user's sessions were revoked)")
            except api.ApiError as e:
                st.error(e.detail)
with t2:
    st.markdown("Link a Telegram chat to a customer **after verifying it** (e.g. call back the number in the party "
                "master). Unlinked chats receive no shipment details.")
    st.dataframe(pd.DataFrame(api.get("/admin/telegram-links")["links"]), hide_index=True, use_container_width=True)
    with st.form("link"):
        chat = st.text_input("Telegram chat id")
        party = st.text_input("Customer party id (e.g. P1002)")
        contact = st.text_input("Contact name (stored in the vault)")
        note = st.text_input("How was it verified?")
        if st.form_submit_button("Link chat"):
            try:
                r = api.post("/admin/telegram-links", json={"chat_id": chat, "party_id": party,
                                                            "contact_name": contact or None, "verification_note": note})
                st.success(f"Linked as {r['chat_token']}")
            except api.ApiError as e:
                st.error(e.detail)
with t3:
    st.dataframe(pd.DataFrame(api.get("/admin/procedures")["procedures"]), hide_index=True, use_container_width=True)
    with st.form("proc"):
        st.markdown("**Register a new procedure version** (the previous version becomes Superseded and the index is rebuilt)")
        c = st.columns(4)
        code = c[0].text_input("Doc code", placeholder="SOP-IMP-04")
        ver = c[1].text_input("Version", placeholder="4")
        title = c[2].text_input("Title")
        eff = c[3].text_input("Effective (dd/mm/yyyy)")
        f = st.file_uploader("PDF", type=["pdf"])
        if st.form_submit_button("Upload and re-index") and f:
            try:
                r = api.call("POST", "/admin/procedures", data={"doc_code": code, "version": ver, "title": title,
                                                                "effective_date": eff},
                             files={"file": (f.name, f.getvalue(), "application/pdf")})
                st.success(f"Indexed: {r['stats']}")
            except api.ApiError as e:
                st.error(e.detail)
