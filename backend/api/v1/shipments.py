from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.dependencies import audit, require
from backend.models import Container, Shipment, User
from backend.schemas.api import DDIn, InvestigateIn
from backend.services import shipment_service as ss

router = APIRouter(prefix="/shipments", tags=["shipments"])


def _brief(s: Shipment) -> dict:
    return {"shipment_id": s.id, "job_no": s.job_no, "direction": s.direction, "bl_no": s.bl_no,
            "vessel": s.vessel, "eta_etd": s.eta_etd.isoformat() if s.eta_etd else None, "status": s.legacy_status}


@router.get("/search")
def search(q: str = Query(min_length=3, max_length=64), user: User = Depends(require("shipments.view")),
           db: Session = Depends(get_db)):
    res = ss.search(db, q)
    audit(db, user, "shipment_search", "shipment", None, "success", {"type": ss.identifier_type(q), "hits": len(res)})
    return {"identifier_type": ss.identifier_type(q), "results": [_brief(s) for s in res]}


@router.get("/{shipment_id}")
def detail(shipment_id: int, user: User = Depends(require("shipments.view")), db: Session = Depends(get_db)):
    s = db.get(Shipment, shipment_id)
    if not s:
        raise HTTPException(404, "not found")
    conts = db.execute(select(Container).where(Container.shipment_id == s.id)).scalars().all()
    audit(db, user, "shipment_view", "shipment", s.job_no)
    return {**_brief(s), "carrier": s.carrier_code, "terminal": s.terminal, "hs_code": s.hs_code,
            "customer_token": None, "link_warnings": s.link_warnings,
            "containers": [{"container_no": c.container_no, "raw": c.raw_container_no, "size": c.size,
                            "discharge": c.discharge_date, "gate_out": c.gate_out, "gate_in": c.gate_in,
                            "empty_return": c.empty_return, "check_digit_valid": c.check_digit_valid} for c in conts]}


@router.post("/investigate")
def investigate(body: InvestigateIn, user: User = Depends(require("shipments.investigate")),
                db: Session = Depends(get_db)):
    res = ss.search(db, body.identifier)
    if not res:
        raise HTTPException(404, "no shipment found for that identifier")
    if len(res) > 1:
        return {"status": "ambiguous", "candidates": [_brief(s) for s in res]}
    s = res[0]
    inv = ss.investigate(db, s)
    dd = ss.dd_for_shipment(db, s, inv)
    docs = ss.documents_for(db, s.id) if body.include_documents else []
    audit(db, user, "shipment_investigate", "shipment", s.job_no, "success",
          {"cause": inv["likely_cause"], "strength": inv["evidence_strength"]})
    if not body.include_timeline:
        inv["timeline"] = []
    return {"status": "completed", "shipment_id": s.id, **inv, "dd": dd,
            "documents": [{"doc_id": d.doc_id, "doc_type": d.doc_type, "source_file": d.source_file,
                           "pages": [d.page_start, d.page_end], "scanned": d.is_scanned,
                           "privacy_status": d.privacy_status, "link_method": d.link_method,
                           "warnings": d.warnings, "fields": d.extracted} for d in docs]}


@router.get("/{shipment_id}/evidence")
def evidence(shipment_id: int, user: User = Depends(require("shipments.view")), db: Session = Depends(get_db)):
    s = db.get(Shipment, shipment_id)
    if not s:
        raise HTTPException(404, "not found")
    audit(db, user, "evidence_view", "shipment", s.job_no)
    return {"shipment_id": s.id, "evidence": [ss.ev_dict(e) for e in ss.evidence_for(db, s.id)]}


@router.post("/dd-calculate")
def dd(body: DDIn, user: User = Depends(require("shipments.investigate")), db: Session = Depends(get_db)):
    s = db.get(Shipment, body.shipment_id)
    if not s:
        raise HTTPException(404, "not found")
    res = ss.dd_for_shipment(db, s)
    from backend.models import DDCalculation

    db.add(DDCalculation(shipment_id=s.id, calculation_inputs={"direction": s.direction, "carrier": s.carrier_code,
                                                               "as_of": res["as_of"]},
                         calculation_result=res, tariff_reference=res.get("tariff_reference") or "", calculated_by=user.id))
    db.commit()
    audit(db, user, "dd_calculate", "shipment", s.job_no, "success", {"total": res["total_amount"]})
    return res


@router.get("/{shipment_id}/mismatches")
def mismatches(shipment_id: int, user: User = Depends(require("shipments.view")), db: Session = Depends(get_db)):
    from backend.models import DocumentMismatch

    rows = db.execute(select(DocumentMismatch).where(DocumentMismatch.shipment_id == shipment_id)).scalars().all()
    return {"shipment_id": shipment_id, "mismatches": [
        {"field": m.field, "status": m.status, "severity": m.severity, "doc_a": m.doc_a, "page_a": m.page_a,
         "value_a": m.value_a, "doc_b": m.doc_b, "page_b": m.page_b, "value_b": m.value_b, "note": m.note}
        for m in rows if m.status != "match"]}
