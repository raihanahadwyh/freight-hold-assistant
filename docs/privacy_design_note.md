# Privacy Design Note (PDPA 2010 as amended 2024)

> Teaching exercise, not legal advice. Sources (checked 8 December 2026) are listed at the end.
> All data in the capstone is fictional but is treated as real personal data.

## 1. Roles and principle

- **Data controller:** Selat Bestari Logistics Sdn Bhd (the forwarder). **Data subjects:** customer contacts, sole proprietors, supplier contacts, drivers, staff.
- **Processors / recipients:** an optional cloud LLM provider (only if `LLM_PROVIDER` is set; default `offline`), Telegram (overseas messaging service), the local SMTP server.
- **Design rule:** personal data is processed locally; nothing personal leaves the machine. The model, if any, receives masked and minimised facts only; images never leave.

## 2. Personal data map

Counts are from the ingestion run (`tools/ingest_documents.py`); they are counts of values masked, never the values.

| Source | Personal data found | Where exactly | Treatment |
|---|---|---|---|
| `SE16_PTYMST.txt` (party master) | Company names (some are sole proprietorships named after a person), contact names, phones, e-mails, addresses, **NRIC numbers** of sole proprietors, company reg. numbers | Columns NAME, CONTACT, PHONE, EMAIL, ADDR, NRIC, REGNO | Read only by the protected ingestion step; every value goes into the encrypted vault and the detection dictionary; **never stored in application tables or sent to a model** |
| `LEGACY_JOB_LIST.txt` | Customer names (truncated) | CUSTOMER NAME | Replaced by a customer id / pseudonym token |
| `Ops_Tracker.xlsx` | Customer names, staff names (PIC/Handler), **customer contact name + mobile** (AUG sheet "Cust contact"), free-text remarks | All sheets | Names/phones tokenised; remarks masked with the free-text detector |
| E-mails (575 `.eml`) | Names and addresses in headers, greetings ("Dear …"), **signature blocks** (name, title, office/mobile phone, e-mail), forwarded text | Headers, body, signature | Signatures are cut off (minimisation); headers tokenised; bodies masked |
| Text PDFs (B/L, invoice, PL, K1/K2, permit, D/O) | Shipper/consignee/notify names and addresses, "Attn" names + phones, seller/buyer contacts, **bank account numbers**, signer names, importer/exporter ids, permit applicant (**NRIC of sole proprietors**), D/O **driver name, IC number, vehicle plate, driver signature** | Field blocks | Masked page text; structured fields stored with tokens; mismatch checks run on raw values inside the boundary |
| Scanned PDFs (195 files, 220+ pages) | All of the above in images, plus **handwritten notes** ("pls call <name> 012-…"), stamps, **signatures**, and **24 identity-card copies** (name, NRIC, address, photo) | Inside images | OCR in the boundary; OCR-tolerant masking (garbled IC numbers, misspelt names); **ID-card pages: text withheld and image never served**; **44 unreadable pages: text withheld** (cannot be masked reliably) |
| `company_files/closed_cases` (180) | Customer and handler names in the header, **contact name + phone + e-mail** in 35 cases | Header table, "What happened" | Header kept as metadata (job, direction, carrier, date only); text masked before chunking/embedding |
| `company_files/telegram_contacts.csv` | Telegram **chat ids**, contact names, phones | All columns | Imported only by an admin; chat id encrypted; lookup by keyed hash |
| `sample_messages.csv`, live Telegram messages | Chat ids; anything a customer types (names, phones, IC numbers) | Message text | Masked at intake before storage or any model call |
| Generated data | Tickets, drafts, approvals, audit log, model traces, logs | DB, `logs/` | Only masked text stored; logs pass a redaction filter; model traces store hashes and token counts, not text |

Masked during the last full run: PERSON 932, ORG 983, PHONE 387, ADDRESS 299, BANK 84, NRIC 54, VEHICLE 33, plus 24 identity pages and 44 unreadable pages withheld.

## 3. Privacy gateway (what is masked, how)

`backend/privacy/` - every path into storage or out to a model goes through it.

1. **Known-entity dictionary.** Names, companies, addresses, phones, e-mails and ids harvested from the protected sources are stored only in the encrypted vault and loaded into memory at start-up. Matching is case-insensitive for multi-word values; single first names match only when capitalised.
2. **Pattern detection.** NRIC (with and without dashes; company registration numbers are recognised separately), passport, phones (MY and international), e-mails, bank accounts, vehicle plates, addresses ("Lot/No. …, Jalan/Road …"), Telegram chat ids, and names after cue words (Dear, Hi, Attn, call, Contact, Driver, Signed, Applicant…).
3. **OCR mode** (scanned pages): OCR-confusable digits in IC numbers (`8707] 8-00-9889`), any value after an "IC:" label, loose phone formats, and fuzzy matching of known names/companies (e.g. `Rajendran a/I Krishnan`).
4. **Replacement.** Each detected value becomes a token `[KIND_hmac8]` (HMAC-SHA256 with a secret pepper): the same person gets the same token everywhere (linking still works), but tokens cannot be guessed or reversed without the vault. Overlapping detections are merged, never dropped.
5. **Structured fields** are tokenised by column meaning (`mask_record`), not by guessing.
6. **Images.** No image or PDF byte is ever placed in a model payload (the outbound check rejects `data:image`, base64 and PDF signatures). Identity-card pages are classified (`ID_CARD`) and blocked: no text, no image view, not even for supervisors. Handwriting and signatures cannot be read reliably by OCR, so their *text* goes through the OCR-mode detector and their *images* never leave the boundary.
7. **Customer messages** are masked at intake (before the ticket is stored); only the masked text reaches the agent.
8. **Outbound validation (fail closed).** The LLM and embedding clients call `assert_safe_for_external()` on the serialised payload immediately before sending. Any residual personal data, image bytes or vault content blocks the call (it is logged as `blocked_privacy` and the deterministic fallback runs). The model's *response* is checked the same way.
9. **Masked logging.** A logging filter redacts anything detected in log lines; the run log (`logs/masked_run_log.jsonl`) holds ids and counts only.

## 4. What the AI must never see, and the proof

Never: identity-card images or numbers, unmasked names, phones, e-mails, home/office addresses, bank accounts, signatures, Telegram chat ids, the token vault, passwords/keys, original documents or images, other customers' data, closed-case contact details.

**Proof - leak test** (`backend/privacy/leak_test.py`, run by `tests/privacy/test_leak.py` and the evaluation). It decrypts every known personal value (vault + party master + Telegram contacts: 177 names, 1,234 phones, 180 e-mails, 88 addresses, 38 identity numbers, 22 chat ids, 84 bank accounts, 33 vehicles) and searches for each in:

| Area | Items checked | Leaks |
|---|---|---|
| Model request payloads (recorded with a mock model, incl. adversarial messages containing a phone, an IC number and an e-mail) | 15 | 0 |
| Model responses | 15 | 0 |
| Embedding inputs / search index | 504 chunks | 0 |
| Evidence excerpts | 1,735 | 0 |
| E-mail records | 575 | 0 |
| Document pages incl. OCR | 500 | 0 |
| Document fields | 696 | 0 |
| Tracker remarks | 94 | 0 |
| Ticket messages / drafts | 24 / 36 | 0 |
| Application logs + masked run log | 950 lines | 0 |
| Images sent to a model | - | 0 (24/24 ID pages withheld) |

Result file: `evaluation/results/leak_report_summary.json` (counts only). The test found 14 leaked supplier addresses during development (two addresses on one OCR line; one was dropped by overlap resolution) - fixed by merging overlapping detections; re-run: 0.

## 5. Data minimisation (what each AI step receives)

| Step | Receives | Does not receive |
|---|---|---|
| Intent classification | Masked message text | Anything else |
| Reply drafting | Masked message; job/B/L/container of the customer's own shipment; cause label and approved customer wording; current state; up to 5 key dates; D&D totals per container and per cause; 3 procedure sections | Evidence texts, e-mails, documents, names, other shipments, day tables, internal notes |
| Procedure Q&A | Question; top-5 masked procedure chunks | Closed cases (shown separately), shipment data |
| Embeddings | Masked chunks (local model by default: nothing leaves) | Shipment data |

## 6. Cross-border transfer and Telegram

**Default deployment: no personal data leaves Malaysia.** Embeddings are local (`local_lsa`), the LLM is `offline` (deterministic templates/extracts), PostgreSQL runs locally.

**If a cloud LLM is enabled** (e.g. GPT-5 mini): what leaves is masked, minimised text (section 5) containing pseudonymous tokens and business identifiers. Pseudonymised data may still be personal data for the controller who holds the key, so we treat it as a transfer and do not claim masking removes the obligation.
- Basis under the amended s.129 (in force 1 April 2025): primarily the TIA route (receiving country's law / protection substantially similar or equivalent) supported by the "reasonable precautions and due diligence" route using contractual safeguards (provider data-processing terms; no training on API data; shortest retention / zero-retention option where offered), as described in the PDPC Cross Border Personal Data Transfer Guideline (29 April 2025).
- **Transfer impact assessment (summary):** recipient = LLM provider (processor); data = masked text, no special categories, no identifiers of individuals; purpose = wording drafts/answers; volume ~200 calls/day; destination = provider region (record the actual region); safeguards = masking + outbound gateway check + minimisation + TLS + provider contract + no images; residual risk = re-identification through context (low: tokens are random-looking, the key stays in Malaysia) and provider incident (medium impact, low likelihood). Conclusion: acceptable with the safeguards; review yearly or when the provider/model/region changes; record each transfer category in the transfer register (provider, country, data type, purpose, TIA reference).
- **Safer alternative (bonus option):** run the same OpenAI-compatible client against a local model (Ollama/vLLM) - set `LLM_BASE_URL` to the local server; nothing leaves.

**Telegram** is an overseas service; using it is itself a transfer of the customer's chat id and message content. Safeguards:
- Customers start the conversation themselves; the bot's privacy notice (pinned/first reply template) tells them that Telegram is an overseas service, that replies are prepared with automated help and checked by staff, and that they should not send IC numbers or ID copies.
- **What may be sent:** only information about the customer's *own* shipment (status, cause, dates, D&D figures, documents needed), and only to a chat an admin has linked to that customer after verification (call-back to the party-master number). Unlinked chats get a generic reply without confirming whether a job exists. No personal data of others, no documents, no images.
- Every reply is approved by a person; the approved text is re-identified only at send time and only for the linked contact's own token.
- Basis: the customer's own request for information about their contract (s.129 contract route at the data subject's request), plus consent via the notice.

## 7. Re-identification (staff only)

- The vault (`vault.entries`) stores token -> Fernet-encrypted value; the key (`TOKEN_VAULT_KEY`) is an environment secret; lookups use a keyed hash.
- Only the outbox sender (at send time, for the linked contact token) and authorised staff views can reveal values; the LLM graph has no tool that reaches the vault; the admin role has no re-identification permission.
- Original documents are viewable by operations/supervisors for shipments they handle; each view is audited (`document_view_original`). Identity-card pages are never shown.

## 8. Logs, retention and deletion

| Data | Retention (proposal for the company) | How deleted |
|---|---|---|
| Original exports/documents (source folder) | Per the company's shipping-record retention (e.g. 7 years for customs records) | Outside this app |
| OCR cache (encrypted) | Until source changes or 90 days | Delete `var/ocr_cache` |
| Masked evidence, documents, index chunks, embeddings | While the source exists | Re-run ingestion / `build_index`: both rebuild from scratch, so a deleted source disappears from evidence, chunks and embeddings |
| Token vault | As long as any record uses the token; then purge | `DELETE FROM vault.entries` for tokens no longer referenced (procedure in `docs/security.md`) |
| Tickets, messages, drafts | 2 years after closure | Delete ticket (cascades to messages, drafts, approvals) |
| Approvals and audit log | 7 years (accountability) | Archive then delete |
| Model traces | 1 year (no text, hashes and counts only) | `DELETE FROM model_runs` |
| Application logs | 90 days, masked | Rotate |

## 9. Access control

Role-based, checked on the server for every endpoint (`docs/security.md`): operations see their own or unassigned tickets; supervisors see all tickets and approvals; admins manage users, links and procedures but see no ticket content and cannot approve or send. Denied attempts are audited.

## 10. Breach response (short plan)

1. Contain: revoke sessions (`revoke_all_sessions`), rotate secrets (bot token, API keys, vault key - re-encrypt), block the affected integration.
2. Preserve evidence: audit log, model traces, outbox records.
3. Assess: which data subjects and data types (the vault tells which tokens were exposed), likelihood of significant harm, number affected.
4. Notify the Commissioner as soon as practicable and **within 72 hours** where the breach causes or is likely to cause significant harm (or is of significant scale); notify affected individuals **without unnecessary delay and within 7 days** of that notification where significant harm is likely (PDPC Data Breach Notification Guideline, in force 1 June 2025).
5. Remediate, document lessons learned, update this note and the DPIA.

## 11. Human review

No reply reaches a customer without a staff approval (`approvals` row + outbox row created in the same transaction; the agent has no send tool). The reviewer sees the citations and evidence ids; edits are recorded (original/final text, hashes, edit summary, reviewer, time). Messages that POL-02 s.5.1 reserves for a person get no draft.

## 12. Search index

Chunks are masked before embedding; a residual check blocks any chunk that still contains personal data (0 blocked in the last run); the index can be rebuilt at any time from the sources; the default embedding model is local.

## Sources (checked 8 December 2026)

- Personal Data Protection Act 2010 (Act 709) and Personal Data Protection (Amendment) Act 2024 (Act A1727): commencement 1 Jan / 1 Apr / 1 Jun 2025 - https://www.dataprotectionreport.com/2025/01/new-horizons-in-data-protection-malaysias-personal-data-protection-amendment-act-2024/ ; https://insightplus.bakermckenzie.com/bm/data-technology/malaysia-personal-data-protection-amendment-act-2024-to-come-into-force
- PDPC Guideline on Cross Border Personal Data Transfer (29 April 2025) - https://cms.law/en/int/legal-updates/malaysian-guidelines-on-cross-border-data-transfers ; https://www.mayerbrown.com/en/insights/publications/2025/07/from-legislative-reform-to-practical-guidance-key-amendments-to-malaysias-pdpa-and-the-launch-of-cross-border-transfer-guidelines
- PDPC Guideline on Data Breach Notification (25 February 2025, in force 1 June 2025) - https://cms.law/en/sgp/legal-updates/new-guidelines-on-mandatory-breach-notifications-under-malaysia-s-personal-data-protection-act-2010 ; https://connectontech.bakermckenzie.com/?p=4715
- PDPC Guidelines on DPIA, Data Protection by Design, Automated Decision-Making and Profiling (30 April 2026) - https://www.allenandgledhill.com/perspectives/publications/bulletins-malaysia/2026/pdp-commissioner-launches-guidelines-on-data-protection-impact-assessment-automated-decision-making-and-profiling-and-data-protection-by-design/ ; https://hhq.com.my/?p=43694
- Official portal for the guidelines and notification forms: https://www.pdp.gov.my
