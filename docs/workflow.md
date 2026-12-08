# Data linking, business rules and assumptions

## 1. How the sources are linked

Linking hierarchy (first match wins; every link stores its method and confidence):

| Level | Key | Used for | Confidence |
|---|---|---|---|
| 1 | Exact job number (`IM26xxxx`, `EX26xxxx`, case-insensitive) | e-mails, tracker, notices, file names | high |
| 2 | Exact B/L number | e-mails, B/L, K1/K2, D/O, packing list | high |
| 3 | Validated container number (ISO 6346 check digit; spacing/dashes/case normalised) | e-mails, tracker, documents | high (medium if the container was used by several jobs; then the date window decides) |
| 3b | OCR-recovered B/L or container (edit distance <= 1 to exactly **one** known id) | scanned documents | medium |
| 4 | Customer + goods description + quantity from the job's "shipment advice" e-mail | invoices / packing lists / permits without ids | medium |
| 4b | Vessel + voyage (+ customer name in the subject) | pre-alerts, vessel delay notices | medium / low |
| 4c | Terminal + date window | yard congestion advisories | low (evidence marked *uncertain*) |
| - | Invoice number via the packing list that carries both invoice ref and B/L | invoices | high |
| 5 | Nothing unique | -> **unlinked, manual review** (81 of 497 documents: ID copies, unreadable scans, no identifiers) |

Conflicts are flagged, not forced: if a message cites job X but its container or vessel belongs to job Y, the evidence is stored for X as *uncertain* with a link warning shown on the investigation screen (e.g. staff typing the wrong job number in a "Released" e-mail). Uncertain evidence never counts as a release/resolution.

## 2. Cause determination (deterministic)

1. Every e-mail, tracker remark, table row and document becomes a dated **evidence** record (`backend/services/evidence_rules.py`). Rules classify each text as *cause*, *resolution*, *info* or *vague*. Vague remarks ("pending", "delay - pls chase", "status?") are shown but never used as a cause.
2. Each cause is scored: source weight (e-mail / table 3, document 2.5, tracker 2) x link factor (job/B/L/container 1.0 ... terminal window 0.4) x verification (uncertain 0.6; customer's own claim 0.5). The carrier's "did not make cut-off" notice reports a consequence, so it weighs 1.
3. Contradiction checks lower a cause and add a *conflict*: e.g. a "permit pending" remark/application copy when SE16_PRMMST shows the permit approved **before** arrival, or no permit at all.
4. The highest-scoring cause wins; an unresolved cause on an open job wins over resolved ones. Strength: **confirmed** (direct verified source, or several source types), **strongly supported**, **possible** (weak links only), **conflicting**, **unknown** (no cause evidence -> "not enough evidence").
5. Each cause maps to a responsible party and procedure (`backend/services/causes.py`), from POL-01 v2 s.3 and the SOPs.

## 3. D&D interpretation (documented assumptions, validated)

| Question | Interpretation | Source / validation |
|---|---|---|
| Free time combined or separate? | Import: combined D&D; export: empty detention | TAR-01 v3 s.1.2-1.3; REF tariff columns |
| Is the first day included? | Elapsed days = end date - start date; chargeable = elapsed - free | Matches all 39 carrier invoice e-mails (e.g. 17/06 -> 28/06, free 5 = 6 days) |
| Weekends / public holidays | Count (calendar days) | No exclusion in TAR-01; invoices agree |
| Carrier / terminal dependence | Free days and rates by carrier; tariff valid on the start date | REF file `valid_from` |
| Partial days | None: whole dates only | Data has dates only |
| Tiers | First `tier_days` chargeable days at tier-1 rate, then "thereafter" rate, per container, by size | TAR-01 v3 s.3.1 |
| Demurrage vs detention | Import: one combined charge (DEM line); export: DET (pick-up to gate-in) + STO (rolled boxes: gate-in to sailing after 4 free days) | TAR-01 v3 s.4; LEGACY_CHARGES codes |
| Several containers | Calculated per container, summed | TAR-01 v3 s.3.1 |
| Missing critical date | No start -> not calculated (shown as missing); no end on an open job -> accrues to the scenario date (20/11/2026), labelled estimate | Blueprint s.8.5 |
| Split by cause | POL-01 v2 s.2.2-2.3: days caused = min(chargeable days, hold days); amount = total x days / chargeable; holds applied in date order, never exceeding chargeable days; remaining days "no documented cause" | POL-01 v2 |
| Hold period | From the first dated cause evidence (not before discharge) to the first verified resolution (customs approval, D/O release, permit approval, gate-out, earliest pickup / warehouse date / next sailing given in the message) | Documented in `shipment_service._holds` |

Result: 74/75 billed DEM/DET/STO lines and 39/39 carrier invoice e-mails reproduced exactly. The one difference (EX260094 storage billed for 2 days before the 4 free days had elapsed) is flagged as a billing query.

## 4. Other assumptions

- "Today" is 20 November 2026 (`SCENARIO_TODAY`), never the computer clock.
- Job, B/L, container, declaration and permit numbers are business identifiers, not personal data; they are not masked. Company names of customers *are* masked (several are sole proprietorships named after a person).
- Closed cases are history only. Cases flagged with "do not repeat"/"data incident" are labelled *bad practice*; "TBC"/"Outcome not recorded" are labelled *incomplete*.
- A procedure is authoritative only if the register says Current, it is the only current version, and the PDF header agrees.
- Messages that need a person (POL-02 s.5.1): money complaints/legal threats, personal-data requests, unclear references, instructions to the system. These get no draft.
- "Why is X still held?" for a job whose records show delivery can be answered from verified movement records without stating a cause.
- The tracker remark is the weakest source: staff free text, undated.
