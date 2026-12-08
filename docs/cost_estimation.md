# Cost estimate per run

Reproduce: `python -m tools.cost_estimate` -> `evaluation/results/cost_estimate_summary.json`.

## Model and prices

| Item | Choice | Price (USD per 1M tokens) | Source, date checked |
|---|---|---|---|
| LLM | OpenAI **gpt-5-mini** (OpenAI-compatible API; `reasoning_effort` minimal) | input 0.25, cached input 0.025, output 2.00 | https://developers.openai.com/api/docs/pricing , checked 8 Dec 2026 |
| Embeddings | **local LSA model** (default) | 0 (runs on the company machine) | - |
| Embeddings (alternative) | text-embedding-3-small | 0.02 | same page, checked 8 Dec 2026 |
| OCR | Tesseract, local | 0 | - |

Exchange rate assumed: USD 1 = MYR 4.20.

## Tokens per run

| Task | Calls per unit | Input tokens | Output tokens | How obtained |
|---|---|---|---|---|
| Intent classification | 1 per customer message | 456 | 40 + ~150 reasoning | **Input measured** from the real prompts produced by the pipeline (recorded payloads, characters/4); output estimated |
| Draft reply | 1 per message that gets a draft | 1,116 | 260 + ~150 reasoning | same |
| Procedure Q&A | 1 per staff question (0 when "no match") | 1,121 | 220 + ~150 reasoning | same |
| Shipment investigation, D&D, mismatches | - | 0 | 0 | deterministic code, no model |

> In this build environment no model API was reachable, so tokens come from the real prompts (measured size) with output sizes estimated. With `LLM_PROVIDER=openai_compatible` and a key, every call stores the provider-reported `prompt_tokens`/`completion_tokens` in `model_runs`; re-running `tools/cost_estimate.py` then switches to **measured** mode automatically. Expect the estimate to be within ~20 % for input; reasoning tokens are the main uncertainty.

## Cost per question / message / day

| Unit | Cost (USD) | Cost (MYR) |
|---|---|---|
| One customer message (intent + draft) | 0.0016 | 0.0067 |
| One staff procedure question (+ query embedding if hosted) | 0.0010 | 0.0043 |
| One shipment investigation / D&D question by staff | 0 | 0 |
| Index build with hosted embeddings (one-off, 504 chunks) | 0.0018 | 0.008 |
| **Per day** at 120 customer messages + 80 staff questions | **0.27** | **1.15** |
| Per month (22 working days) | 6.0 | 25 |

Volume justification: 100 jobs per ~5 months in the export (~1 new job per working day) is a sample; a forwarder of this size handles several hundred live jobs. 120 messages/day ~ 6 messages per hour per 2 executives + 80 staff look-ups/day is a generous upper estimate for 3-5 staff.

## How cost is kept down
- Deterministic code does the expensive reasoning (causes, D&D, mismatches): no tokens.
- Facts-only prompts (minimisation also cuts tokens); top-3/5 sections, not whole documents.
- No model call for messages that go to manual hand-over, generic replies, or "no match" questions.
- Local embeddings and OCR; embeddings computed once per index build.
- Prompt caching (static guardrail prefix first) halves input cost when the provider supports cached input (0.025 vs 0.25).
- Use `gpt-5-nano` (0.05 / 0.40) for intent classification if accuracy allows; or the rule-based intent (default) at zero cost.
