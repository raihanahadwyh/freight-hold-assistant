"""Shared UI pieces: status badges, evidence cards, citations."""
from __future__ import annotations

import streamlit as st

STRENGTH_COLOURS = {"confirmed": "green", "strongly_supported": "blue", "possible": "orange",
                    "conflicting": "red", "unknown": "gray"}
STATUS_COLOURS = {"NEW": "gray", "PENDING_REVIEW": "orange", "MANUAL_REPLY_NEEDED": "red", "APPROVED": "blue",
                  "SENT": "green", "REJECTED": "violet", "CLOSED": "gray"}


def badge(text: str, colour: str = "gray"):
    st.markdown(f":{colour}-background[{text}]")


def strength_badge(s: str):
    badge(f"Evidence: {s.replace('_', ' ')}", STRENGTH_COLOURS.get(s, "gray"))


def status_badge(s: str):
    badge(s.replace("_", " "), STATUS_COLOURS.get(s, "gray"))


def citations(cites: list[dict]):
    for c in cites or []:
        label = f"{c['document_id']}" + (f" v{c['version']}" if c.get("version") else "") + \
                f" - section {c.get('section') or '-'}, page {c['page_number']}"
        st.markdown(f"- [{label}]({c['link']})" + ("  _(historical case - not a rule)_"
                                                    if c.get("source_type") == "closed_case" else ""))


def similar_cases(cases: list[dict]):
    if not cases:
        return
    st.markdown("**Similar closed cases** - _history only, not rules, not evidence about this shipment_")
    for c in cases:
        with st.container(border=True):
            st.markdown(f"**{c['case_id']}** ({c.get('direction') or ''}, closed {c.get('closed') or '?'}) - "
                        f"{c['summary']}")
            if c.get("action"):
                st.caption(f"Action then: {c['action']}")
            for w in c.get("quality_warnings", []):
                st.warning(w)
            st.markdown(f"[open case page {c['citation']['page_number']}]({c['citation']['link']})")


def evidence_table(evs: list[dict]):
    import pandas as pd

    if not evs:
        st.info("No evidence records.")
        return
    df = pd.DataFrame([{"id": e["evidence_id"], "date": e["event_date"], "source": e["source_type"],
                        "ref": e["source_ref"], "event": e["event_type"], "cause": e["cause_code"],
                        "signal": e["signal"], "verification": e["verification_status"], "link": e["link_method"],
                        "excerpt (masked)": e["excerpt"][:160]} for e in evs])
    st.dataframe(df, use_container_width=True, hide_index=True)
