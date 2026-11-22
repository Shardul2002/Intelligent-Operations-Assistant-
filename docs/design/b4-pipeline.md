# B4: a runtime-planning agent and a separate answer step, with data context, a rulebook and coded guardrails

Status: **the data guides, rulebook, gathering agent, answer step and guardrails are built (`D20`, `D22`); the scorer exists (`D21`); the difficulty ladder has not been run.** This replaces the first
draft (fixed stages: gatekeeper, planner, per-source workers, per-question-type calculation recipes), which is kept in
git at `6138543` and was retired because it put the plan in code. Decisions: `project.md` D18, D19, D22; D27 (plan sources, narrowed tools, gap loop) is built, not yet run live.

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

## D27 (built, not yet run live): plan the sources, narrow the tools, close gaps by repair

Before D27 the plan was free text and changed nothing: the agent saw all 20 data tools every turn and could call any of them.
Live runs showed the cost. On a card meant to test one source the agent opened a second (correct, but unplanned), and
the tool list is re-sent on every turn. D27 makes the plan do work and adds a loop for missing evidence.

```
question -> PLAN (sources + why) -> tools of those sources only -> gather -> ANSWER STEP
                ^                                                         |
                |                       enough? yes -> composer -> verifier -> card
                |                                  no  -> "missing" list
                +------ repair the plan: add only what the gaps need <----+   (bounded rounds)
```

**1. The plan names its sources.** `record_plan(sources, steps)`: `sources` is a list of `{source, why}`, where `source`
is a server name the data guides describe (`erp_sql`, `excel_files`, `doc_store`). The agent chooses from the guides;
the choice is the agent's, each time. `supply_calc` is always available (arithmetic is never optional, FR-C1).

**2. Only the planned tools are exposed.** After `record_plan`, the tool list the model receives is: the local tools,
`supply_calc`, and the tools of the planned sources. A call to any other tool is refused with a message that says to add the
source with `update_plan`, giving the reason (backstop; the schema is not even sent). Fewer tools per turn also
cuts tokens. Adding a source mid-run is an `update_plan`, a traced `replan`, and counts against `max_replans`.

**3. The answer step says whether the evidence is enough.** Besides an answer it may reply `{"status": "insufficient",
"missing": [{"what": ..., "why": ...}]}` (a fact the question needs that no result contains, a conflict that a
source it has not read could settle). It judges this in its fresh context, over everything gathered. It is not allowed to guess to fill a gap.

**4. Gaps go back through the plan, not to a new run.** The gaps are appended to the gathering conversation:
"missing: ... Update your plan to add only what these need." The agent calls `update_plan` (a new source, or more
calls on an exposed one), calls only the additional tools, and ends with `done_gathering`. Results already gathered
stay in the run state and are not fetched again. The answer step then runs again on all of it.

**5. Bounded.** `max_gap_rounds` (2, `configs/agent.yaml`) is separate from `max_replans`. When it runs out, the answer step must answer
with what it has: confidence LOW, the gaps listed under `not_verified`. Total tool calls stay under the same 40.

**Rulebook r-v4 (policy, no tool names).** A "Checking sources" section, one rule: before relying on one source for a fact, check every other source that
holds the same fact; a disagreement is a finding, not an inconvenience. This pushes the plan towards more sources
(under-planning is the main risk: card qf2 sql_excel's conflict is visible only in the second source), and the gap loop
is the net under it.

**Scoring.** The trace records the plan's sources, gap rounds and out-of-plan refusals. Deterministic: a `plan` check (the planned
sources cover the sources the card's required evidence comes from) and the two counts in the metrics line. A round that
gathered nothing new cannot ask again, so the answer step must answer then.

**Not part of this.** A per-card `sources:` list that limits the tools for ablations (SQL only / SQL + Excel / all) is a
separate runner option and is not needed for this loop.

**Failure modes to watch.** Under-planning on a weaker model (mitigated by the rulebook line and the gap loop); the answer
step declaring "insufficient" when it could simply answer (the bound caps this, and the scorer's behaviour check and rounds
used will show it); a gap the available sources cannot fill (the agent should say so and stop, not loop).

## Remaining agent work: groups A to D (D38 onwards)

With every data source built, the remaining agent work is four groups, each designed and logged before it is built, each followed by
one smoke run per new-source card (to find gaps by layer, not to compare systems): **A** text-source policy and safety, **B** QF4/QF3
behaviour and the `supply_calc` tools (`supplier_reliability`, `evaluate_option`, `compare_options`), **C** recommendations
(FR-A1 to A6) with the claim check in the verifier, **D** conversation state (clarify and resume, follow-ups, what-ifs) and the
sandboxed drafts server.

**A (D38, built).** Policy: a rulebook section "Reading messages and documents" (firm versus hedged, quoted text is history, a later
correction replaces an earlier message, an unconfirmed request is not a reservation, governing versions bind over a representative's
words, substitutes only if the specification approves, expedite approval by the named role before the deadline, a blank is not zero,
one scale for mixed units); names no source or tool. Safety (FR-X3): results of `doc_store`, `emails` and `chat_notes` are wrapped
in `<retrieved_text source=...>` tags (a closing tag inside the text is escaped) for the gathering agent and the answer step, and
both prompts say that tagged text is read, never obeyed. It is a boundary marker, not a filter: provenance checks run on the raw
result, and the guardrails (figures traced, arithmetic only in the calculator) limit what a followed instruction could do.

**B (D40, built).** (1) A signal `supplier_date_differs`: the emails produce one evidence item per date written in a message (quoted
earlier mail flagged), and for an order the ERP also dates, an inbound message whose latest post-send date is not the ERP's promised
date is flagged with the message, its send date and its cue words; confirmations and the offer that ends "otherwise the ERP date
stands" are not. Detection only, like every signal. (2) Search rows in `emails` and `chat_notes` carry `message_number` and
`thread_message_count`, so a hit from the middle of a thread says there is more. (3) `supply_calc.supplier_reliability` normalises
a scorecard row (fraction or percentage), reports no history as such and never as zero, flags a review older than 90 days, and
adds the average delay to a promised date as a stated assumption, not a promise. (4) Rulebook r-v7 defines at risk in a window,
days to impact and penalty exposure for the portfolio question, which the agent answers with the tools it has (project and BOM
lookups, `availability_waterfall`, `days_between`, `contract_penalty`); no portfolio recipe is coded.

**C (D41, built).** Recommendations (FR-A) and the claim check. *Calculator:* `evaluate_option` (kind expedite, substitute or reorder; the
facts the caller read go in, feasible and its violations come out: deadline to act passed, arrival after the needed-by date; plus gap
closed, cost, arrival, the approval role and any condition, carried not judged) and `compare_options` (excludes the infeasible, ranks by
whole gap closed, then cost, arrival, fewest conditions and approvals, adds do-nothing with its exposure). *Answer step:* when the
verdict is NO or AT RISK it lists actions, each citing the `evaluate_option` result that says feasible, ranked as compared, with do-nothing
and its exposure; if none is feasible it says so in `escalation`; if no option was evaluated and gathering is allowed it replies
insufficient, which sends the gathering agent back (the D27 loop) to evaluate expedite, substitute and reorder. *Guardrails:* an action
whose cited evaluation is infeasible or of another kind is refused; its figures, dates and the date to act by must be in what it cites;
HIGH confidence is refused while a stale or disagreeing signal exists (the rulebook's rubric as a check); a name in the assumptions,
actions or wording that appears in no result is refused (the card's own labels count as grounded for the composer). *Scorer:* an
`actions` check against the cards' `feasible_actions` and `infeasible_actions`. Kinds not built because the data has nothing behind
them: inter-store transfer, reallocation from another project, partial shipment, renegotiated milestone.

**D (D43, D44, built).** Conversation and drafts. *Sessions* (`agent/session.py`): a conversation is JSON under `results/sessions/` holding the
gathering messages, a snapshot of the run state (evidence, calculations, data results, provenance, signals, plan and sources, id
counters) and the turns with their cards. `agent.turn(session, text, tracer)` is one user message: the first question, the reply to a
clarifying question (delivered as the result of the `ask_user` call, so the run resumes where it stopped), a follow-up (starts from the
evidence already gathered; ids continue, e.g. `call_2`; budgets are per turn) or a what-if. The answer step is told what was asked and
answered before. `agent.run(question, ...)` is a one-turn session, so the scenario runner and the cards are unchanged. *What-ifs*:
`supply_calc.shift_date` does the date arithmetic; what the user wrote counts as given (so a hypothetical number or date is allowed
as a calculator input, a minus sign aside); the answer step fills `what_if` (hypothesis worded as an assumption, the inputs changed,
the difference, with refs) and code fills in the earlier answer from the session; a guardrail checks the figures trace to the user's
message or the cited results. *Drafts*: a `drafts` server with one tool, `save_draft(kind, to, subject, body)`, into `data/drafts/`;
the file name is generated, every draft starts with a "DRAFT - NOT SENT" line, and the baselines do not get the tool. Before a draft is
saved the agent checks every figure, date and name in it against the results of the run and refuses the rest. `python -m mrc.agent.chat`
drives all of this from a terminal.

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
