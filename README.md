# Freight Hold Assistant

Freight Hold Assistant helps a freight forwarder's operations team answer customers who ask why their container is held or why they were charged detention and demurrage (D&D). It gathers the evidence from shipment records, e-mails and scanned documents, works out the most likely cause, calculates the D&D charges in code, and drafts a reply that cites the company's own procedures. A staff member checks and approves every reply before it is sent to the customer on Telegram, and personal data is masked before any AI step. It's built on fictional data for Selat Bestari Logistics, a made-up forwarder in Port Klang.

- Author: **Raihanah Adawiyah binti Shaharuddin**
- Capstone 2 - AI Engineering - Individual project - Licence: MIT

## Problem
Customers and sales staff ask on chat why a container is held, delayed or not shipped and why D&D was charged. An operations executive answers one by one: job system, customs portal, permit status, carrier e-mails, scanned documents and an Excel tracker - about 40 minutes per question, often from memory of the procedures and sometimes wrong. The legacy system stores only a status code (`HLD`, `QRY`), never the reason.

## What it does
**Built and working**
- Search by job, B/L or container (any format: `FQVU 522259-5`, `fqvu5222595`, `im260097`).
- Cleans the legacy exports (page headers, subtotals, comma decimals, trailing minus, `dd.mm.yyyy`, cp1252, USD lines), the 5-sheet tracker, 575 e-mails, 474 PDFs (text, scanned, rotated/faint, bundles, ID copies) with OCR.
- Links everything by job -> B/L -> validated container -> OCR-recovered ids -> customer+goods+quantity -> vessel/voyage -> terminal window; flags mis-linked e-mails.
- Deterministic cause engine: most likely cause, evidence strength (confirmed / strongly supported / possible / conflicting / unknown), timeline, responsible party, conflicts and missing evidence - never invents a cause.
- D&D in code (Decimal): days over free time, amount per container and tier, split by cause and party (POL-01); reproduces 74/75 billed lines and 39/39 carrier invoices exactly.
- Document mismatches (consignee, gross weight, quantity, packages, description, containers) with SOP-IMP-07 v3 tolerances; OCR differences shown as "possible".
- Procedures & closed cases RAG: current versions only, section-aware chunks masked before embedding, hybrid (full-text + vector) + re-rank, clause-level citations with links that open the page, closed cases shown as history with "bad practice / incomplete" warnings, explicit "no matching procedure or case", comparison with keyword search.
- Telegram intake (simulator or real Bot API, same code) -> tickets -> LangGraph agent -> draft with sources or manual hand-over with reason -> approve / edit / reject -> transactional outbox -> Telegram. Ownership enforced; unlinked chats get no details.
- Roles (operations, supervisor, admin) enforced on the server; audit log; dashboard with pending reviews after sign-in; supervisor view of response times and common causes.
- Review reminders by e-mail after `REVIEW_REMINDER_MINUTES` (default 120), one per ticket per recipient, durable across restarts.
- Read-only staff chatbot (procedures/cases with citations; tickets within the user's role).
- Privacy gateway (structured, free text, OCR, images, customer messages), encrypted token vault, leak test (0 leaks), masked run log.
- Evaluation harness, cost estimator, load test, 95 automated tests.

**Designed only:** production secrets manager/TLS, Redis rate limiting, image redaction (we withhold instead), automatic retention purge jobs; a live LLM run (the client is built and tested with a mock; no API was reachable during the build).

## Demo video
<!-- Upload your MP4 to this repository README (drag & drop in the GitHub editor) and paste the link on the next line. Script: docs/demo_video_script.md -->

https://github.com/user-attachments/assets/9ad604df-3bf8-46e7-aff1-05c8264c757f

## Architecture
```mermaid
flowchart LR
  SRC["Exports, tracker, e-mails,<br/>PDFs/scans, procedures,<br/>closed cases"] --> ING["Parse + OCR +<br/>normalise + link"]
  ING --> GW{{"Privacy gateway<br/>mask + validate"}}
  TG["Telegram<br/>(simulator / Bot API)"] -->|message| GW
  GW <--> V[("Encrypted<br/>token vault")]
  GW --> DB[("PostgreSQL:<br/>masked evidence,<br/>tickets, audit")]
  GW --> IDX[("pgvector + FTS:<br/>masked chunks")]
  DB --> ENG["Deterministic engines:<br/>cause, timeline,<br/>D&D, mismatches"]
  IDX --> RAG["Hybrid RAG +<br/>citations"]
  ENG & RAG --> AG["LangGraph agent<br/>(no send tool)"]
  AG -.->|"masked facts only,<br/>re-checked"| LLM[("Optional LLM")]
  AG --> HUM["Staff approval<br/>(edit / reject)"]
  HUM --> OUT["Outbox"] -->|approved reply| TG
```
More: [design document](docs/architecture.md) - [data linking & assumptions](docs/workflow.md) - [database](docs/database_design.md) - [API](docs/api_documentation.md).

Screenshots (masked data): [dashboard](docs/screenshots/01_dashboard.png) - [investigation](docs/screenshots/02_investigation.png) - [D&D](docs/screenshots/03_dd.png) - [mismatches](docs/screenshots/04_mismatches.png) - [approval](docs/screenshots/05_approval.png) - [chatbot](docs/screenshots/06_chatbot.png)

## How to run
1. **Prerequisites:** Python 3.12; PostgreSQL 16 with pgvector (Docker: `docker compose up -d`); Tesseract OCR 5 on PATH; the capstone folder with `exports/` and `company_files/` (kept **outside** this repository); the capstone legacy system and test tools (`system_start.bat`) for the Telegram simulator (port 8082) and test mailbox (SMTP 1026).
2. **Install:**
   ```bash
   python -m venv .venv && source .venv/bin/activate      # Windows: scripts/setup.ps1 (conda)
   pip install -r requirements.txt
   ```
3. **Settings:** `cp .env.example .env` and fill in your own values: `SOURCE_DATA_DIR` (path to the capstone folder), `TOKEN_VAULT_KEY` (`python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`), `SESSION_SECRET`, `PSEUDONYM_SECRET`, `TELEGRAM_WEBHOOK_SECRET`. Leave `LLM_PROVIDER=offline` (no data leaves) or set an OpenAI-compatible endpoint and key.
4. **Database:** `alembic upgrade head` (or `python scripts/init_db.py`).
5. **Data:** `python -m tools.ocr_all` (OCR of scans, ~20 min once, cached encrypted), `python -m tools.ingest_documents`, `python -m tools.build_index`.
6. **Users:** `python scripts/create_admin.py` (prompts; no default passwords). Sign in as admin -> Administration -> create the operations and supervisor accounts -> link Telegram chats (verify each chat first; for the simulator an admin may bulk-import the verified list: `python scripts/import_telegram_links.py --admin <admin>`).
7. **Start:** `scripts/start.sh` (or `scripts/start.ps1`), i.e. `uvicorn backend.main:app`, `python -m backend.workers.run_workers`, `streamlit run frontend/app.py`. Open **http://127.0.0.1:8501**; API docs at http://127.0.0.1:8000/docs.
8. **Real Telegram bot:** create a bot with BotFather, set `TELEGRAM_MODE=telegram`, `TELEGRAM_API_BASE=https://api.telegram.org`, `TELEGRAM_BOT_TOKEN=<token>` (only in `.env`), link your own chat id as a test customer, use made-up data only.
9. **Tests / evaluation:** `pytest` (uses database `freight_assistant_test`), `python -m tools.run_evaluation`, `python -m tools.cost_estimate`, `python -m tools.load_test --user <sup> --password <pw>`.

## Example
Question (customer, Telegram): *"IM260097 is stuck. What do we need to do now and what documents do you need from us?"*

| | |
|---|---|
| Cause | **Document mismatch / amendment** - evidence **confirmed** |
| Evidence | B/L consignee `[ORG_58ba…]` vs invoice/packing list/K1 `[ORG_8df2…]` (confirmed, text PDFs); gross weight B/L 358.5 kg vs PL 313.3 kg (12.6 %, outside the 1 % tolerance); K1 submitted 17/11 status SUB; link warning: e-mail 20261109_0529 cites IM260097 but its container belongs to IM260098 |
| Timeline | 07/11 job opened -> 13/11 pre-alert ETA 18/11 -> 17/11 K1 submitted -> 19/11 discharged -> (not released) |
| Party | Shipper (document error): billed to consignee, recoverable from shipper (POL-01 v2 s.3, SOP-IMP-07 v3 s.5.1) |
| D&D | TJMR free time 7 days from 19/11 -> none accrued yet at 20/11 (free time ends 26/11) |
| Draft (for approval) | "…The shipping documents do not agree with each other and a corrected document has been requested. Key dates: … Documents we need from you: Amended commercial invoice and packing list; Shipper's written amendment request for the B/L. …" - cites SOP-IMP-07 v3 s.4 (p.2), s.6 (p.3), s.5 (p.3) |

## Roles
| Role | Sees and does |
|---|---|
| Operations executive | Own + unassigned tickets and drafts; investigations, evidence, citations, original scans (audited, never ID copies); approve / edit / reject / manual reply; staff chatbot |
| Supervisor | Everything operations can, for **all** tickets; overdue list; reassign; approval history; response-time and common-cause dashboard |
| Admin | Users and roles, Telegram links, procedure versions, admin audit; **cannot** see ticket contents, approve or send |

## Procedures, cases and citations
`PROCEDURE_REGISTER.csv` + each PDF's own header decide the current version (superseded SOP-IMP-04 v2, SOP-IMP-07 v2, TAR-01 v2 are never searchable). Chunks follow numbered sections per page (tables kept row by row), are masked, embedded locally and full-text indexed. Answers cite document, version, section/clause and page with a signed link that opens the page. Closed cases are a separate collection, shown as history, flagged when they record bad practice or are incomplete.

| Retrieval (26 questions) | Recall@5 | MRR | nDCG@5 |
|---|---|---|---|
| Keyword (PostgreSQL FTS) | 0.83 | 0.60 | 0.65 |
| Vector (local embeddings) | 0.81 | 0.72 | 0.72 |
| Hybrid | 0.92 | 0.72 | 0.76 |
| **Hybrid + re-rank (used)** | **0.96** | **0.81** | **0.84** |

## Privacy and PDPA
Masked before storage/indexing and before any model: names, companies of customers, phones, e-mails, addresses, NRIC/passport numbers (also when OCR garbles them), bank accounts, vehicle plates, chat ids. Signatures are cut from e-mails; identity-card pages are withheld and never shown; unreadable OCR pages are withheld. The AI never sees images, originals, the vault or other customers' data. Default: **no personal data leaves Malaysia** (offline model, local embeddings); a cloud model would receive masked, minimised facts only after a fail-closed re-check (TIA in the note). Telegram is overseas: only approved replies about the customer's own shipment, only to admin-verified chats. **Leak test: 0 leaks** across model payloads/responses, index, evidence, OCR pages, drafts and logs.
See the [Privacy Design Note](docs/privacy_design_note.md), [DPIA](docs/dpia.md) and [cross-border summary](docs/pdpa_cross_border.md).

## Security, load and AI harness
- [Security](docs/security.md): Argon2id, server-side sessions, lockout, permission on every endpoint (tested with direct requests), prompt-injection defences, safe file handling, signed links, audit log, no secrets in code.
- [Load](docs/load_management.md): 20 concurrent staff - 735 requests, all OK, p95 0.96 s; 60-message burst - 0 lost, 0 duplicates; model down - deterministic fallback.
- [AI harness](docs/ai_harness.md): versioned prompts, LangGraph agent with scoped tools, structured outputs, citation and draft validation, retries/circuit breaker/fallbacks, tracing to prompt version.

## Time saved
| Step | Before (min) | After (min) |
|---|---:|---:|
| Identify job, open job system / charges | 5 | 0 |
| Search e-mails, tracker, customs and permit status | 9 | 0 |
| Review documents / mismatches | 6 | 0.5 |
| Reconstruct timeline, decide cause | 5 | 1 |
| Calculate D&D and split | 6 | 0.5 |
| Check procedure / cases | 3 | 0.5 |
| Write reply | 5 | 0.5 |
| Human review and approval | 1 | 2 |
| **Total** | **40** | **5** |

Time saved: **35 minutes (87.5 %)** per question. Before-times are reasoned estimates; system time is measured (< 1 s); the human "after" minutes are estimates to be replaced by your own stopwatch measurement - protocol in [docs/time_saved.md](docs/time_saved.md).

## Cost estimate
GPT-5 mini (USD 0.25 in / 2.00 out per 1M tokens, OpenAI pricing page, checked 8 Dec 2026); local embeddings (free). Per customer message ~1,570 input + ~600 output tokens -> **USD 0.0016**; per staff procedure question **USD 0.0010**; investigations and D&D use no model. At 120 messages + 80 questions per day: **USD 0.27/day (~RM 1.15)**. Tokens: input measured from the real prompts, output estimated; with a key, `tools/cost_estimate.py` switches to measured usage. Details: [docs/cost_estimation.md](docs/cost_estimation.md).

## Evaluation
30 held-out jobs (12 exports, 18 imports, 9 without a cause), 28 RAG questions, 16 unseen customer messages (incl. adversarial), D&D against all billed lines and carrier invoices.

| Measure | Result |
|---|---|
| Cause accuracy / invented causes | 30/30 / 0 |
| D&D exact vs billed / vs carrier invoices | 74/75 / 39/39 |
| Mismatch detection (confirmed or possible) | P 0.56, R 1.00 |
| Superseded procedure retrieved or cited | 0 |
| No-match handled | 28/28 |
| Draft vs manual vs generic decisions | 16/16 |
| Privacy leaks | 0 |

Several fixes were made after seeing failures on these sets (listed with before/after in the [evaluation report](docs/evaluation_report.md)), so treat the scores as optimistic; the labels were drafted with AI help and must be checked.

## Assumptions, risks and limits
- "Today" = 20/11/2026. D&D interpretation (elapsed calendar days minus free days; tiers per container; POL-01 split) is validated against carrier invoices - see [workflow](docs/workflow.md).
- **Do not trust the answer when:** evidence strength is *possible*, *conflicting* or *unknown*; the investigation shows link warnings; a value comes from a low-confidence scan; D&D is marked *estimate*; the cause comes only from a tracker remark; the question concerns a closed case (history, not a rule).
- Rules were built on this dataset's message wording; new wording falls back to "not enough evidence" rather than a guess, which may increase manual hand-overs.
- 81 of 497 documents could not be linked (ID copies, unreadable scans, no identifiers) - listed for manual review.
- The LLM path is tested with a mock model only; a live model must pass the same evaluation and leak test before use.

## Improvement plan
Short version (full discussion: [docs/improvement_plan.md](docs/improvement_plan.md)): first make the company record causes properly - a mandatory reason code on every status change, job number in every e-mail subject, a structured customs/permit log, no ID copies or driver ICs in shared folders; pilot the tool offline with one team and measure; then decide between a local model and a cloud model with a TIA and contract; finally roll out the real Telegram bot with a customer privacy notice. Main risks: staff not adopting reason codes, over-trust in drafts (mitigated by mandatory approval and evidence strength), provider changes (re-run the leak test).

## AI assistance
Built with an AI coding assistant (Anthropic Claude) for code generation, debugging, test writing and drafting documentation; the assistant also drafted the evaluation labels from the raw sources. The assistant worked on the fictional capstone data inside a private environment. **[Author: describe in your own words what you reviewed, changed and verified, and confirm you can explain every part.]**

## License
MIT - see [LICENSE](LICENSE).
