# Data Protection Impact Assessment (short form)

Structure follows the PDPC DPIA Guideline (30 April 2026): describe the processing, assess necessity and proportionality, identify risks with a 3 x 3 likelihood x impact matrix (score 1-9), mitigate, record residual risk and sign-off. Teaching exercise, not legal advice.

## 1. Processing description

| Item | Description |
|---|---|
| Purpose | Explain shipment holds/delays and D&D charges to customers and staff; answer procedure questions |
| Data subjects | Customer contacts and sole proprietors, supplier contacts, drivers, staff |
| Personal data | Names, phones, e-mails, addresses, NRIC numbers (sole proprietors, drivers), bank accounts, vehicle plates, signatures, ID-card copies, Telegram chat ids, message content |
| Sources | Legacy exports, ops tracker, e-mails, shipment documents (incl. scans), closed cases, Telegram |
| Recipients | Staff (by role); optional LLM provider (masked text only); Telegram (approved replies to the linked customer) |
| Automated decisions | None with legal or similar effect: the system proposes; a person decides and sends (PDPC ADMP guideline: human in the loop) |
| Why a DPIA | New technology (AI), large volume of documents incl. identity documents, possible cross-border transfer, customer-facing messaging |

## 2. Necessity and proportionality

- The business need (faster, consistent, evidence-based answers) cannot be met without reading shipment records, which contain personal data.
- Minimisation: signatures cut from e-mails; ID-card text withheld; low-quality OCR withheld; the model receives facts, not documents; local embeddings; offline mode by default.
- Data subjects' rights: access/correction handled through the existing customer-service channel; tokens can be revealed for a specific person by authorised staff to answer an access request.

## 3. Risk register (L = likelihood 1-3, I = impact 1-3, score = L x I)

| # | Risk | L | I | Score | Mitigation | Residual |
|---|---|---|---|---|---|---|
| R1 | Personal data (incl. NRIC/ID images) sent to a cloud model | 2 | 3 | 6 | Masking + OCR mode + outbound fail-closed check + no images + leak test (0 leaks) + offline default | 1 x 3 = 3 |
| R2 | Shipment details sent to the wrong/unverified Telegram chat | 2 | 3 | 6 | Admin-verified links; ownership check inside tools; identical "not found" reply; outbox refuses unlinked chats with shipment data; human approval | 1 x 3 = 3 |
| R3 | AI states a wrong/invented cause or number | 2 | 2 | 4 | Deterministic cause engine and D&D; draft validation (no new numbers/jobs/promises); evidence strength; manual hand-over; human review | 1 x 2 = 2 |
| R4 | Prompt injection via message/e-mail/document makes the system act | 2 | 3 | 6 | Untrusted-data wrapping; detection -> manual; no send/SQL/file/vault tools; server-side permissions | 1 x 2 = 2 |
| R5 | Unauthorised staff access / admin sees customer data | 2 | 2 | 4 | RBAC on server; admin sees counts only; audit of every view/denial; session expiry; lockout | 1 x 2 = 2 |
| R6 | Vault key or bot token leaked | 1 | 3 | 3 | Secrets only in `.env`/secret manager; never logged; `.gitignore`; rotation in breach plan | 1 x 3 = 3 |
| R7 | Re-identification from masked text (context) | 2 | 2 | 4 | Minimised payloads; tokens unguessable; no names of others; provider contract | 1 x 2 = 2 |
| R8 | Over-retention of messages and traces | 2 | 1 | 2 | Retention schedule; traces hold no text | 1 x 1 = 1 |
| R9 | OCR misreads lead to wrong mismatch/link | 3 | 1 | 3 | OCR results downgraded to "possible"; low-confidence pages withheld and flagged for manual review | 2 x 1 = 2 |
| R10 | Closed-case bad practice copied into answers | 2 | 2 | 4 | Cases labelled history; quality flags (bad practice / incomplete); never used as rules or evidence | 1 x 2 = 2 |

## 4. Conclusion and sign-off

Residual risks are low to medium and acceptable with the controls built. Before enabling a cloud LLM in production: sign the provider's data-processing terms, record the region in the transfer register, and re-run the leak test with the live provider (`python -m tools.run_evaluation`). Review this DPIA when the model, provider, data sources or purposes change, and at least yearly.

| Role | Name | Date |
|---|---|---|
| Prepared by (student) | _your name_ | |
| Reviewed by (DPO / supervisor) | | |
