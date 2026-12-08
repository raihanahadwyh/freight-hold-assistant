import pandas as pd
import streamlit as st

import api_client as api

st.title("Tickets")
status = st.selectbox("Status", ["(all)", "PENDING_REVIEW", "MANUAL_REPLY_NEEDED", "APPROVED", "SENT", "REJECTED",
                                 "CLOSED", "NEW"])
try:
    data = api.get("/tickets", params={} if status == "(all)" else {"status": status})
except api.ApiError as e:
    st.error(e.detail)
    st.stop()
rows = data["tickets"]
if not rows:
    st.info("No tickets you can see.")
    st.stop()
st.dataframe(pd.DataFrame(rows)[["ref", "status", "intent", "job_no", "linked_sender", "assigned_to", "manual_reason",
                                 "created_at"]], hide_index=True, use_container_width=True)
labels = [f"{r['ref']} (id {r['id']})" for r in rows]
want = st.query_params.get("ticket")        # deep link from the reminder e-mail
idx = next((i for i, r in enumerate(rows) if str(r["id"]) == str(want)), 0)
sel = st.selectbox("Open ticket", labels, index=idx)
tid = int(sel.split("id ")[1].rstrip(")"))
t = api.get(f"/tickets/{tid}")
st.subheader(f"{t['ref']} - {t['status']}")
st.markdown(f"**Intent:** {t['intent']} | **Job:** {t['job_no']} | **Assigned:** {t['assigned_to']} | "
            f"**Linked chat:** {t['linked_sender']}")
if t["manual_reason"]:
    st.error(f"Manual reply needed: {t['manual_reason']}")
st.markdown("**Messages (masked)**")
for m in t["messages"]:
    st.chat_message("user" if m["direction"] == "in" else "assistant").write(m["text"])
if t["drafts"]:
    st.markdown(f"**Latest draft** (v{t['drafts'][-1]['version']}, prompt {t['drafts'][-1]['prompt_version']})")
    st.code(t["drafts"][-1]["text"], language=None)
if t["status"] in ("PENDING_REVIEW", "MANUAL_REPLY_NEEDED", "REJECTED") and st.button("Go to approval", type="primary"):
    st.session_state["approval_ticket"] = tid
    st.switch_page("views/approval.py")
st.markdown("**Processing / approval history**")
st.dataframe(pd.DataFrame(t["approvals"]), hide_index=True, use_container_width=True)
if t["deliveries"]:
    st.dataframe(pd.DataFrame(t["deliveries"]), hide_index=True)
if "tickets.reassign" in st.session_state["user"]["permissions"]:
    staff = api.get("/staff")["users"]
    who = st.selectbox("Reassign to", [f"{u['username']} ({u['role']})" for u in staff])
    if st.button("Reassign"):
        uid = next(u["id"] for u in staff if who.startswith(u["username"] + " "))
        api.post(f"/tickets/{tid}/reassign", json={"user_id": uid})
        st.success("Reassigned")
if t["status"] == "SENT" and st.button("Close ticket"):
    api.post(f"/tickets/{tid}/close")
    st.rerun()
