# AI harness

## Prompts (versioned files in `prompts/`)
Each file starts with `version: X.Y`. Every model call records `prompt@version+guardrails@version` in `model_runs.prompt_version` and in the draft (`reply_drafts.prompt_version`), so any draft can be traced to the exact prompt.

| Prompt | Version | Used by |
|---|---|---|
| `system_guardrails.md` | 1.1 | prepended to every call |
| `intent_classification.md` | 1.0 | agent: classify customer message |
| `customer_reply.md` | 1.3 | agent: word the draft from facts |
| `procedures_qa.md` | 1.2 | RAG answers |
| `staff_chatbot.md`, `shipment_investigation.md` | 1.0 | reserved (routing/summary are deterministic today) |

## Agent graph (LangGraph, `backend/agents/graph.py`, version `agent-graph@1.2`)
`validate_input -> guard_input -> classify_intent -> resolve_shipment(ownership) -> [manual | generic_unlinked | generic_not_found | retrieve_evidence -> retrieve_procedures -> retrieve_cases -> assess_evidence -> (manual | generate_draft)]`. Each node appends a trace entry (node + counts/flags, no text) stored with the draft and shown to the reviewer.

## Tools (scoped, `backend/agents/tools.py`)
`search_shipment(customer_id, ids)`, `get_shipment_investigation`, `calculate_dd`, `procedure_section(code, title)`, `search_current_procedures`, `search_closed_cases`. Each checks ownership itself; a non-owned shipment is indistinguishable from a missing one. No SQL, file, vault or send tool exists.

## Retrieval
Section-aware chunks (tables kept row by row), masked before embedding; local LSA embeddings (TF-IDF word+char n-grams -> 256-d SVD) or any OpenAI-compatible embedding endpoint (`dimensions=256`); PostgreSQL full-text search; reciprocal-rank fusion; light re-ranker (term coverage + section-type priors); collection filter (current procedures only; closed cases separate; superseded never searchable); relevance threshold -> explicit "No matching procedure or case…". Malay operational words are expanded to English at query time.

Chunk size: procedure sections are 20-200 tokens, so the blueprint's 600-900 token window would merge unrelated sections; we chunk by numbered section per page instead (evaluation: hybrid+rerank Recall@5 0.96).

## Structured outputs and validation
- Pydantic schemas (`agents/output_schemas.py`) for intent and reply; invalid JSON or schema -> fallback.
- Citations: must point to a chunk retrieved for this answer, on the right page, with a clause that exists in that chunk, and (for procedures) a version (`rag/citations.validate_citations`). Invalid statements are dropped; if none remain, the extractive answer is used.
- Draft guardrails: no other job/B/L/container, no numbers not computed by code, no promises (release date, waiver, refund), no personal data; failure -> template draft; template failure -> manual hand-over.

## Retries, fallbacks, degradation
Timeout, retries with backoff, circuit breaker, privacy block (fail closed) -> deterministic path. The deterministic path is also the default (`LLM_PROVIDER=offline`), so the system is complete without any model.

## Tracing
`model_runs`: run id, task, prompt version, provider, model, input/output tokens, latency, status (`completed`, `failed`, `blocked_privacy`, `circuit_open`, `output_blocked_privacy`), cost, ticket ref, SHA-256 of the payload (not the payload). `logs/masked_run_log.jsonl`: ticket events (created/processed/sent) and model runs, redacted.

## Local model option (bonus)
Point `LLM_BASE_URL` at a local OpenAI-compatible server (e.g. Ollama `http://127.0.0.1:11434/v1`, `LLM_MODEL=qwen2.5:7b-instruct`) so the sensitive steps run in Malaysia; compare with `python -m tools.run_evaluation` (same test sets) against the cloud model.
