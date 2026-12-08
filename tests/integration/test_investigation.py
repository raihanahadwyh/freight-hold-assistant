"""Shipment investigation on the real data (regression checks on known cases)."""
from backend.models import Shipment
from backend.services.shipment_service import dd_for_shipment, investigate, search


def inv(db, job):
    return investigate(db, db.query(Shipment).filter_by(job_no=job).one())


def test_search_by_job_bl_container(db):
    assert [s.job_no for s in search(db, "im260097")] == ["IM260097"]
    assert [s.job_no for s in search(db, "TJMR26374111")] == ["IM260097"]
    assert [s.job_no for s in search(db, "TZWU 154977 5")] == ["IM260097"]


def test_permit_pending_open_job(db):
    r = inv(db, "IM260096")
    assert r["likely_cause"] == "permit_pending" and r["evidence_strength"] == "confirmed"
    assert r["cause_status"] == "ongoing" and r["responsible_party"] == "consignee"


def test_document_mismatch_open_job(db):
    r = inv(db, "IM260097")
    assert r["likely_cause"] == "document_mismatch"
    assert any(m["field"] == "consignee" and m["status"] == "confirmed" for m in r["mismatches"])


def test_export_underlying_cause_beats_missed_cutoff_notice(db):
    assert inv(db, "EX260043")["likely_cause"] == "export_permit_pending"


def test_contradicted_remark_is_flagged_not_trusted(db):
    r = inv(db, "IM260032")      # tracker says "waiting permit", but no permit exists for this HS code
    assert r["likely_cause"] != "permit_pending" or r["evidence_strength"] == "conflicting"
    assert any("no permit is on record" in c["issue"] for c in r["conflicts"])


def test_no_invented_cause_when_no_evidence(db):
    r = inv(db, "IM260100")
    assert r["likely_cause"] == "unknown" and r["evidence_strength"] == "unknown"


def test_dd_matches_carrier_invoice(db):
    s = db.query(Shipment).filter_by(job_no="IM260081").one()
    d = dd_for_shipment(db, s)
    assert d["total_amount"] == "1475.00"
    assert all(c["agrees"] for c in d["invoice_checks"] if "agrees" in c)


def test_timeline_in_order(db):
    tl = inv(db, "IM260001")["timeline"]
    assert [t["date"] for t in tl] == sorted(t["date"] for t in tl)
