"""Build the RAG index: register procedure versions, chunk, MASK, embed, store.

Personal data is masked before a chunk is embedded or written to the index; a residual
check runs on every chunk and any chunk that still contains personal data is not indexed.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from sqlalchemy import delete

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.core.logging import get_logger
from backend.integrations.embedding_client import get_embedder
from backend.ingestion.clean_exports import parse_simple_csv
from backend.models import Document, ProcedureVersion, RagChunk
from backend.privacy.detector import KNOWN
from backend.privacy.gateway import get_gateway
from backend.privacy.masker import mask_text
from backend.privacy.vault import get_vault
from backend.rag.chunking import Chunk, chunk_case, chunk_procedure
from backend.rag.version_filter import read_register

log = get_logger("rag.index")


def build_index(company_dir: Path | None = None) -> dict:
    company = Path(company_dir or get_settings().company_dir)
    proc_dir, case_dir = company / "procedures", company / "closed_cases"
    vault, gw = get_vault(), get_gateway()
    stats = Counter()
    db = SessionLocal()
    try:
        db.execute(delete(RagChunk))
        db.execute(delete(ProcedureVersion))
        db.execute(delete(Document).where(Document.source_kind.in_(["procedure", "closed_case"])))
        db.commit()
        all_chunks: list[tuple[str, Chunk, bool]] = []
        for r in read_register(proc_dir):
            db.add(ProcedureVersion(doc_code=r.doc_code, version=r.version, title=r.title,
                                    effective_date=r.effective, superseded_date=r.superseded_date, status=r.status,
                                    is_current=r.is_current, file_name=r.file, sha256=r.sha256,
                                    needs_review=r.needs_review, review_note=r.review_note))
            if r.sha256 is None:
                continue
            db.add(Document(doc_id=f"{r.doc_code}-v{r.version}", source_kind="procedure", source_file=r.file,
                            doc_type="PROCEDURE", page_start=1, page_end=1, sha256=r.sha256,
                            privacy_status="masked", extracted={"title": r.title, "current": r.is_current}))
            coll = "current_procedures" if r.is_current else "superseded_procedures"
            for c in chunk_procedure(proc_dir / r.file, r.doc_code, r.version, r.title):
                all_chunks.append((coll, c, r.is_current))
            stats[coll + "_docs"] += 1
        # closed cases: harvest names from the case index/header before masking
        index_rows = {row["case_id"]: row for row in parse_simple_csv(case_dir / "CASE_INDEX.csv")}
        for p in sorted(case_dir.glob("CC-*.pdf")):
            chunks, hdr = chunk_case(p)
            for k, kind in (("customer", "ORG"), ("handler", "PERSON")):
                if hdr.get(k):
                    KNOWN.add(hdr[k], kind)
            import hashlib
            db.add(Document(doc_id=p.stem, source_kind="closed_case", source_file=p.name, doc_type="CLOSED_CASE",
                            page_start=1, page_end=len(chunks), sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                            privacy_status="masked",
                            extracted={"job": hdr.get("job"), "direction": hdr.get("direction"),
                                       "closed": index_rows.get(p.stem, {}).get("closed_date"),
                                       "quality": chunks[0].meta.get("quality") if chunks else []}))
            for c in chunks:
                all_chunks.append(("historical_closed_cases", c, False))
            stats["closed_cases"] += 1
        # mask + residual check
        texts, keep = [], []
        for coll, c, cur in all_chunks:
            m = mask_text(c.text, vault=vault)
            stats.update({f"masked_{k}": v for k, v in m.counts.items()})
            if gw.residual(m.text):
                stats["chunks_blocked_residual_pii"] += 1
                continue
            texts.append(m.text)
            keep.append((coll, c, cur, m.text))
        emb = get_embedder()
        emb.fit(texts)
        vecs = emb.embed(texts)
        for (coll, c, cur, mt), v in zip(keep, vecs):
            db.add(RagChunk(chunk_id=c.chunk_id, collection=coll, document_id=c.document_id,
                            document_name=c.document_name, file_name=c.file_name, version=c.version,
                            section=c.section, section_title=c.section_title, page_number=c.page_number,
                            is_current=cur, masked_text=mt, embedding=v,
                            meta={**c.meta, "clauses": c.clauses}))
            stats[f"chunks_{coll}"] += 1
        db.commit()
        vault.flush()
    finally:
        db.close()
    log.info(f"index built: {dict(stats)}")
    return dict(stats)
