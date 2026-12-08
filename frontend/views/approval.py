import streamlit as st

import api_client as api
from components.widgets import citations, similar_cases, strength_badge

st.title("Reply Approval")
st.caption("Nothing is sent to a customer until you approve it here. Your name, the time and any edits are recorded.")

pend = api.get("/tickets", params={"status": "PENDING_REVIEW"})["tickets"]
manual = api.get("/tickets", params={"status": "MANUAL_REPLY_NEEDED"})["tickets"]
opts = {f"{t['ref']} - pending review": t["id"] for t in pend} | {f"{t['ref']} - manual reply needed": t["id"] for t in manual}
if not opts:
    st.success("Nothing waiting for review.")
    st.stop()
default = next((i for i, v in enumerate(opts.values()) if v == st.session_state.get("approval_ticket")), 0)
key = st.selectbox("Ticket", list(opts), index=default)
tid = opts[key]
t = api.get(f"/tickets/{tid}")

left, right = st.columns([3, 2])
with left:
    st.markdown("**Customer message (masked)**")
    st.info(t["messages"][0]["text"] if t["messages"] else "")
    if t["status"] == "PENDING_REVIEW":
        d = t["drafts"][-1]
        inv = d.get("investigation") or {}
        txt = st.text_area("Proposed reply (edit if needed)", value=d["text"], height=260)
        note = st.text_input("Internal review note (optional)")
        confirm = st.checkbox("I have checked the facts against the cited sources and confirm this reply may be sent")
        c1, c2 = st.columns(2)
        if c1.button("Approve and send", type="primary", disabled=not confirm):
            try:
                r = api.post(f"/tickets/{tid}/approve", json={"draft_id": d["id"], "final_text": txt, "note": note,
                                                              "confirm_send": True})
                st.success(f"Approved ({r['decision']}; {r['edit_summary']}). It will be sent by the outbox worker.")
            except api.ApiError as e:
                st.error(e.detail)
        reason = c2.text_input("Reason for rejection")
        if c2.button("Reject"):
            try:
                api.post(f"/tickets/{tid}/reject", json={"draft_id": d["id"], "reason": reason or "rejected"})
                st.warning("Rejected. You can regenerate a draft or write a manual reply.")
            except api.ApiError as e:
                st.error(e.detail)
    else:
        st.error(f"Manual reply needed: {t['manual_reason']}")
        txt = st.text_area("Write the reply", height=200)
        confirm = st.checkbox("I confirm this reply may be sent")
        if st.button("Send manual reply", type="primary", disabled=not (confirm and txt)):
            try:
                api.post(f"/tickets/{tid}/manual-reply", json={"text": txt, "confirm_send": True})
                st.success("Approved for sending.")
            except api.ApiError as e:
                st.error(e.detail)
        if st.button("Regenerate draft"):
            api.post(f"/tickets/{tid}/draft")
            st.info("Queued for the agent.")
with right:
    if t["status"] == "PENDING_REVIEW":
        d = t["drafts"][-1]
        inv = d.get("investigation") or {}
        st.markdown(f"**Job {t['job_no'] or '-'}** - cause: `{inv.get('likely_cause')}`")
        if inv.get("evidence_strength"):
            strength_badge(inv["evidence_strength"])
        if inv.get("dd_total"):
            st.markdown(f"D&D total (system-calculated): **RM {inv['dd_total']}**")
        st.markdown("**Procedure citations**")
        citations(d["citations"])
        st.markdown(f"**Evidence used:** {', '.join(d['evidence_ids'][:12]) or '-'}")
        if t["job_no"] and st.button("Open full investigation"):
            st.session_state["inv_q"] = t["job_no"]
            st.session_state["inv"] = api.post("/shipments/investigate", json={"identifier": t["job_no"]})
            st.switch_page("views/investigation.py")
        similar_cases(inv.get("similar_cases"))
        with st.expander("Agent trace"):
            st.json(inv.get("trace"))
