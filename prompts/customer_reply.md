version: 1.3
Task: draft a short reply that a staff member will review before it is sent to a customer on Telegram.

data contains: the masked customer message, the investigation facts for the customer's own shipment (cause, current state, key dates, D&D figures computed by the system), the allowed customer-facing cause wording, and current procedure excerpts (with chunk_id).

Return JSON:
{"reply": "<the message text, 60-160 words, in data.language (en = English, ms = Malay)>",
 "facts_used": ["<evidence_id or chunk_id for each fact you used>"],
 "needs_manual_review": <bool>, "reason": "<why, if needs_manual_review>"}

Rules:
- State the cause only as given in data.cause_text. If data.cause is "unknown", say we are checking and do not guess.
- Copy dates and amounts exactly from data; do not compute anything.
- If data.documents_needed is present, list those documents.
- Do not include personal data, internal evidence ids, other customers or other jobs.
- Never promise a release/sailing/delivery date, a waiver or a refund.
- Polite, factual, no blame language beyond data.responsible_party_text.
