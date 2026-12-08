# Time saved: one "why is my container held?" / D&D question

## Before (current process, estimate)
Assumptions: an operations executive answers a Telegram/WhatsApp question about one job; documents are in shared folders; the customs portal, permit status and carrier e-mails are separate; the answer must be checked against the procedure; numbers from interviews are not available, so these are reasoned estimates from the steps the README describes.

| Step | Before (min) | After (min) | How "after" was obtained |
|---|---:|---:|---|
| Identify the job from the message (job/B/L/container in various formats) | 2 | 0.0 | automatic (intake + normaliser) |
| Open job system, container list, charges | 3 | 0.0 | automatic |
| Search e-mails (carrier, customs, customer, internal) | 6 | 0.0 | automatic (linked evidence) |
| Open scanned/text documents, check mismatches | 6 | 0.5 | flagged mismatches; open the cited page only if needed |
| Check tracker remarks, customs portal, permit status | 3 | 0.0 | automatic (tables + tracker) |
| Reconstruct the timeline and decide the cause | 5 | 1.0 | read the investigation summary + timeline |
| Calculate D&D, split by cause/party | 6 | 0.5 | computed in code; reviewer checks totals |
| Check the procedure / similar cases | 3 | 0.5 | citations in the draft |
| Write the reply | 5 | 0.5 | draft provided; minor edits |
| Human review and approval (read draft, open 1-2 sources, approve) | 1 | 2.0 | estimate - **measure with the protocol below** |
| System processing time | 0 | < 0.01 | measured: agent p95 0.2 s, investigation 4 ms |
| **Total** | **40** | **5.0** | |

**Time saved: 35 minutes per question (87.5 %).** For a D&D dispute the "before" is longer (invoice check), so the saving is larger; for a trivial status question it is smaller.

## How to measure "after" yourself (required for the report)
1. Start the system (`README` -> How to run), sign in as an operations user.
2. Send 5 representative messages from the Telegram simulator (e.g. a permit hold, a D&D question in Malay, a mismatch, an unlinked sender, an export missed cut-off).
3. Use a stopwatch from opening the ticket to clicking **Approve and send**, including opening one citation and the investigation.
4. Replace the "Human review" and "After" figures with your median; keep the system time from `evaluation/results/evaluation_summary.json` (latency section).

**Status:** the system times are measured; the human-review minutes (2.0) and the other "after" minutes are **estimates and have not yet been timed with a person**. The grading requires the "after" time to be measured on the prototype, so complete steps 1-4 and replace them before submission.

## Assumptions and caveats
- Before-times assume the information exists; when it does not, both before and after end in a manual follow-up (the tool says "not enough evidence" quickly instead of after 30 minutes of searching).
- Manual hand-overs (about a third of messages in the evaluation) still need a person to write the reply; the evidence view still saves the search time.
