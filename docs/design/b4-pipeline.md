# B4: a runtime-planning agent with data context, a rulebook and coded guardrails

Status: **design; the data guides and rulebook exist, the agent itself is not built yet.** This replaces the first
draft (fixed stages: gatekeeper, planner, per-source workers, per-question-type calculation recipes), which is kept in
git at `6138543` and was retired because it put the plan in code. Decisions: `project.md` D18, D19.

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

## The agent (one loop)

Context: the question, `as_of`, the four data guides, the rulebook, and the tools of the four MCP servers
(`erp_sql` 7, `excel_files` 3, `doc_store` 4, `supply_calc` 6). It resolves entities itself (there is no gatekeeper).

Local tools, each traced: `record_plan(steps)` first; `update_plan(steps, reason)` (a `replan` event);
`ask_user(question, options)`; `abstain(reason)`; `submit_answer(verdict, confidence, key_numbers, disclosed,
assumptions)`, where each number cites a calculation result or an evidence id.

## Guardrails (code, generic)

1. **Provenance.** Every tool result becomes Evidence Items (`mappers.py`, one mapper per tool). Every input to a
   `supply_calc` call and every number in `submit_answer` must trace to evidence or an earlier calculation.
2. **Arithmetic only through `supply_calc`** (FR-C1): a derived number with no calculation result behind it is rejected.
3. **Disclosure.** `signals.py` detects, without deciding: sources disagreeing about a fact, possible duplicate PO lines,
   stale records, old counts, missing units. `submit_answer` must disclose each one. How to settle it is the agent's
   call under the rulebook.
4. **Budgets.** Tool calls and plan revisions (`configs/agent.yaml`); a plan must be recorded before acting.

A violation goes back to the agent once as a `repair` with the exact reason; if it persists, confidence drops to LOW
and the problem is listed on the card. The `composer` words the card from the submitted answer and the `verifier`
checks every number and date in that wording (both already built).

## Observability

Every run is an append-only trace (`src/mrc/tracing/README.md`): the recorded plan and each revision, every tool call
with its full result, retries, repairs, guardrail verdicts, tokens and timing. `python -m mrc.tracing show <trace>
--stage agent` answers "what did it plan, and why did it change".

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
questions; emails and chat sources; an automated scorer in `src/mrc/eval/`; an exporter to Phoenix.
