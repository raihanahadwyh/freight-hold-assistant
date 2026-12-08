import pandas as pd
import streamlit as st

import api_client as api
from components.widgets import evidence_table, similar_cases, strength_badge

st.title("Shipment Investigation")
st.caption("Search by job number, container number or B/L. Causes come from linked evidence; D&D is computed in code.")

q = st.text_input("Job / container / B/L number", value=st.session_state.get("inv_q", ""), max_chars=64)
if st.button("Investigate", type="primary") and q:
    st.session_state["inv_q"] = q
    try:
        st.session_state["inv"] = api.post("/shipments/investigate", json={"identifier": q})
    except api.ApiError as e:
        st.session_state.pop("inv", None)
        st.error(e.detail)

r = st.session_state.get("inv")
if not r:
    st.stop()
if r.get("status") == "ambiguous":
    st.warning("Several shipments match; be more specific:")
    st.table(pd.DataFrame(r["candidates"]))
    st.stop()

st.header(f"{r['shipment_reference']} ({r['shipment_type']}) - legacy status {r['current_status']}")
st.caption(f"B/L {r['bl_no']} | carrier {r['carrier']} | {r.get('vessel') or ''} | ETA/ETD {r.get('eta_etd')} | "
           f"terminal {r.get('terminal') or '-'}")
c1, c2 = st.columns([3, 2])
with c1:
    st.subheader(r["likely_cause_label"])
    strength_badge(r["evidence_strength"])
    st.write(r["summary"])
    st.markdown(f"**Current state:** {r['current_state']['text']}")
    st.markdown(f"**Responsible party:** {r['responsible_party_label']}" +
                (f" - _{r['payer_note']}_" if r.get("payer_note") else ""))
    st.markdown(f"**Recommended next action:** {r['recommended_next_action']}")
with c2:
    if r["conflicts"]:
        st.error("Conflicting evidence:\n" + "\n".join(f"- {c['issue']}" for c in r["conflicts"]))
    if r["missing_information"]:
        st.warning("Missing information:\n" + "\n".join(f"- {m}" for m in r["missing_information"]))
    if r["link_warnings"]:
        with st.expander(f"Record-linking warnings ({len(r['link_warnings'])})"):
            for w in r["link_warnings"]:
                st.write("-", w)
    if r["secondary_causes"]:
        st.markdown("**Other causes seen:** " + ", ".join(f"{s['label']} ({s['score']})" for s in r["secondary_causes"]))

tab1, tab2, tab3, tab4, tab5 = st.tabs(["Timeline", "D&D", "Evidence", "Documents & mismatches", "Procedure"])
with tab1:
    st.dataframe(pd.DataFrame(r["timeline"])[["date", "event", "source", "source_id", "verification"]]
                 if r["timeline"] else pd.DataFrame(), hide_index=True, use_container_width=True)
with tab2:
    dd = r["dd"]
    st.metric("Total D&D / storage (MYR)", dd["total_amount"], help="Calculated in code from the tariff file")
    if dd.get("has_estimate"):
        st.info("At least one container has no end date yet: amounts are an estimate to the scenario date.")
    st.dataframe(pd.DataFrame([{k: c[k] for k in ("container_no", "size", "charge_type", "start", "end", "elapsed_days",
                                                 "free_days", "free_time_ends", "chargeable_days", "amount", "status")}
                               for c in dd["containers"]]), hide_index=True, use_container_width=True)
    att = (dd.get("attribution") or {})
    if att.get("by_cause"):
        st.markdown("**Split by cause and party** (POL-01 v2 s.2.2-2.3)")
        st.dataframe(pd.DataFrame(att["by_cause"]), hide_index=True, use_container_width=True)
        with st.expander("Day-by-day view"):
            for pc in att["per_container"]:
                st.markdown(f"**{pc['container_no']}** ({pc['charge_type']})")
                st.dataframe(pd.DataFrame(pc["days"]), hide_index=True)
    if dd.get("invoice_checks"):
        st.markdown("**Cross-checks against billed charges / carrier invoices**")
        st.dataframe(pd.DataFrame(dd["invoice_checks"]), hide_index=True, use_container_width=True)
with tab3:
    evidence_table(r["evidence"])
with tab4:
    if r["mismatches"]:
        st.dataframe(pd.DataFrame(r["mismatches"]), hide_index=True, use_container_width=True)
    else:
        st.success("No document mismatches detected (within SOP-IMP-07 v3 tolerances).")
    for d in r.get("documents", []):
        with st.expander(f"{d['doc_type']} - {d['source_file']} p.{d['pages'][0]} ({d['privacy_status']}, linked by "
                         f"{d['link_method']})"):
            st.json(d["fields"])
            for w in d["warnings"]:
                st.warning(w)
            if st.button("Open page", key=f"doc{d['doc_id']}"):
                st.session_state["viewer_doc"], st.session_state["viewer_page"] = d["doc_id"], d["pages"][0]
                st.switch_page("views/document_viewer.py")
with tab5:
    if r.get("procedure"):
        try:
            res = api.post("/rag/query", json={"question": f"{r['likely_cause_label']} actions documents required",
                                               "include_cases": True})
            st.markdown(res["answer"])
            similar_cases(res.get("similar_cases"))
        except api.ApiError as e:
            st.error(e.detail)
