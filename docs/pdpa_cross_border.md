# Cross-border transfer (summary)

The full reasoning, the transfer impact assessment summary and the Telegram analysis are in
[`privacy_design_note.md` section 6](privacy_design_note.md#6-cross-border-transfer-and-telegram).

| What could leave Malaysia | Default deployment | If a cloud LLM is enabled | Telegram |
|---|---|---|---|
| Names, phones, e-mails, IDs, addresses, images | No | No (masked; gateway blocks residual PII and images) | Only the linked customer's own contact token may be re-identified in an approved reply |
| Masked shipment facts / procedure excerpts | No | Yes (minimised) | Approved reply text about the customer's own shipment |
| Chat id | No | No | Yes (inherent to Telegram) |
| Legal basis | n/a | s.129 TIA route + contractual safeguards (CBPDT Guideline, 29 Apr 2025) | Customer's own request about their contract + notice/consent |
