# Baseline run records

> **Older format.** New runs write event traces to `results/traces/` (see `src/mrc/tracing/README.md`): append-only JSONL plus a readable timeline, with retries, stages and decisions recorded. The two records below predate that and stay as they are.

One JSON file per run of `python -m mrc.baselines.run_scenario <card>` (saved automatically;
`--no-trace` skips it). These are the yardstick B4 has to beat, so they are committed - unlike `data/`.

File name: `<date>_<baseline>_<provider>_<scenario>_q<question index>.json`. Runs are never overwritten.

## Fields

| Field | Meaning |
|---|---|
| `baseline`, `scenario`, `question`, `as_of` | What was run, on which scenario card and question variant |
| `git_commit`, `llm` | Code version, provider, model, `max_tokens` - a comparison is only fair at the same settings |
| `servers` | MCP servers the agent could use |
| `tool_calls` | Every call: server, tool, args, **full result** (so an evaluator can recompute metrics later) |
| `answer` | Final answer text exactly as produced |
| `metrics` | Mechanical: tool/LLM call counts, latency, tokens, calls per server, error results returned, repeated identical calls |
| `manual_scores` | Present only on hand-scored runs: each check from the card with expected, observed, pass/partial/fail |
| `reconstructed` | Present if the record was rebuilt from a console transcript; lists what was not captured |

## What is not here yet

Automated scoring (verdict, numbers within tolerance, evidence recall, conflicts surfaced) is the
`src/mrc/eval/` harness, a later deliverable. Until then, hand scoring is recorded in `manual_scores`
using the same checks the harness will automate. LLM-judged metrics (e.g. recommendation usefulness)
come last; faithfulness is meant to be a deterministic check (every number in an answer traces to a tool
result or calculation), which is the Verifier's job in B4 and can be run over these stored tool calls.

## Runs

| Run | Result |
|---|---|
| `2026-10-24_b2_groq_qf2_ms_plate_type_b_sql_excel_01_q0` | Verdict right (YES), but SQL only: missed the Excel conflict, open POs and the assumed-rate caveat. 3 pass / 2 partial / 6 fail. 13 tool calls, 321 s. |
| `2026-10-24_b2_groq_qf1_alpha_penalty_sql_docs_01_q0` | Correct amount (INR 480,000) from the governing amendment, citations verified. Missed only the calculator (did the multiplication itself), confidence and the ERP cross-check. 8 pass / 2 partial / 2 fail. 5 tool calls, 122 s, 21,393 prompt tokens. |
