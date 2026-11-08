# B4: a runtime-planning agent and a separate answer step, with data context, a rulebook and coded guardrails

Status: **the data guides, rulebook, gathering agent, answer step and guardrails are built (`D20`, `D22`); the scorer exists (`D21`); the difficulty ladder has not been run.** This replaces the first
draft (fixed stages: gatekeeper, planner, per-source workers, per-question-type calculation recipes), which is kept in
git at `6138543` and was retired because it put the plan in code. Decisions: `project.md` D18, D19, D22.

## Principle

The agent decides the path at runtime: which project or material, which source and tool, which calculation, in what
order. We do not code plans. When the agent takes a wrong path, the fix goes into what it is told, never into the
control flow. Code is for guardrails only.

| Layer | Holds | Where |
|---|---|---|
| **Data context** | what each source contains and how it fits together: facts, no instructions, no specific records | `guide.md` in each `src/mrc/mcp_servers/<server>/`, served as the MCP resource `guide://<server>`; tool descriptions |
| **Rulebook** | company policy: definitions, which source to trust, what to do when data is stale or sources disagree, verdict and confidence grading | `src/mrc/agent/rulebook.md` (versioned, `configs/agent.yaml`) |
| **Guardrails** | safety checks that are the same for every question | `src/mrc/agent/` (below) |
| **The plan** | steps, tools, order, calculations | decided by the agent, recorded in the trace, nowhere in code |

## Step 1: the gathering agent (one loop)

Context: the question, `as_of`, the four data guides, the rulebook, and the tools of the four MCP servers
(`erp_sql` 7, `excel_files` 3, `doc_store` 4, `supply_calc` 6). It resolves entities itself (there is no gatekeeper).
It gathers evidence and runs the calculations the answer will need; it does not write the answer.

Local tools, each traced: `record_plan(steps)` first; `update_plan(steps, reason)` (a `replan` event);
`ask_user(question, options)`; `abstain(reason)`; `done_gathering()`.

## Step 2: the answer step

A fresh, short context: the question, `as_of`, the rulebook, the detected signals, every calculation result and every data
result, each under its `[call_N]` / `[calc_N]` tag. None of the gathering conversation, and no tools. It replies with
JSON: verdict, confidence, key numbers (each citing the results it comes from), a disclosure for every signal, assumptions
and what could not be verified. One key number is marked as the answer to the question (D26); the composer must state it in
the headline and the verifier checks that it does. Why a separate step: by the end of gathering the rulebook is far behind in a long
conversation, and the first live runs mis-applied it (confidence, which figures to show) while planning, retrieval and
calculation were fine. D22 says how to tell whether the split helped.

## Guardrails (code, generic)

1. **Provenance.** Every tool result becomes Evidence Items (`mappers.py`, one mapper per tool). Every input to a
   `supply_calc` call and every key number in the answer must trace to a result that contains it.
2. **Arithmetic only through `supply_calc`** (FR-C1): a derived number with no calculation result behind it is rejected.
3. **Disclosure.** `signals.py` detects, without deciding: sources disagreeing about a fact, possible duplicate PO lines,
   stale records, old counts, missing units, and an active reservation retrieved but left out of every availability
   calculation (D25). The answer must disclose each one. How to settle it is the agent's
   call under the rulebook.
4. **Budgets.** Tool calls and plan revisions (`configs/agent.yaml`); a plan must be recorded before acting.

A violation goes back as a `repair` with the exact reason (a refused calculation to the agent, a refused answer to the answer step); if it persists, confidence drops to LOW
and the problem is listed on the card. The `composer` words the card from the submitted answer and the `verifier`
checks every number and date in that wording (both already built).

## Observability

Every run is an append-only trace (`src/mrc/tracing/README.md`): the recorded plan and each revision, every tool call
with its full result, retries, repairs, guardrail verdicts, tokens and timing. `python -m mrc.tracing show <trace>
--stage agent` answers "what did it plan, and why did it change"; `--stage answer` shows what the answer step was given and what it decided.

## Method

1. A **difficulty ladder** of scenario cards (one entity and two sources; one conflict; documents and an amendment; a
   multi-hop BOM with a duplicate and a stale row; a project type with an ambiguous material). Same code for every
   rung; do not climb until a rung passes live.
2. **Error analysis on every failed run:** classify the cause as data context, rulebook, tool design, guardrail gap or
   model limit; fix that layer only; log it. A fix that names a scenario is not allowed.
3. **Compare** B2 (no context, rulebook or guardrails) and B4 on the same tools, cards and model, several runs each.
   A stronger model is a separate, later comparison.

## Not now

An LLM claim check in the verifier; guide and rulebook retrieval once they outgrow the prompt; QF3 multi-project
questions; emails and chat sources; planted-defect recall and LLM-judged metrics in `src/mrc/eval/` (the deterministic scorer
exists, D21); an exporter to Phoenix.
