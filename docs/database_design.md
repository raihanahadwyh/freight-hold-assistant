# Database design (PostgreSQL 16 + pgvector)

Schema is created by Alembic (`alembic upgrade head`, migration `0001_initial_schema`) or `scripts/init_db.py` for development. The token vault is in a separate schema (`vault`).

```mermaid
erDiagram
    USERS ||--o{ USER_SESSIONS : has
    CUSTOMERS ||--o{ TELEGRAM_LINKS : "verified chats"
    CUSTOMERS ||--o{ SHIPMENTS : owns
    SHIPMENTS ||--o{ CONTAINERS : contains
    SHIPMENTS ||--o{ CHARGES : billed
    SHIPMENTS ||--o{ CUSTOMS_DECLARATIONS : declared
    SHIPMENTS ||--o{ PERMITS : needs
    SHIPMENTS ||--o{ TRACKER_REMARKS : remarks
    SHIPMENTS ||--o{ EVIDENCE : "supported by"
    SHIPMENTS ||--o{ DOCUMENTS : linked
    SHIPMENTS ||--o{ DOCUMENT_MISMATCHES : compared
    SHIPMENTS ||--o{ DD_CALCULATIONS : calculated
    DOCUMENTS ||--o{ DOCUMENT_PAGES : pages
    DOCUMENTS ||--o{ RAG_CHUNKS : "indexed (procedures/cases)"
    TICKETS ||--o{ TICKET_MESSAGES : contains
    TICKETS ||--o{ REPLY_DRAFTS : proposes
    TICKETS ||--o{ APPROVALS : reviewed
    APPROVALS ||--|| OUTBOX_MESSAGES : "creates send job"
    TICKETS ||--o{ NOTIFICATIONS : reminders
    USERS ||--o{ APPROVALS : performs
    USERS ||--o{ AUDIT_LOGS : generates
```

| Table | Key columns / constraints | Personal data? |
|---|---|---|
| `users`, `user_sessions` | role check constraint; session token stored as hash | staff name, work e-mail |
| `customers` | `party_id` unique; `customer_token` (pseudonym) | no (names in vault) |
| `telegram_links` | `chat_id_hash` unique (keyed hash), `chat_id_enc` (encrypted), `chat_token` | encrypted only |
| `shipments`, `containers`, `charges`, `customs_declarations`, `permits` | business data; amounts `NUMERIC(14,2)` | no |
| `tracker_remarks`, `emails`, `evidence`, `documents`, `document_pages`, `document_mismatches` | masked text only; evidence has source ref, page, field, verification, link method, source hash | masked |
| `rag_chunks` | `embedding vector(256)`, GIN full-text index, collection, version, section, page, clauses | masked |
| `procedure_versions` | register incl. superseded date, needs_review | no |
| `tickets` | `telegram_update_id` **unique** (idempotent intake); status; assignment; pending_since | tokens only |
| `reply_drafts` | unique (ticket, version); citations, evidence ids, trace, prompt version | masked |
| `approvals` | reviewer, decision, original/final text + hashes, edit summary, time | reviewed reply text |
| `outbox_messages` | `idempotency_key` **unique**; status PENDING/SENDING/SENT/UNKNOWN/DEAD | masked text; chat via token |
| `notifications` | `idempotency_key` **unique** (`reminder:ticket:draft:user`) | no |
| `task_queue` | `idempotency_key` unique; SKIP LOCKED claiming | no |
| `audit_logs`, `model_runs` | metadata redacted; payload hash, tokens, prompt version | no |
| `vault.entries` | token PK, `value_hmac` unique, Fernet ciphertext | **encrypted** |
