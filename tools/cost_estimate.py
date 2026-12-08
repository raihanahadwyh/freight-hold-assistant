"""Cost per run.

Two modes:
  * measured  - if `model_runs` holds calls made with a real provider, their reported token
                usage is used (this is the number to put in the report once a key is set);
  * estimated - otherwise the real prompts are produced by running the pipeline against a
                recording mock model, and tokens are estimated as characters / 4 (OpenAI's
                rule of thumb for English); output tokens are estimated from the expected
                output size (+ reasoning tokens, see --reasoning-tokens).

Usage: python -m tools.cost_estimate [--price-in 0.25 --price-out 2.00 --emb-price 0.02]
"""
from __future__ import annotations

import argparse
import json
import statistics

from sqlalchemy import func

from backend.core.config import ROOT_DIR
from backend.core.database import SessionLocal
from backend.models import ModelRun
from backend.privacy.vault import load_known_entities

MESSAGES = [(700100740, "IM260097 is stuck. What documents do you need?"),
            (700100666, "Caj demurrage untuk TJMR26133838 ni kenapa tinggi sangat?"),
            (700100148, "FQVU 522259-5 - any update? Why so long?"),
            (700100481, "Tolong check, kenapa container IM260036 masih tahan?"),
            (700100370, "Hi, why is IM260032 still held? Please advise.")]
QUESTIONS = ["What do we do when an import permit is pending?", "Who pays D&D for congestion?",
             "What documents are needed for a valuation query?", "How fast must a K2 query be answered?"]


def est_tokens(s: str) -> int:
    return max(1, len(s) // 4)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--price-in", type=float, default=0.25, help="USD per 1M input tokens (gpt-5-mini)")
    ap.add_argument("--price-out", type=float, default=2.00, help="USD per 1M output tokens (gpt-5-mini)")
    ap.add_argument("--emb-price", type=float, default=0.02, help="USD per 1M tokens (text-embedding-3-small)")
    ap.add_argument("--reasoning-tokens", type=int, default=150,
                    help="hidden reasoning tokens per call at reasoning_effort=minimal (estimate)")
    ap.add_argument("--usd-myr", type=float, default=4.20)
    ap.add_argument("--msgs-per-day", type=int, default=120)
    ap.add_argument("--questions-per-day", type=int, default=80)
    a = ap.parse_args()
    load_known_entities()
    db = SessionLocal()
    real = db.query(ModelRun.task, func.count(), func.avg(ModelRun.input_tokens), func.avg(ModelRun.output_tokens)) \
        .filter(ModelRun.provider != "offline", ModelRun.status == "completed", ModelRun.input_tokens > 0) \
        .group_by(ModelRun.task).all()
    per_task = {}
    mode = "measured"
    if real:
        for task, n, ai, ao in real:
            per_task[task] = {"calls": n, "input": float(ai), "output": float(ao)}
    else:
        mode = "estimated"
        from backend.integrations import llm_client
        from backend.privacy.leak_test import RecordingLLM
        from backend.rag.answer import answer
        from backend.services import ticket_service

        rec = RecordingLLM()
        old = llm_client.get_llm()
        llm_client.set_llm(llm_client.LLMClient(transport=rec))
        try:
            import random
            base = random.randint(100_000_000, 900_000_000)
            for i, (c, t) in enumerate(MESSAGES):
                tk, _ = ticket_service.intake_update(db, {"update_id": base + i, "message": {"chat": {"id": c}, "text": t}})
                ticket_service.process_ticket(db, tk.id)
            for q in QUESTIONS:
                answer(q)
        finally:
            llm_client.set_llm(old)
        out_size = {"intent": 40, "customer_reply": 260, "procedures_qa": 220}
        for p in rec.payloads:
            sysmsg = json.loads(p)["messages"][0]["content"]
            task = ("intent" if "classify a customer's chat" in sysmsg else "customer_reply" if "draft a short reply" in sysmsg
                    else "procedures_qa")
            d = per_task.setdefault(task, {"calls": 0, "inputs": []})
            d["calls"] += 1
            d["inputs"].append(est_tokens(json.loads(p)["messages"][0]["content"] + json.loads(p)["messages"][1]["content"]))
        for task, d in per_task.items():
            d["input"] = statistics.mean(d.pop("inputs"))
            d["output"] = out_size[task] + a.reasoning_tokens
    db.close()

    def cost(task):
        d = per_task.get(task)
        if not d:
            return 0.0
        return d["input"] / 1e6 * a.price_in + d["output"] / 1e6 * a.price_out

    q_embed_tokens = 25     # one query embedding if a hosted embedding model replaces the local one
    per_message = cost("intent") + cost("customer_reply")
    per_question = cost("procedures_qa") + q_embed_tokens / 1e6 * a.emb_price
    index_build = 504 * 180 / 1e6 * a.emb_price     # 504 chunks x ~180 tokens, one-off, hosted embeddings
    daily = a.msgs_per_day * per_message + a.questions_per_day * per_question
    res = {"mode": mode, "prices_usd_per_1M": {"input": a.price_in, "output": a.price_out, "embedding": a.emb_price},
           "per_task_avg_tokens": {k: {"input": round(v["input"]), "output": round(v["output"])} for k, v in per_task.items()},
           "cost_per_customer_message_usd": round(per_message, 6), "cost_per_staff_question_usd": round(per_question, 6),
           "cost_per_shipment_investigation_usd": 0.0,
           "one_off_index_build_hosted_embeddings_usd": round(index_build, 4),
           "volume_assumption": {"customer_messages_per_day": a.msgs_per_day, "staff_questions_per_day": a.questions_per_day},
           "cost_per_day_usd": round(daily, 4), "cost_per_day_myr": round(daily * a.usd_myr, 3),
           "cost_per_month_usd_22_working_days": round(daily * 22, 2)}
    out = ROOT_DIR / "evaluation" / "results" / "cost_estimate_summary.json"
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
