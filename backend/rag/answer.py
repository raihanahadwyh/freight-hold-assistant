"""Procedures & closed-case Q&A with validated citations.

Flow: normalise query -> hybrid retrieval per collection -> relevance threshold (explicit
no-match) -> LLM statements with citations (if a model is configured) -> citation
validation -> extractive fallback (clause-level, always grounded) -> closed cases shown
separately as history with quality warnings.
"""
from __future__ import annotations

import re

from backend.core.logging import get_logger
from backend.integrations.embedding_client import normalize_query
from backend.integrations.llm_client import LLMUnavailable, get_llm
from backend.privacy.gateway import PrivacyBlocked
from backend.rag import retriever
from backend.rag.citations import citation_for, validate_citations

log = get_logger("rag.answer")
NO_MATCH_TEXT = "No matching procedure or case was found in the available company documents."
MIN_SCORE = 0.45
CASE_MIN_SCORE = 0.45
STOP = retriever.STOP | {"procedure", "procedures", "company", "please", "tell", "me", "about", "staff", "we", "us",
                         "kalau", "untuk", "ini", "apa", "dari", "yang", "dan", "ada", "tak", "nak", "yet", "not"}


def _terms(q: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", normalize_query(q).lower()) if w not in STOP and len(w) > 2}


def _clauses(h: retriever.Hit) -> list[tuple[str, str]]:
    out = []
    for ln in h.text.splitlines():
        m = re.match(r"^(\d+\.\d+)\s+(.*)$", ln.strip())
        if m:
            out.append((m.group(1), m.group(2)))
    if not out:  # tables: one statement per row
        for ln in h.text.splitlines():
            if ln.startswith("Table row: "):
                out.append((h.section or "", ln[len("Table row: "):]))
    if not out:
        body = " ".join(h.text.splitlines()[2:]).strip()
        if body:
            out.append((h.section or "", body))
    return out


def extractive_answer(q: str, hits: list[retriever.Hit], max_statements: int = 5) -> list[dict]:
    """Grounded fallback: the best-ranked section is quoted clause by clause (in document
    order), then the single most relevant clause of each further section."""
    terms = _terms(q)
    out = []

    def overlap(text):
        return len(terms & set(re.findall(r"[a-z0-9]+", text.lower()))) / max(1, len(terms))

    top = hits[0].score if hits else 0
    for rank, h in enumerate(hits[:3]):
        cl = _clauses(h)
        if not cl:
            continue
        if rank > 0 and h.score < 0.9 * top:
            break   # only add other sections when they are nearly as relevant as the best one
        if rank == 0:
            rows = [c for c in cl if " | " in c[1]]
            chosen = sorted(rows, key=lambda c: -overlap(c[1]))[:2] if rows else cl[:4]
        else:
            best = max(cl, key=lambda c: overlap(c[1]))
            if overlap(best[1]) < 0.2:
                continue
            chosen = [best]
        for clause, text in chosen:
            out.append({"text": f"{h.document_id} v{h.version} s.{clause}: {text}",
                        "citations": [citation_for(h, clause)]})
            if len(out) >= max_statements:
                return out
    return out


def _case_text(case_id: str) -> str:
    from sqlalchemy import select

    from backend.core.database import SessionLocal
    from backend.models import RagChunk

    db = SessionLocal()
    try:
        rows = db.execute(select(RagChunk.masked_text).where(RagChunk.document_id == case_id)
                          .order_by(RagChunk.page_number)).scalars().all()
        return "\n".join(rows)
    finally:
        db.close()


def similar_cases(q: str, k: int = 3) -> list[dict]:
    hits = retriever.search(q, "historical_closed_cases", k=k + 3)
    out, seen = [], set()
    for h in hits:
        if h.score < CASE_MIN_SCORE or h.document_id in seen:
            continue
        seen.add(h.document_id)
        q_flags = h.meta.get("quality") or []
        warn = []
        if "bad_practice" in q_flags:
            warn.append("Records practice a supervisor said must not be repeated - do not copy.")
        if "incomplete" in q_flags:
            warn.append("Incomplete record (outcome/notes missing).")
        full = _case_text(h.document_id)
        cause = re.search(r"3\.\s*Cause found\s*(.+)", full)
        action = re.search(r"4\.\s*Action taken\s*(.+)", full)
        out.append({"case_id": h.document_id, "summary": (cause.group(1) if cause else h.text.splitlines()[1][:200]),
                    "action": action.group(1)[:220] if action else None, "direction": h.meta.get("direction"),
                    "closed": h.meta.get("closed"), "quality_warnings": warn,
                    "citation": citation_for(h), "label": "Historical example - not a rule and not evidence "
                    "about the current shipment"})
        if len(out) >= k:
            break
    return out


def answer(q: str, include_cases: bool = True, k: int = 5, ticket_ref: str | None = None) -> dict:
    q = (q or "").strip()[:500]
    try:
        hits = retriever.search(q, "current_procedures", k=k)
    except Exception as e:  # vector store unavailable -> say so, never invent
        log.info(f"retrieval failed: {type(e).__name__}")
        return {"no_match": True, "rag_available": False, "answer": "Procedure search is unavailable right now; "
                "no procedure answer can be given.", "statements": [], "citations": [], "similar_cases": []}
    terms = _terms(q)
    matched = terms & set(re.findall(r"[a-z0-9]+", hits[0].text.lower())) if hits else set()
    # relevant only if the best section shares >= 2 content words, or at least half of them
    cov_ok = bool(hits) and (len(matched) >= 2 or (terms and len(matched) / len(terms) >= 0.5))
    if not hits or hits[0].score < MIN_SCORE or not cov_ok:
        cases = similar_cases(q) if include_cases else []
        return {"no_match": True, "rag_available": True, "answer": NO_MATCH_TEXT, "statements": [],
                "citations": [], "similar_cases": cases, "mode": "threshold"}
    statements, mode, run_id = [], "extractive", None
    llm = get_llm()
    if llm.enabled:
        try:
            res = llm.complete_json("procedures_qa", "procedures_qa", {
                "question": q,
                "procedures": [{"chunk_id": h.chunk_id, "document": h.document_id, "version": h.version,
                                "section": h.section, "page": h.page_number, "clauses": h.meta.get("clauses"),
                                "text": h.text} for h in hits]}, ticket_ref=ticket_ref)
            run_id = res.run_id
            if res.data and not res.data.get("no_match"):
                for st in res.data.get("statements", [])[:5]:
                    valid, errs = validate_citations(
                        [{"chunk_id": c.get("chunk_id"), "section": c.get("section"),
                          "page_number": next((h.page_number for h in hits if h.chunk_id == c.get("chunk_id")), -1)}
                         for c in st.get("citations", [])], hits)
                    if valid and st.get("text"):
                        statements.append({"text": st["text"], "citations": valid})
                    else:
                        log.info(f"dropped statement with invalid citations: {errs}")
                mode = "llm"
        except (LLMUnavailable, PrivacyBlocked) as e:
            log.info(f"LLM unavailable for QA, using extractive fallback: {type(e).__name__}")
    if not statements:
        statements, mode = extractive_answer(q, hits), (mode + "+extractive_fallback" if mode == "llm" else "extractive")
    cites = []
    for s in statements:
        for c in s["citations"]:
            if c not in cites:
                cites.append(c)
    text = "\n".join(f"- {s['text']} [{s['citations'][0]['document_id']} v{s['citations'][0]['version']} "
                     f"s.{s['citations'][0]['section']}, p.{s['citations'][0]['page_number']}]" for s in statements)
    return {"no_match": False, "rag_available": True, "answer": text, "statements": statements, "citations": cites,
            "similar_cases": similar_cases(q) if include_cases else [], "mode": mode, "model_run_id": run_id}
