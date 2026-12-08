# Improvement plan

> This is the student's own discussion; the points below are a starting draft to adapt.

## 1. Weak or missing in the prototype
- **Rules are tuned to this dataset's wording.** E-mail templates here are regular; real e-mails vary. Next: keep the deterministic rules as the backbone but add an LLM classifier for unmatched texts (output validated against the same cause list), measured on a larger labelled set.
- **OCR on very poor scans** (38 low-confidence files) is not solved; those pages are withheld. Next: rescan at source, or use a local document-AI model.
- **Image redaction** is not built (we avoid sending images instead). Next: face/signature detection and blacked-out renders so originals need not be opened at all.
- **Small evaluation sets**, some labels drafted with AI help, some fixes made after seeing failures. Next: 200+ labelled jobs from real history, labelled by two staff independently.
- **Live LLM not measured** in this build; token figures are estimated. Next: run with a key (or a local model) and compare quality and cost.
- **Operational hardening:** shared rate-limit store, TLS, secrets manager, automated retention jobs, monitoring dashboards.

## 2. Changes to the company's way of working (so causes are recorded properly in the first place)
| Change | Why | Who |
|---|---|---|
| A mandatory **reason code** when the job status changes (HLD/QRY/REL), from the same cause list the tool uses | The legacy system knows *that* a job is held, never *why* | Operations manager + IT (small change in the job system) |
| Structured **customs query / permit records** (date raised, type, date answered, date released) instead of forwarding SMK e-mails | Holds can then be measured exactly, D&D split without guessing | Customs desk |
| **Job number in every e-mail subject**, one job per thread | Removes mis-linked e-mails (several found) | All staff, carriers via booking instructions |
| Replace the free-text tracker remark with a dropdown + optional note; retire "pending / pls chase" | Vague remarks are useless as evidence | Operations |
| Carriers send D&D invoices and notices as structured data (EDI/CSV) | Automatic invoice checking | Finance + carriers |
| **Less personal data**: no ID-card copies in job folders (record that the ID was checked, not the copy); no driver IC numbers on D/Os kept in shared folders; no phone numbers in tracker | Minimisation; lowers breach impact | DPO, operations, hauliers |
| Customer onboarding: verify and register the Telegram chat when the account is opened | Faster, safer linking | Sales / admin |

## 3. Plan: order, effort, cost, risks
| Phase | What | Why first | Effort | Cost (indicative) | Who has to change | Risks |
|---|---|---|---|---|---|---|
| 1 (month 1-2) | Reason codes + job number in subjects + tracker dropdown | Cheapest, improves data quality for everything else | 2-4 weeks IT, 1 day training | Low (internal) | Ops staff, IT | Staff ignore codes -> make the field mandatory, review weekly |
| 1 | Pilot the tool in **offline** mode for one team, measure time saved | No cross-border question, real feedback | 4 weeks | Server only | Ops executives | Over-trust -> keep mandatory approval, show evidence strength |
| 2 (month 3-4) | Structured customs/permit log; stop storing ID copies | Better evidence, lower risk | 4-6 weeks | Low | Customs desk, DPO | Process change fatigue |
| 2 | Decide on the model: local model vs cloud with TIA/contract | Only after the pilot shows value | 2 weeks | RM 30-100/month cloud; or a GPU server | Management, DPO | Provider terms change; re-run leak test on every change |
| 3 (month 5-6) | Real Telegram bot for all customers, customer privacy notice, monitoring | Needs the above to be stable | 3-4 weeks | Low | Sales, customers | Unverified chats -> keep admin verification |
| 3 | Carrier structured data feeds | Depends on carriers | Months | Negotiation | Carriers | Not all carriers agree |
