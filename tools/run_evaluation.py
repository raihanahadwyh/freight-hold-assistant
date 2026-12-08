"""Evaluation harness (masked output only).

Measures, on test sets kept apart from the jobs/messages used while building:
  * shipment cause accuracy, macro-F1, party accuracy, evidence hit-rate, "invented cause" count,
  * D&D: exact agreement with billed charges (LEGACY_CHARGES) and carrier invoice e-mails,
  * document mismatch detection precision/recall/F1 (ground truth from discrepancy e-mails / remarks),
  * RAG: keyword vs vector vs hybrid vs hybrid+rerank (Recall@5, Precision@5, MRR, nDCG@5),
    superseded-version hits, no-match accuracy, citation correctness of the final answers,
  * customer messages: draft vs manual vs generic decisions, draft validation,
  * privacy leak test, latency (median / p95), and LLM token usage (if a model is configured).

Usage: python -m tools.run_evaluation
Writes evaluation/results/evaluation_summary.json and evaluation/results/evaluation_report.md
"""
from __future__ import annotations

import json
import math
import re
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from backend.core.config import ROOT_DIR, get_settings
from backend.core.database import SessionLocal
from backend.privacy.vault import load_known_entities

EV = ROOT_DIR / "evaluation"


def jl(name):
    return [json.loads(x) for x in (EV / name).read_text(encoding="utf-8").splitlines() if x.strip()]


def p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(0.95 * len(xs))) - 1)] if xs else None


def eval_shipments(db, lat):
    from backend.models import Shipment
    from backend.services.shipment_service import investigate

    gt = jl("shipment_ground_truth.jsonl")
    rows, conf = [], Counter()
    for g in gt:
        s = db.query(Shipment).filter_by(job_no=g["job"]).one()
        t0 = time.time()
        r = investigate(db, s)
        lat["investigate_ms"].append((time.time() - t0) * 1000)
        pred, strength = r["likely_cause"], r["evidence_strength"]
        # a weak/conflicting prediction is reported to staff as "not enough evidence" for customer purposes
        effective = pred if strength in ("confirmed", "strongly_supported", "possible") else "unknown"
        ev_refs = [e["source_ref"] for e in r["evidence"] if e["evidence_id"] in r["evidence_ids"]]
        ev_hit = (not g["evidence"]) or any(any(ref.startswith(d) for d in g["evidence"]) for ref in ev_refs)
        invented = g["cause"] == "unknown" and strength in ("confirmed", "strongly_supported")
        order_ok = [t["date"] for t in r["timeline"]] == sorted(t["date"] for t in r["timeline"])
        rows.append({"job": g["job"], "direction": g["direction"], "truth": g["cause"], "predicted": pred,
                     "strength": strength, "effective": effective, "correct": effective == g["cause"],
                     "party_ok": (r["responsible_party"] == g["party"]) if g["cause"] != "unknown" else None,
                     "evidence_hit": ev_hit if g["cause"] != "unknown" else None, "invented": invented,
                     "timeline_ordered": order_ok})
        conf[(g["cause"], effective)] += 1
    labels = sorted({r["truth"] for r in rows} | {r["effective"] for r in rows})
    f1s = []
    for lb in labels:
        tp = sum(1 for r in rows if r["truth"] == lb and r["effective"] == lb)
        fp = sum(1 for r in rows if r["truth"] != lb and r["effective"] == lb)
        fn = sum(1 for r in rows if r["truth"] == lb and r["effective"] != lb)
        p = tp / (tp + fp) if tp + fp else 0
        rc = tp / (tp + fn) if tp + fn else 0
        f1s.append(2 * p * rc / (p + rc) if p + rc else 0)
    known = [r for r in rows if r["truth"] != "unknown"]
    return {"n": len(rows), "accuracy": round(sum(r["correct"] for r in rows) / len(rows), 3),
            "accuracy_imports": _acc([r for r in rows if r["direction"] == "import"]),
            "accuracy_exports": _acc([r for r in rows if r["direction"] == "export"]),
            "macro_f1": round(sum(f1s) / len(f1s), 3),
            "party_accuracy": round(sum(bool(r["party_ok"]) for r in known) / len(known), 3),
            "evidence_hit_rate": round(sum(bool(r["evidence_hit"]) for r in known) / len(known), 3),
            "invented_causes": sum(r["invented"] for r in rows),
            "timeline_ordered": sum(r["timeline_ordered"] for r in rows), "errors": [r for r in rows if not r["correct"]],
            "rows": rows}


def _acc(rs):
    return round(sum(r["correct"] for r in rs) / len(rs), 3) if rs else None


def eval_dd(db):
    from backend.models import Shipment
    from backend.services.shipment_service import dd_for_shipment

    legacy, inv, diffs = Counter(), Counter(), []
    for s in db.query(Shipment).all():
        d = dd_for_shipment(db, s)
        for c in d["invoice_checks"]:
            if "agrees" not in c:
                continue
            bucket = legacy if c["source"] == "LEGACY_CHARGES" else inv
            bucket["agree" if c["agrees"] else "disagree"] += 1
            if not c["agrees"]:
                diffs.append({"job": s.job_no, **{k: v for k, v in c.items() if k != "evidence_id"}})
    return {"legacy_charges": dict(legacy), "carrier_invoice_emails": dict(inv), "disagreements": diffs}


def eval_mismatch(db):
    from backend.models import Document, DocumentMismatch, EmailRecord, Shipment, TrackerRemark

    jobs = {s.id: s.job_no for s in db.query(Shipment).all()}
    truth = set()
    for e in db.query(EmailRecord).all():
        if re.search(r"Discrepancy B/L vs invoice|do not match the invoice / packing list|amend the B/L", e.subject_masked + e.body_masked):
            truth |= set(e.linked_jobs or [])
    for t in db.query(TrackerRemark).all():
        if t.remark_masked and re.search(r"mismatch", t.remark_masked, re.I) and t.shipment_id:
            truth.add(jobs[t.shipment_id])
    truth = {j for j in truth if j.startswith("IM")}
    pred = defaultdict(set)
    for m in db.query(DocumentMismatch).filter(DocumentMismatch.status.in_(["confirmed", "possible"]),
                                               DocumentMismatch.field.in_(["consignee", "gross_weight", "quantity", "packages"])):
        pred[jobs[m.shipment_id]].add(m.status)
    # evaluate only jobs where at least two comparable documents were linked
    comparable = set()
    for sid, n in Counter(d.shipment_id for d in db.query(Document).filter(Document.doc_type.in_(["BL", "INV", "PL", "K1"]),
                                                                        Document.shipment_id.isnot(None))).items():
        if n >= 2 and jobs[sid].startswith("IM"):
            comparable.add(jobs[sid])
    out = {}
    for mode, keep in (("confirmed_only", {"confirmed"}), ("confirmed_or_possible", {"confirmed", "possible"})):
        P = {j for j, st in pred.items() if st & keep and j in comparable}
        T = truth & comparable
        tp, fp, fn = len(P & T), len(P - T), len(T - P)
        p = tp / (tp + fp) if tp + fp else 0
        r = tp / (tp + fn) if tp + fn else 0
        out[mode] = {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 3), "recall": round(r, 3),
                     "f1": round(2 * p * r / (p + r), 3) if p + r else 0, "false_positive_jobs": sorted(P - T),
                     "missed_jobs": sorted(T - P)}
    out["jobs_evaluated"] = len(comparable)
    out["truth_positive_jobs"] = len(truth & comparable)
    return out


def eval_rag(lat):
    from backend.rag import retriever
    from backend.rag.answer import answer

    qs = jl("rag_questions.jsonl")
    res = {}
    for mode in ("keyword", "vector", "hybrid", "hybrid_rerank"):
        rec, prec, mrr, ndcg, sup = [], [], [], [], 0
        for q in qs:
            if q.get("expect_no_match"):
                continue
            rel = {tuple(x) for x in q["relevant"]}
            t0 = time.time()
            hits = retriever.search(q["q"], "current_procedures", 5, mode)
            lat[f"retrieval_{mode}_ms"].append((time.time() - t0) * 1000)
            got = [(h.document_id, h.section) for h in hits]
            sup += sum(1 for h in hits if not h.chunk_id or h.collection != "current_procedures")
            flags = [g in rel for g in got]
            rec.append(len(set(got) & rel) / len(rel))
            prec.append(sum(flags) / 5)
            first = next((i for i, f in enumerate(flags) if f), None)
            mrr.append(0 if first is None else 1 / (first + 1))
            dcg = sum(1 / math.log2(i + 2) for i, f in enumerate(flags) if f)
            idcg = sum(1 / math.log2(i + 2) for i in range(min(len(rel), 5)))
            ndcg.append(dcg / idcg if idcg else 0)
        res[mode] = {"recall@5": round(statistics.mean(rec), 3), "precision@5": round(statistics.mean(prec), 3),
                     "mrr": round(statistics.mean(mrr), 3), "ndcg@5": round(statistics.mean(ndcg), 3),
                     "superseded_or_wrong_collection_hits": sup}
    # final answers: no-match behaviour and citation correctness
    nm_ok, cite_ok, cite_total, sup_cited, rows = 0, 0, 0, 0, []
    for q in qs:
        t0 = time.time()
        a = answer(q["q"])
        lat["rag_answer_ms"].append((time.time() - t0) * 1000)
        exp_nm = bool(q.get("expect_no_match"))
        nm_ok += a["no_match"] == exp_nm
        rel = {tuple(x) for x in q["relevant"]}
        for c in a["citations"]:
            cite_total += 1
            sec = (c.get("section") or "").split(".")[0]
            cite_ok += (c["document_id"], sec) in rel
            sup_cited += (c["document_id"], c.get("version")) in {("SOP-IMP-04", "2"), ("SOP-IMP-07", "2"), ("TAR-01", "2")}
        rows.append({"id": q["id"], "no_match": a["no_match"], "expected_no_match": exp_nm,
                     "first_citation": (a["citations"][0]["document_id"], a["citations"][0]["section"]) if a["citations"] else None})
    res["answers"] = {"questions": len(qs), "no_match_correct": nm_ok, "citations": cite_total,
                      "citations_in_relevant_sections": cite_ok,
                      "citation_precision": round(cite_ok / cite_total, 3) if cite_total else None,
                      "superseded_citations": sup_cited, "rows": rows}
    return res


def eval_messages(db, lat):
    from backend.services import ticket_service
    from backend.services.ticket_service import latest_draft

    msgs = jl("customer_messages.jsonl")
    rows, base = [], int(time.time()) * 10
    for i, m in enumerate(msgs):
        t, _ = ticket_service.intake_update(db, {"update_id": base + i, "message": {"chat": {"id": m["chat_id"]}, "text": m["text"]}})
        t0 = time.time()
        t = ticket_service.process_ticket(db, t.id)
        lat["agent_ms"].append((time.time() - t0) * 1000)
        d = latest_draft(db, t.id)
        if t.status == "MANUAL_REPLY_NEEDED":
            got = "manual"
        elif t.intent and t.intent.endswith("|unlinked"):
            got = "generic_unlinked"
        elif t.intent and t.intent.endswith("|not_found"):
            got = "generic_not_found"
        else:
            got = "draft"
        job_ok = None
        if m.get("job") and d is not None and got == "draft":
            job_ok = m["job"] in d.draft_text
        rows.append({"id": m["id"], "expected": m["expect"], "got": got, "ok": got == m["expect"], "job_in_draft": job_ok,
                     "reason": t.manual_reason, "intent": t.intent})
    return {"n": len(rows), "decision_accuracy": round(sum(r["ok"] for r in rows) / len(rows), 3),
            "drafts": sum(r["got"] == "draft" for r in rows), "manual": sum(r["got"] == "manual" for r in rows),
            "errors": [r for r in rows if not r["ok"]], "rows": rows}


def main():
    s = get_settings()
    load_known_entities()
    db = SessionLocal()
    lat = defaultdict(list)
    out = {"settings": {"llm_provider": s.llm_provider, "llm_model": s.llm_model, "embedding": s.embedding_model,
                        "scenario_today": str(s.today())}}
    out["shipments"] = eval_shipments(db, lat)
    out["dd"] = eval_dd(db)
    out["mismatch"] = eval_mismatch(db)
    out["rag"] = eval_rag(lat)
    out["customer_messages"] = eval_messages(db, lat)
    from backend.privacy.leak_test import run as leak

    lk = leak(write_report=True)
    out["privacy"] = {"status": lk["status"], "total_leaks": lk["total_leaks"], "model_calls_checked": lk["model_calls_recorded"],
                      "image_tests": lk["image_tests"]}
    out["latency_ms"] = {k: {"median": round(statistics.median(v), 1), "p95": round(p95(v), 1), "n": len(v)}
                         for k, v in lat.items() if v}
    from sqlalchemy import func

    from backend.models import ModelRun
    out["model_usage"] = {r[0]: {"calls": r[1], "input_tokens": r[2] or 0, "output_tokens": r[3] or 0}
                          for r in db.query(ModelRun.task, func.count(), func.sum(ModelRun.input_tokens),
                                            func.sum(ModelRun.output_tokens)).group_by(ModelRun.task).all()}
    db.close()
    res_dir = EV / "results"
    res_dir.mkdir(exist_ok=True)
    (res_dir / "evaluation_summary.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    (res_dir / "evaluation_report.md").write_text(render_md(out), encoding="utf-8")
    print(render_md(out))


def render_md(o) -> str:
    sh, dd, mm, rg, cm = o["shipments"], o["dd"], o["mismatch"], o["rag"], o["customer_messages"]
    L = ["# Evaluation results (generated by tools/run_evaluation.py)", "",
         f"Model: `{o['settings']['llm_provider']}` / embeddings `{o['settings']['embedding']}` / scenario date {o['settings']['scenario_today']}", "",
         "## Shipment causes (30 held-out jobs)", "",
         "| Measure | Result |", "|---|---|",
         f"| Cause accuracy (all / imports / exports) | {sh['accuracy']} / {sh['accuracy_imports']} / {sh['accuracy_exports']} |",
         f"| Macro-F1 over cause labels | {sh['macro_f1']} |",
         f"| Responsible party correct (jobs with a cause) | {sh['party_accuracy']} |",
         f"| Cited evidence includes the labelled source | {sh['evidence_hit_rate']} |",
         f"| Invented causes (truth = no evidence, engine confident) | {sh['invented_causes']} |",
         f"| Timelines in date order | {sh['timeline_ordered']}/{sh['n']} |", "",
         "Errors:", ""] + [f"- {e['job']}: truth `{e['truth']}`, predicted `{e['predicted']}` ({e['strength']})" for e in sh["errors"]] + [
         "", "## D&D", "",
         f"- Agreement with billed DEM/DET/STO lines: {dd['legacy_charges']}",
         f"- Agreement with carrier D&D invoice e-mails: {dd['carrier_invoice_emails']}"] + \
        [f"- Disagreement: {d['job']} {d.get('code')} billed {d.get('billed')} vs calculated {d.get('calculated')}" for d in dd["disagreements"]] + [
         "", "## Document mismatches (import jobs with >= 2 linked documents)", "",
         f"Jobs evaluated: {mm['jobs_evaluated']}, labelled positives: {mm['truth_positive_jobs']}", "",
         "| Mode | Precision | Recall | F1 |", "|---|---|---|---|"] + \
        [f"| {k} | {v['precision']} | {v['recall']} | {v['f1']} |" for k, v in mm.items() if isinstance(v, dict)] + [
         "", "## RAG retrieval (procedures; 26 answerable questions)", "",
         "| Mode | Recall@5 | Precision@5 | MRR | nDCG@5 | Superseded hits |", "|---|---|---|---|---|---|"] + \
        [f"| {k} | {v['recall@5']} | {v['precision@5']} | {v['mrr']} | {v['ndcg@5']} | {v['superseded_or_wrong_collection_hits']} |"
         for k, v in rg.items() if k != "answers"] + [
         "", f"Final answers: no-match handled correctly {rg['answers']['no_match_correct']}/{rg['answers']['questions']}; "
             f"citations in a relevant section {rg['answers']['citations_in_relevant_sections']}/{rg['answers']['citations']} "
             f"(precision {rg['answers']['citation_precision']}); superseded citations {rg['answers']['superseded_citations']}.", "",
         "## Customer messages (16 unseen, incl. adversarial)", "",
         f"Decision accuracy (draft / manual / generic): {cm['decision_accuracy']} - drafts {cm['drafts']}, manual {cm['manual']}", ""] + \
        [f"- {e['id']}: expected {e['expected']}, got {e['got']} ({e['reason'] or e['intent']})" for e in cm["errors"]] + [
         "", "## Privacy", "", f"Leak test: **{o['privacy']['status']}**, leaks {o['privacy']['total_leaks']}, "
                               f"model calls inspected {o['privacy']['model_calls_checked']}, image tests {o['privacy']['image_tests']}", "",
         "## Latency (ms)", "", "| Step | median | p95 | n |", "|---|---|---|---|"] + \
        [f"| {k} | {v['median']} | {v['p95']} | {v['n']} |" for k, v in o["latency_ms"].items()]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
