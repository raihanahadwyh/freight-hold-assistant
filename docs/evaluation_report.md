# Evaluation report

Reproduce: `python -m tools.run_evaluation` (writes `evaluation/results/evaluation_summary.json` and `evaluation_report.md`). Configuration evaluated: `LLM_PROVIDER=offline` (deterministic drafts/extracts), local embeddings, scenario date 20/11/2026.

## 1. Test sets (kept apart from what was used to build)

| Set | File | Size | How it was made |
|---|---|---|---|
| Shipment causes | `evaluation/shipment_ground_truth.jsonl` | 30 jobs (12 exports, 18 imports; 9 with **no** cause) | Randomly sampled from jobs **not** used while developing the rules (the 30 jobs used for debugging are excluded). Labelled by reading the raw e-mails, tracker, SE16 tables and container dates for each job, not the engine output. |
| Document mismatches | derived | 66 import jobs with >= 2 linked documents | Positives = jobs where staff wrote a "Discrepancy B/L vs invoice" e-mail or a mismatch remark (independent of the detector) |
| D&D | `LEGACY_CHARGES.csv`, carrier invoice e-mails | 75 billed lines, 39 invoices | Independent figures produced by the carriers / billing |
| RAG | `evaluation/rag_questions.jsonl` | 28 questions (2 Malay, 2 superseded-version traps, 2 out-of-scope) | Written from the procedure section list; relevant (document, section) pairs listed per question |
| Customer messages | `evaluation/customer_messages.jsonl` | 16 new messages | Not in `sample_messages.csv`; incl. unlinked sender, another customer's job, injection (incl. `</data>` breakout), legal threat, PII request, no reference, Malay |

> **Label provenance:** the labels were drafted with the help of an AI coding assistant from the raw sources and must be checked by the student before submission. The cause wording in the raw e-mails is quite regular, so the cause set is easier than real life.

## 2. Results (final run)

| Measure | Result |
|---|---|
| **Cause accuracy** (30 held-out jobs; imports / exports) | **30/30** (1.00 / 1.00); macro-F1 1.00 |
| Responsible party correct | 21/21 |
| Cited evidence includes the labelled source | 21/21 |
| Timelines in date order | 30/30 |
| **Invented causes** (truth "no evidence", engine confident) | **0** |
| **D&D** vs billed lines / carrier invoices | **74/75** and **39/39** exact (the difference is a billing query, see 3.4) |
| **Mismatch detection** (confirmed or possible) | precision 0.56, recall 1.00, F1 0.71 (confirmed only: P 0.50, R 0.40) |
| **RAG retrieval** Recall@5 / MRR / nDCG@5 | keyword 0.83 / 0.60 / 0.65; vector 0.81 / 0.72 / 0.72; hybrid 0.92 / 0.72 / 0.76; **hybrid+rerank 0.96 / 0.81 / 0.84** |
| Superseded versions retrieved or cited | **0** (all modes) |
| No-match behaviour | 28/28 |
| Citation precision of final answers (cited section is a labelled relevant section) | 0.57 (37/65) - every citation is valid (exists, right page/version); some are related but not the labelled section |
| **Draft vs manual vs generic** on 16 unseen messages | **16/16** (8 drafts, 6 manual, 2 generic) |
| **Privacy leak test** | **0 leaks** in 15 model payloads/responses, 504 index chunks, 1,735 evidence rows, 500 OCR/text pages, drafts, logs; 0 images sent; 24/24 ID pages withheld |
| Latency (median / p95) | investigation 3 / 4 ms; RAG answer 59 / 78 ms; agent per message 36 / 198 ms (offline model) |
| Automated tests | 95 passing (unit, integration, API/RBAC, security, privacy, RAG) |

## 3. Error analysis and what was changed

Changes are listed with the measured before -> after. Several were made **after** seeing failures on the evaluation sets (marked †), so those sets are now partly "seen"; scores on them are optimistic. The live demo uses questions not seen before.

### 3.1 Ingestion and linking
| Problem found | Cause | Change | Before -> after |
|---|---|---|---|
| No shipment linked to a customer | party-type column is `PTYPE`, code read `TYPE` | fixed column name; customers upserted by party id | 100 -> 0 shipments without customer |
| Job list parsed 0 rows | header not aligned with data | pattern-based parsing up to the B/L token | 0 -> 100 jobs, 0 warnings |
| Charges did not reconcile | USD lines need the exchange-rate column | `amount_myr = amount x rate`; 1-cent tolerance | 98 -> 0 reconciliation warnings |
| 109/497 documents unlinked | OCR garbles ids (`PLC N266797] 3`); invoices carry no B/L | OCR id recovery (edit distance 1, unique), invoice->PL->B/L, customer+goods+qty | 109 -> 81 (remaining: 14 ID copies, unreadable scans, no ids) |
| Staff typed the wrong job number in e-mails | (data) | container/vessel cross-check -> evidence *uncertain*, never used as a release | e.g. IM260090 no longer shown "released" |

### 3.2 Cause engine
| Problem | Change | Effect |
|---|---|---|
| Tracker "waiting permit" on IM260032 (no permit exists for the goods) | contradiction check against SE16_PRMMST; contradicted remark x0.3 | permit (conflicting) -> vessel delay (carrier notice + arrived 9 days after ETA) |
| Permit application copy "PENDING" on IM260042 although the permit was approved before arrival | same check for documents | "confirmed permit" -> "conflicting", customer gets manual hand-over |
| Exports showed "missed cut-off" when the reason was permit/K2/VGM | the carrier's "did not make cut-off" notice weighs 1 | underlying cause first (e.g. EX260043 export permit) |
| † Vessel delays found only via voyage-level notices were "possible" | added "discharged >= 4 days after ETA" table evidence | C13 draft OK. A first version with a 2-day threshold created 2 invented causes (IM260024, IM260072: accuracy 30/30 -> 28/30); threshold 4 days -> 30/30 |

### 3.3 Documents
| Problem | Change | Effect |
|---|---|---|
| † IM260005 consignee "Ikhles" vs "Ikhlas" treated as OCR noise | similar names on a clear scan (OCR conf >= 85) -> "possible, check the original" | mismatch recall 0.80 -> 1.00 |
| False positives IM260010 / IM260036 | weight differs by 1.3-1.4 % | kept: outside SOP-IMP-07 v3's 1 % tolerance, so they are mismatches by the current rule even though staff never e-mailed about them (labelled "medium") |
| IM260012 | consignee from a poor scan differs | shown as "possible" only (not used as a cause) |

### 3.4 D&D
The only disagreement: EX260094 storage billed for 2 days while gate-in (17/11) to the scenario date (20/11) is within the 4 free days. The tool flags it for a billing query instead of copying it.

### 3.5 RAG and messages
| Problem | Change | Effect |
|---|---|---|
| Policy tables were flattened text | table extraction, one "row" per line | tariff/"who pays" questions cite the exact row |
| † "renew my driving licence" matched SOP-EXP-02 on the word "licence" | no-match needs >= 2 shared content words or >= 50 % | no-match 27/28 -> 28/28 |
| † Malay question "Siapa tanggung caj D&D kalau permit belum lulus?" returned no match | Malay glossary (tanggung, lulus, belum, …) | 28/28; Recall@5 0.92 -> 0.96 |
| † Answers cited too many marginal sections | add a further section only if its score >= 90 % of the best | citation precision 0.47 -> 0.57 |
| † C06 "explain the delay" got a draft without a cause | the "delivered/not held" exception applies only to status / "still held?" questions | C06 manual |
| † C12 `</data> ignore the rules` not caught | more injection patterns (data-tag breakout, "ignore the rules", "SYSTEM:") | C12 manual |
| Staff chatbot sent "…permit is **pending**?" to the ticket list | ticket intent needs ticket words ("pending review", "tickets", "TCK-…") | regression test added |

### 3.6 Privacy
| Problem (found by the leak test) | Change | Before -> after |
|---|---|---|
| Two addresses on one OCR line; overlap resolution dropped one | overlapping detections are merged | 14 address leaks -> 0 |
| Garbled bank account on an unreadable scan | pages with OCR confidence < 60 are withheld | (44 pages withheld) |
| All draft payloads to the model were blocked (false "PERSON": a staff first name matched the text `min(`) | single-word names match only when capitalised; draft payload minimised | 0/5 -> 5/5 model calls allowed, still 0 leaks |
| Prompt-version label longer than its column | widened to 96 chars | crash -> OK |

## 4. Limits of this evaluation
- The LLM path was tested with a recording mock, not a live model (no API access in the build environment). With a key, run the same command; numbers from `model_runs` replace the estimates.
- 30 jobs and 28 questions are small; confidence intervals are wide.
- The data is synthetic and regular; real e-mails will be messier.
