# REST API (v1)

Base URL `http://127.0.0.1:8000/api/v1`; interactive docs at `http://127.0.0.1:8000/docs` (disabled when `APP_ENV=production`). Authenticate with `POST /auth/login`, then send `Authorization: Bearer <token>`. Every endpoint checks the permission shown; tickets you may not see return 404.

| Method | Endpoint | Permission | Purpose |
|---|---|---|---|
| POST | `/auth/login` | - (rate limited) | Staff login; returns token, user, pending-review count |
| POST | `/auth/logout` | signed in | Revoke session |
| GET | `/auth/me` | signed in | Profile + pending reviews |
| GET | `/dashboard/summary` | dashboard.view | Counts, pending list, supervisor metrics (response times, common causes) |
| GET | `/dashboard/pending-reviews`, `/dashboard/overdue` | drafts.view | Lists |
| GET | `/shipments/search?q=` | shipments.view | Job / B/L / container (any format) |
| GET | `/shipments/{id}` | shipments.view | Shipment + containers |
| POST | `/shipments/investigate` | shipments.investigate | Cause, strength, timeline, evidence, holds, mismatches, D&D, documents |
| GET | `/shipments/{id}/evidence` | shipments.view | Evidence records |
| POST | `/shipments/dd-calculate` | shipments.investigate | D&D calculation (stored in `dd_calculations`) |
| GET | `/shipments/{id}/mismatches` | shipments.view | Document comparisons |
| GET | `/documents/{doc_id}` | documents.view_masked | Metadata + masked fields |
| GET | `/documents/{doc_id}/pages/{n}/text` | documents.view_masked | Masked page text |
| GET | `/documents/{doc_id}/pages/{n}` | signed link or session | Procedure page image; closed case masked page; shipment original (ops/supervisor, audited; never ID cards) |
| POST | `/documents/ingest` | ingestion.run (admin) | Queue re-ingestion (202) |
| POST | `/rag/query` | rag.query | Cited procedure answer + similar cases |
| GET | `/tickets?status=` | tickets.view_* | Tickets you may see |
| GET | `/tickets/{id}` | drafts.view | Messages, drafts (citations, evidence, trace), approvals, deliveries |
| POST | `/tickets/{id}/draft` | drafts.generate | Re-queue the agent (202) |
| POST | `/tickets/{id}/approve` | drafts.approve | `{draft_id, final_text?, note, confirm_send: true}`; 409 on wrong state / duplicate |
| POST | `/tickets/{id}/reject` | drafts.reject | `{draft_id, reason}` |
| POST | `/tickets/{id}/manual-reply` | tickets.manual_reply | Staff-written reply (also needs `confirm_send`) |
| POST | `/tickets/{id}/close` | tickets.close | SENT -> CLOSED |
| POST | `/tickets/{id}/reassign` | tickets.reassign (supervisor) | `{user_id}` |
| POST | `/telegram/webhook` | secret header | Telegram updates (idempotent on `update_id`) |
| GET | `/telegram/health` | dashboard.view | `getMe` check |
| GET | `/notifications/pending`, `/notifications/history` | notifications.view | Reminder e-mails |
| POST | `/staff-chat/query` | staff_chat.use | Read-only chatbot |
| GET/POST/PATCH | `/admin/users[/{id}]` | users.manage | Users and roles |
| GET/POST/DELETE | `/admin/telegram-links[/{id}]` | telegram.link | Verified chat links |
| GET/POST | `/admin/procedures` | procedures.manage | Register; upload a new version (re-index) |
| GET | `/staff` | tickets.reassign | Staff list for reassignment |
| GET | `/audit?action=` | audit.view_* | Audit search (scoped by role) |
| GET | `/health` (root) | - | DB / model / embedding status |

Status codes: 200, 201, 202, 400, 401, 403, 404 (not found or not disclosed), 409 (state conflict / duplicate), 413, 422 (validation), 429 (rate limit), 500 (generic, with request id), 503.

Example: `POST /shipments/investigate {"identifier": "TZWU 154977 5"}` ->
`{"status":"completed","shipment_reference":"IM260097","likely_cause":"document_mismatch","evidence_strength":"confirmed","current_state":{"code":"in_port_held",...},"timeline":[...],"evidence":[...],"mismatches":[{"field":"consignee","status":"confirmed","value_a":"[ORG_…]","value_b":"[ORG_…]"}...],"dd":{"total_amount":"0.00","has_estimate":true,...},"requires_human_review":true}`
