# Design document: Freight Hold Assistant

## 1. Users and who answers what

| Who asks | What they ask | Who answers today | Who answers with this system |
|---|---|---|---|
| Customer (consignee / exporter) on Telegram | "Why is my container held / delayed / not shipped?", "Why was I charged D&D?" | Operations executive, from memory, after opening 5-6 systems | Agent drafts, **operations executive approves/edits/rejects**, system sends |
| Sales / operations staff | Same questions about a job, container or B/L | Operations executive | Shipment Investigation screen (evidence, timeline, D&D) |
| Operations staff | "What does the procedure say?", "How was this handled before?" | Supervisor / memory | Staff chatbot + RAG with citations |
| Supervisor | Overdue drafts, who approved what, response times | Manual follow-up | Dashboard, reminders, audit log |
| Admin | Users, roles, Telegram links, procedure versions | IT | Administration screen (cannot approve replies) |

## 2. Architecture and data flow

```mermaid
flowchart LR
  subgraph SRC["Sources (read-only, stay on company machine)"]
    EXP[Legacy exports<br/>job/container/charges/SE16]
    TRK[Ops_Tracker.xlsx]
    EML[575 e-mails]
    PDF[PDFs: text + scanned<br/>bundles, ID copies]
    CO[Procedures, register,<br/>closed cases]
    TG[Telegram<br/>simulator / Bot API]
  end
  subgraph PRIV["Privacy boundary (local, Malaysia)"]
    ING[Parsers + OCR<br/>normalise + link]
    GW[Privacy gateway<br/>detect + mask + validate]
    VAULT[(Encrypted token vault<br/>schema 'vault')]
    IMG[Image privacy:<br/>ID pages withheld,<br/>low-OCR text withheld]
  end
  subgraph APP["New application (FastAPI + Streamlit + workers)"]
    DB[(PostgreSQL<br/>masked evidence,<br/>tickets, audit)]
    VEC[(pgvector + FTS<br/>masked chunks)]
    ENG[Deterministic engines:<br/>cause scoring, timeline,<br/>D&D calculator, mismatch]
    RAG[Hybrid retrieval<br/>+ rerank + citations]
    AG[LangGraph agent<br/>no send tool]
    APR[Human approval<br/>+ outbox]
    UI[Staff UI<br/>role-aware]
  end
  LLM[(Optional cloud LLM<br/>OpenAI-compatible)]
  EXP & TRK & EML & PDF --> ING --> GW --> DB
  CO --> GW --> VEC
  GW <--> VAULT
  PDF --> IMG --> GW
  TG -->|update| GW
  DB --> ENG --> AG
  VEC --> RAG --> AG
  AG -->|masked facts only<br/>gateway re-check| LLM
  AG -->|draft| APR
  UI --> APR -->|approved text<br/>re-identified at send| TG
```

*What is new:* everything inside **Privacy boundary** and **New application**. The legacy job system is only read through its exports (no database access). The only things that can leave the machine are (a) masked, minimised payloads to an optional LLM, after a second gateway check, and (b) approved replies to Telegram.

## 3. What is done by AI, by plain code and by a person - and why

| Step | Done by | Why |
|---|---|---|
| Parse messy exports, OCR, split bundles, link job/B/L/container | Plain code | Must be repeatable and auditable; errors are visible as warnings |
| Detect and mask personal data | Plain code (patterns + known-entity dictionary + fuzzy OCR matching) | Must run *before* any model; deterministic and testable (leak test) |
| Cause of hold, evidence strength, timeline, responsible party | Plain code (rule-based scoring over linked evidence) | Graded on accuracy and "do not invent"; rules trace every cause to a source; conflicts are flagged, not resolved by guessing |
| D&D days, amounts, split by cause | Plain code (Decimal) | POL-01 s.2.4: "never estimated by hand or by an assistant"; validated 113/114 against billed charges and carrier invoices |
| Document mismatches | Plain code | SOP-IMP-07 v3 gives exact tolerances (1 % weight, punctuation) |
| Retrieve procedures / cases | Hybrid search (local embeddings + full-text) | Meaning-based search across English/Malay wording |
| Understand a customer message (intent, language) | Rules, optionally an LLM | Free text; the LLM output is schema-validated and only *adds* flags |
| Word the reply / the procedure answer | Optional LLM, otherwise deterministic templates/extracts | Natural wording; the model receives facts only and its output is validated (no new numbers, jobs, promises, PII) |
| Decide and send | **A person** | PDPA, POL-02 s.2.1: every reply is approved by staff; the system cannot send without an approval row |

## 4. Components (repository map)

| Folder | Responsibility |
|---|---|
| `backend/ingestion` | Export parsers, e-mail parser, OCR (orientation, deskew, multi-pass), page classifier, bundle splitter, field extraction, record linker, pipeline |
| `backend/privacy` | Detector, masker, gateway (outbound check), encrypted vault, leak test |
| `backend/services` | Cause taxonomy, evidence rules, investigation, D&D calculator, mismatch detector, tickets, approvals/outbox, notifications, staff chatbot, admin |
| `backend/rag` | Version register checks, section-aware chunking, indexer, hybrid retriever + reranker, citations (signed page links), answer composer |
| `backend/agents` | LangGraph graph, nodes, scoped tools (ownership-checked), guardrails, output schemas |
| `backend/integrations` | LLM client (gateway, retries, circuit breaker, tracing), embeddings, Telegram adapter, SMTP |
| `backend/workers` | Telegram poller, agent queue worker, outbox sender, reminder sender (all restart-safe) |
| `backend/api/v1` | REST API with server-side permission checks and audit |
| `frontend` | Streamlit staff app (role-aware navigation) |
| `tools`, `scripts` | OCR batch, ingestion, index build, evaluation, cost, load test, screenshots; DB init, admin creation |

## 5. Built vs designed only

**Built and tested:** everything in the tables above; 95 automated tests; evaluation harness; leak test; load test.

**Designed only (not built):**
- a production secrets manager and TLS termination (documented in `docs/security.md`);
- a shared rate-limit store (Redis) for multi-instance deployments;
- image *redaction* (blacking out faces/signatures in page renders) - instead, original scans are never sent to any model and ID-card pages are never served;
- automated retention jobs (the retention schedule and the deletion/re-index procedure are documented and the delete/re-ingest path exists, but no scheduler purges data automatically);
- a real Telegram bot run with the student's own account (the adapter supports it via settings; it must be shown by the student).
