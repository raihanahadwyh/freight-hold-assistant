import pandas as pd
import streamlit as st

import api_client as api

st.title("Dashboard")
try:
    d = api.get("/dashboard/summary")
except api.ApiError as e:
    st.error(e.detail)
    st.stop()

if d["role"] == "admin":
    st.info("Administrators see counts only; ticket contents are restricted to operations and supervisors.")
    st.json(d["ticket_counts"])
    st.metric("Users", d["users"])
    st.stop()

c = st.columns(5)
c[0].metric("Open tickets", d["open_tickets"])
c[1].metric("Pending your review", d["pending_review"])
c[2].metric("Overdue reviews", d["overdue_reviews"])
c[3].metric("Manual hand-overs", d["manual_handovers"])
c[4].metric("Deliveries to check", d["unknown_deliveries"])

if d["pending_list"]:
    st.subheader("Drafts waiting for approval")
    for t in d["pending_list"]:
        col1, col2 = st.columns([4, 1])
        col1.markdown(f"**{t['ref']}** - waiting since {t['pending_since'][:16].replace('T', ' ')} UTC"
                      + (" :red[OVERDUE]" if t["overdue"] else ""))
        if col2.button("Open", key=f"open{t['id']}"):
            st.session_state["approval_ticket"] = t["id"]
            st.switch_page("views/approval.py")

if "supervisor" in d:
    st.subheader("Supervisor view: response times and common causes")
    s = d["supervisor"]
    c = st.columns(3)
    c[0].metric("Approved replies", s["approved_count"])
    c[1].metric("Median minutes to approval", round(s["median_minutes_to_approval"], 1) if s["median_minutes_to_approval"] else "-")
    c[2].metric("90th percentile minutes", round(s["p90_minutes_to_approval"], 1) if s["p90_minutes_to_approval"] else "-")
    if s["common_causes"]:
        st.bar_chart(pd.DataFrame(s["common_causes"], columns=["cause", "drafts"]).set_index("cause"))
    st.caption(f"Decisions: {s['decisions']}")

st.subheader("Your recent activity")
st.dataframe(pd.DataFrame(d["recent_audit"]), hide_index=True, use_container_width=True)
