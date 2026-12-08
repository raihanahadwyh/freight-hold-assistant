"""Hybrid retrieval: PostgreSQL full-text (keyword) + pgvector (semantic), fused with
reciprocal-rank fusion, re-ranked, and filtered by collection/version metadata.

Collections are queried separately so their authority never mixes:
  current_procedures      -> may support guidance (only is_current = true)
  historical_closed_cases -> history only, never rules or evidence
  superseded_procedures   -> never returned by search(); kept only for evaluation
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import text

from backend.core.database import SessionLocal
from backend.integrations.embedding_client import get_embedder, normalize_query

ALLOWED = {"current_procedures", "historical_closed_cases"}
STOP = set("the a an of to and or for in on is are was be what why how do does with my our we i it this that "
           "when who which by at from as can should need".split())


@dataclass
class Hit:
    chunk_id: str
    collection: str
    document_id: str
    document_name: str
    file_name: str
    version: str | None
    section: str | None
    section_title: str | None
    page_number: int
    text: str
    meta: dict
    score: float = 0.0
    ranks: dict = field(default_factory=dict)


def _rows_to_hits(rows) -> list[Hit]:
    return [Hit(r.chunk_id, r.collection, r.document_id, r.document_name, r.file_name, r.version, r.section,
                r.section_title, r.page_number, r.masked_text, r.meta or {}) for r in rows]


COLS = ("chunk_id, collection, document_id, document_name, file_name, version, section, section_title, "
        "page_number, masked_text, meta")


def _tsquery(q: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", normalize_query(q).lower()) if w not in STOP and len(w) > 1]
    return " | ".join(dict.fromkeys(words)) or "zzzz"


def keyword_search(q: str, collection: str, k: int = 10) -> list[Hit]:
    assert collection in ALLOWED | {"superseded_procedures"}
    db = SessionLocal()
    try:
        rows = db.execute(text(
            f"SELECT {COLS}, ts_rank_cd(to_tsvector('simple', masked_text), to_tsquery('simple', :q)) AS s "
            "FROM rag_chunks WHERE collection = :c AND (collection <> 'current_procedures' OR is_current) "
            "AND to_tsvector('simple', masked_text) @@ to_tsquery('simple', :q) ORDER BY s DESC LIMIT :k"),
            {"q": _tsquery(q), "c": collection, "k": k}).all()
        hits = _rows_to_hits(rows)
        for i, (h, r) in enumerate(zip(hits, rows)):
            h.score, h.ranks["keyword"] = float(r.s), i + 1
        return hits
    finally:
        db.close()


def vector_search(q: str, collection: str, k: int = 10) -> list[Hit]:
    vec = get_embedder().embed([q])[0]
    db = SessionLocal()
    try:
        rows = db.execute(text(
            f"SELECT {COLS}, 1 - (embedding <=> CAST(:v AS vector)) AS s FROM rag_chunks "
            "WHERE collection = :c AND (collection <> 'current_procedures' OR is_current) "
            "ORDER BY embedding <=> CAST(:v AS vector) LIMIT :k"),
            {"v": str(vec), "c": collection, "k": k}).all()
        hits = _rows_to_hits(rows)
        for i, (h, r) in enumerate(zip(hits, rows)):
            h.score, h.ranks["vector"] = float(r.s), i + 1
        return hits
    finally:
        db.close()


def rrf(lists: list[list[Hit]], k: int = 60) -> list[Hit]:
    merged: dict[str, Hit] = {}
    for lst in lists:
        for rank, h in enumerate(lst, 1):
            m = merged.setdefault(h.chunk_id, h)
            m.ranks.update(h.ranks)
            m.score = getattr(m, "_rrf", 0.0) + 1.0 / (k + rank)
            m._rrf = m.score
    return sorted(merged.values(), key=lambda h: -h.score)


def rerank(q: str, hits: list[Hit]) -> list[Hit]:
    """Light-weight re-ranker: query-term coverage of the chunk + section-type priors.
    Action/what-to-tell sections are preferred for 'what do we do' questions; the
    document-control chunk is demoted unless the question is about versions/dates."""
    qn = normalize_query(q).lower()
    terms = [w for w in re.findall(r"[a-z0-9]+", qn) if w not in STOP and len(w) > 2]
    for h in hits:
        t = h.text.lower()
        cov = sum(1 for w in set(terms) if w in t) / max(1, len(set(terms)))
        prior = 0.0
        title = (h.section_title or "").lower()
        if re.search(r"\b(what|do|action|steps?|handle|need|documents?)\b", qn) and re.search(r"action|documents required", title):
            prior += 0.15
        if re.search(r"\b(tell|say|inform|reply|customer)\b", qn) and "tell the customer" in title:
            prior += 0.15
        if re.search(r"\b(pay|pays|charge|charges|fault|responsib|who)\b", qn) and re.search(r"charges|who pays|responsib", title):
            prior += 0.15
        if re.search(r"\b(escalat|supervisor)\b", qn) and "escalation" in title:
            prior += 0.15
        if h.section == "0" and not re.search(r"version|effective|owner|current", qn):
            prior -= 0.2
        h.score = 0.6 * cov + 0.4 * min(1.0, h.score * 30) + prior
    return sorted(hits, key=lambda h: -h.score)


def search(q: str, collection: str, k: int = 5, mode: str = "hybrid_rerank") -> list[Hit]:
    if collection not in ALLOWED:
        raise ValueError("collection not allowed for authoritative search")
    if mode == "keyword":
        return keyword_search(q, collection, k)
    if mode == "vector":
        return vector_search(q, collection, k)
    fused = rrf([keyword_search(q, collection, 20), vector_search(q, collection, 20)])
    if mode == "hybrid":
        return fused[:k]
    return rerank(q, fused[: max(20, k)])[:k]
