# Load management and reliability

| Concern | Control | Where |
|---|---|---|
| Many staff at once | Stateless API (`uvicorn --workers N`), DB connection pool (10 + 20 overflow, pre-ping, timeout) | `core/database.py` |
| Abuse / spikes | Per-user API rate limit (240/min), per-IP login limit, webhook limit | `core/dependencies.py` |
| Many customer messages | Durable intake: one ticket per `update_id` (unique constraint) -> PostgreSQL work queue -> agent workers (`FOR UPDATE SKIP LOCKED`) | `ticket_service.intake_update`, `services/queue.py` |
| No message lost | The poller advances the Telegram offset only after the ticket is committed; stuck tasks are reclaimed after 10 min; failed tasks retry with backoff then go to DEAD | `workers/run_workers.py` |
| No message answered twice | Outbox row per approval with unique idempotency key; ticket state check; `SENT` only after Telegram returns a message id; a timeout becomes `UNKNOWN` (not retried automatically, shown on the dashboard) | `workers/outbox_worker.py` |
| Slow / failing model | 30 s timeout, 2 retries with backoff, circuit breaker (3 failures -> 60 s open), deterministic fallback (template drafts, extractive answers) | `integrations/llm_client.py` |
| Vector search down | RAG answers "Procedure search is unavailable" (never invents) | `rag/answer.py` |
| Heavy work | OCR is pre-computed in parallel and cached (encrypted); ingestion runs offline; embeddings batched | `tools/ocr_all.py` |
| Repeated work | OCR cache by file hash; local embedding model reused; deterministic investigations are ~2 ms | - |
| E-mail failures | Persistent notification rows, backoff, max 5 attempts, DEAD state | `services/notification_service.py` |

## Load test (`python -m tools.load_test`, measured 8 Dec 2026 on the development machine: 16 vCPU, API with 4 workers)

| Test | Result |
|---|---|
| 20 concurrent staff for 20 s (investigate / RAG / ticket list) | 735 requests, 36.8 req/s, median 378 ms, p95 958 ms, **all 200** |
| Burst of 60 Telegram updates through the live poller and agent workers | 60 tickets, **0 lost, 0 duplicates**, all processed (re-delivery of an already-seen update is tested separately in `tests/integration/test_ticket_flow.py`) |
| Model unavailable (simulated timeout) | RAG answered in extractive mode with citations; customer ticket still got a validated template draft (`PENDING_REVIEW`) |
| SMTP server down during reminders (observed in the demo run) | Reminders stayed `PENDING`, were retried with backoff and delivered once the server was back; 6 e-mails, no duplicates after a worker restart |

Limits: the rate limiter is in-process (with several API processes each has its own window); production would use Redis. The agent workers run in one process with threads; scale by starting more worker processes (the queue is safe for that).
