import streamlit as st

import api_client as api

st.title("Document Viewer")
doc = st.text_input("Document id", value=st.session_state.get("viewer_doc", ""))
page = st.number_input("Page", min_value=1, value=int(st.session_state.get("viewer_page", 1)))
if not doc:
    st.info("Open a document from an investigation or a citation.")
    st.stop()
try:
    meta = api.get(f"/documents/{doc}")
    st.caption(f"{meta['doc_type']} - {meta['file']} - privacy: {meta['privacy_status']}")
    for w in meta.get("warnings", []):
        st.warning(w)
    if meta["source_kind"] == "shipment_doc":
        t = api.get(f"/documents/{doc}/pages/{page}/text")
        with st.expander("Masked text", expanded=True):
            st.text(t["masked_text"] or "")
    try:
        img = api.get(f"/documents/{doc}/pages/{page}")
        if isinstance(img, bytes):
            st.image(img, caption=f"{doc} page {page} (access is audited)")
    except api.ApiError as e:
        st.info(f"Original page image not shown: {e.detail}")
except api.ApiError as e:
    st.error(e.detail)
