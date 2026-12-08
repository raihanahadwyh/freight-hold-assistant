from backend.rag import retriever
from backend.rag.answer import NO_MATCH_TEXT, answer
from backend.rag.citations import validate_citations


QUESTIONS = ["What do we do when an import permit is pending?", "document mismatch amendment fees",
             "D&D tariff free time 2025", "permit approval checklist", "weight difference tolerance"]


def test_superseded_versions_never_returned(loaded_db):
    for q in QUESTIONS:
        for mode in ("keyword", "vector", "hybrid", "hybrid_rerank"):
            for h in retriever.search(q, "current_procedures", 10, mode):
                assert h.collection == "current_procedures"
                assert (h.document_id, h.version) not in {("SOP-IMP-04", "2"), ("SOP-IMP-07", "2"), ("TAR-01", "2")}


def test_mismatch_rule_from_current_version(loaded_db):
    r = answer("Is a 0.5 percent weight difference a document mismatch?")
    assert any(c["document_id"] == "SOP-IMP-07" and c["version"] == "3" for c in r["citations"])
    assert "1 percent" in r["answer"]


def test_citations_validate_against_retrieved_chunks(loaded_db):
    hits = retriever.search("permit pending", "current_procedures", 3)
    ok, err = validate_citations([{"chunk_id": hits[0].chunk_id, "page_number": hits[0].page_number}], hits)
    assert ok and not err
    ok, err = validate_citations([{"chunk_id": "SOP-FAKE-v9-p1-s1", "page_number": 1}], hits)
    assert not ok and err
    ok, err = validate_citations([{"chunk_id": hits[0].chunk_id, "page_number": 99}], hits)
    assert not ok


def test_no_match(loaded_db):
    r = answer("How do I bake a chocolate cake?")
    assert r["no_match"] and r["answer"] == NO_MATCH_TEXT


def test_closed_cases_are_history_with_warnings(loaded_db):
    r = answer("Can staff promise a waiver to a customer?")
    assert all("not a rule" in c["label"] for c in r["similar_cases"])
    assert r["citations"][0]["collection"] == "current_procedures"


def test_index_is_masked(db):
    from backend.models import RagChunk
    from backend.privacy.gateway import get_gateway
    leaks = [c.chunk_id for c in db.query(RagChunk).all() if get_gateway().residual(c.masked_text)]
    assert leaks == []
