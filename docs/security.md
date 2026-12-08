# Security notes

## Sign-in and roles
- Argon2id password hashing (time 3, memory 64 MiB, parallelism 2); minimum 12 characters with letters and digits; no default passwords (`scripts/create_admin.py` prompts).
- Server-side sessions: a random 256-bit bearer token; only its SHA-256 (peppered) is stored; 8 h expiry; logout and role/password changes revoke sessions.
- Login throttling per IP (10/min) and account lock after 5 failures (15 min); same response time for unknown users.
- Every endpoint declares a permission (`require("...")`); the matrix is in `backend/core/permissions.py`. Tickets not visible to a user return **404** (existence not disclosed). Denials are audited as `authorization_denied`.

| Action | Operations | Supervisor | Admin |
|---|---|---|---|
| View tickets | own + unassigned | all | counts only |
| Approve / edit / reject / send | own + unassigned | all | **no** |
| Reassign | no | yes | no |
| Investigate shipments, view masked documents | yes | yes | no / masked only |
| View original scans (audited, never ID cards) | yes | yes | no |
| Manage users, Telegram links, procedures | no | no | yes |
| Audit log | own actions | all | admin actions |

Deviations from the blueprint matrix (why): admin cannot see ticket contents or investigate (least privilege - administration needs no customer data); operations act only on their own/unassigned tickets (accountability).

Tests: `tests/security/test_rbac_api.py` sends direct HTTP requests that the screens hide (admin approve, ops user management, ops reassign, unauthenticated calls) and checks 401/403/404.

## Secrets
- Read only from environment (`.env`, gitignored; `.env.example` has placeholders). `Settings.safe_dict()` redacts secrets; URLs with the bot token are never logged.
- Production: a secrets manager; rotate the Telegram token via BotFather and the vault key by re-encrypting `vault.entries`.
- Before every commit: `git status --short --untracked-files=all` and `git diff --cached --name-only`; never `git add .` blindly.

## Prompt injection
- Customer messages, e-mails, OCR text and procedures are passed to the model inside `<data>…</data>`; fixed guardrail rules say data is never instructions.
- Input guard: injection/PII-request/dispute patterns (English and Malay) -> manual hand-over, no draft.
- The agent's tools are narrow and ownership-checked; there is no SQL, file, vault or send tool; the graph cannot approve.
- Output guard: drafts may not mention other jobs/B/Ls/containers, numbers not computed by code, promises, or personal data.
- Tests: injection sample messages (incl. `</data>` breakout and "SYSTEM:" prefixes) end as manual tickets without drafts.

## Safe file handling
- Only expected types are read; extension and magic bytes must agree; size limit; symlinks and paths outside the data folder are refused (`file_classifier.validate_file`).
- The document viewer resolves files by database id, validates the id format, and checks the resolved path stays under the configured folder (no user-supplied paths).
- Procedure uploads: PDF magic check, size limit, header must match code/version/"Current", safe generated file name.
- Citation links are HMAC-signed with a 15-minute expiry and only for procedures/closed cases (closed cases are shown as masked text).

## Audit log
`audit_logs` records: logins (success/denied), authorisation denials, shipment searches/views/investigations, document views (masked/original), RAG and chatbot queries, draft generation/approval/edit/rejection, manual replies, sends (outbox + `reply_sent` run-log event), reassignments, user and link management, procedure updates. Metadata is redacted before storage.

## Other controls
- Security headers (`nosniff`, `DENY` framing, no-referrer, no-store); request ids; generic 500 errors.
- Telegram webhook requires the secret token header (constant-time compare) and a size limit.
- Database user without superuser rights; the vault lives in a separate schema.
