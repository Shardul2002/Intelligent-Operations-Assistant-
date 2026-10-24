# B4 pipeline: design note (draft for review)

Status: **draft, nothing built yet.** Written to be reviewed before any code. Section 9 lists the decisions
that need your call. Spec references are to `requirements.md` (section 9 agent design, FR-* requirements).

## 1. Why this shape

The two hand-scored B2 runs say where a plain tool-using agent fails: it answered the QF2 card confidently from
SQL alone (never opened Excel, so it missed the planted 48.9 kg conflict), stated no confidence, called an
assumed rate "current consumption", and did arithmetic itself. On the penalty card it was right, because
`doc_store` already tags governing clauses. So B4's value is not better reasoning. It is **enforced source
coverage, deterministic evidence, deterministic arithmetic, explicit conflicts and stated confidence**, with every
step traceable. The design therefore puts rules and code at the points B2 fails, and uses the LLM only where
language understanding is actually needed.

## 2. Scope of B4 v1

In (spec phase P1): Gatekeeper (light), Planner, source workers (`erp_sql`, `excel_files`, `doc_store`),
Calculator, Composer, tracer, bounded budgets.
Next slices (spec P2, but pulled forward where cheap, see section 9): Reconciler, Verifier.
Out for now: Recommender, emails, chat/notes, React UI, follow-ups.

## 3. Control flow

An explicit state machine in plain Python (decision D4; no framework, so no ADR needed).

```
question
  -> gatekeeper --clarify--> (ask one question, stop)
       |        --abstain--> (say what data is missing, stop)
       v
     planner  <-----------------------------+   replan (max 2): a step returned empty / insufficient evidence
       v                                    |
  validate plan (code) --invalid--> repair planner (max 1)
       v                                    |
  workers (one per source, parallel) -------+
       v
  reconciler (rules)      -> conflicts + chosen values or ranges
       v
  calculator (code)       -> supply_calc results
       v
  composer (LLM)          -> Answer Card
       v
  verifier (checks)       --unsupported claim--> repair composer (max 1), else downgrade/remove
       v
  card + trace
```

Each box is one `tracer.stage(...)`. Every transition that is not "continue" is a traced `decision` with a
`reason`; `replan` and `repair` have their own events. Budgets (FR-P5): max tool calls, wall seconds, tokens,
replans; exceeding any returns a partial answer flagged as such.

## 4. Typed models (pydantic, `src/mrc/agent/models.py`)

Taken from spec 9.2 to 9.4, with the additions marked **new**.

| Model | Fields (abridged) | Notes |
|---|---|---|
| `Understanding` (gatekeeper output) | `query_family`, `entities` (project, material, supplier, project_type, window), `assumptions`, `needs_clarification`, `options`, `abstain_reason` | Entities resolved via `find_*` tools; ambiguous ones carry candidates (CH1, CH10) |
| `Plan` | `query_family`, `assumptions`, `steps`, `budget` | |
| `PlanStep` | `id`, `source`, `goal`, `tool_hint`, `args_hint`, `depends_on`, `evidence_needed` | **new:** `source`/`goal` instead of a literal tool call, see section 9.1 |
| `EvidenceItem` | `id`, `source_system`, `source_ref`, `attribute`, `entity`, `value`, `unit`, `as_of`, `method`, `confidence`, `quote`, `warnings`, **new:** `step_id`, `tool_call_span` | `tool_call_span` points at the trace event it came from |
| `Conflict` | `attribute`, `entity`, `values` (with evidence ids), `rule_applied`, `value_used`, `range` | spec FR-R4 |
| `CalcResult` | `tool`, `args`, `result`, `assumptions`, `warnings`, **new:** `evidence_ids` | the exact `supply_calc` call, so a number can be reproduced |
| `AnswerCard` | `verdict`, `confidence`, `headline`, `key_numbers`, `why`, `conflicts_and_caveats`, `actions`, `not_verified`, `trace_id` | spec 9.4; every number and claim carries `evidence_ids` and/or `calc_ids` |

The eval harness later matches a card's `required_evidence` against `EvidenceItem.source_ref`, so
`source_ref` needs a stable, documented shape per source (file/sheet/cell, table/row key, contract/clause/version).

## 5. Stages

| Stage | Type | Input -> output | On failure |
|---|---|---|---|
| gatekeeper | LLM (structured) + rules | question -> `Understanding`. Entity resolution calls `find_project`/`find_material` | unresolvable -> clarify; out of scope -> abstain |
| planner | LLM (structured) | `Understanding` + **tool catalog** (from MCP discovery) -> `Plan` | invalid plan -> one repair with the validator's reasons |
| plan validator | code | `Plan` -> ok or reasons | see below |
| workers | LLM tool loop, one source each | steps for that source -> `EvidenceItem`s | tool error: retry once, then record "source unavailable" (FR-E4) |
| reconciler | rules from YAML | evidence -> `Conflict`s, chosen values or ranges | unresolved -> carry conservative and optimistic |
| calculator | code | reconciled evidence -> `CalcResult`s | calc error -> caveat, no number invented |
| composer | LLM (structured) | `AnswerCard` skeleton + results only -> `AnswerCard` | schema failure -> one repair |
| verifier | code first, LLM second | card + evidence + calc -> pass or reasons | one repair, then downgrade confidence or drop the claim |

### 5.1 Plan validator (the rule that fixes B2's missed source)

A plan is checked in code before any tool runs: every step's source and tool exist in the catalog, dependencies
are acyclic, the plan fits the budget, and **the query family's required sources are covered**. A config table
(`configs/agent.yaml`) lists them, for example: stock or runway question -> `erp_sql` *and* `excel_files`;
anything involving penalties or milestone terms -> `doc_store`. A plan that skips Excel on a stock question is
rejected with that reason (one `repair` event), instead of hoping the model remembers.

### 5.2 Evidence is extracted by code, not by the LLM

For structured sources a worker's job is to call the right tools; the `EvidenceItem`s are then built by
deterministic mappers from the tool results (a `get_stock` row becomes `on_hand_qty` and `quality_hold_qty`
items; an `excel_files.read_table` row likewise, carrying its parse warnings; a `get_clauses` row becomes a
`contract_term` item with version and status). The LLM never types a number into an Evidence Item, so a value
cannot be hallucinated at this stage. LLM extraction is reserved for text claims in emails and chat (P2).

### 5.3 Calculator uses recipes

For P1 the Calculator is a Python recipe per query family that turns reconciled evidence into `supply_calc`
calls (QF1: `explode_requirements` then `availability_waterfall` per material, plus `contract_penalty` when
asked; QF2: material set from the project type, waterfall, `days_of_cover` with both stock figures when sources
conflict). The Planner picks the family; it does not pick calc calls. This keeps arithmetic and its inputs fully
determined and reproducible; flexible LLM-chosen calc plans can come later if recipes prove too rigid.

### 5.4 Composer and Verifier

The Composer sees only computed results and evidence ids, never raw tool output, and must attach ids to every
number. The first Verifier check is cheap and deterministic: every number and date in the card appears in a
`CalcResult` or `EvidenceItem` (this alone catches B2's "start date from a field that does not exist"). The LLM
claim check is a later addition.

## 6. Traceability (builds on `mrc.tracing`)

Stage names are the table above (`gatekeeper`, `planner`, `plan_validator`, `worker_sql`, `worker_excel`,
`worker_docs`, `reconciler`, `calculator`, `composer`, `verifier`). Each records its output in `detail` and a
one-sentence `summary`, for example `Planned 5 steps: erp_sql x3, excel_files x1, doc_store x1` or
`Plan rejected: stock question has no excel_files step`. `decision` is one of `continue`, `replan`, `repair`,
`clarify`, `abstain`, `failed`. Evidence Items and Conflicts are part of their stage's `detail`; the final card
is `composer`'s. `python -m mrc.tracing show <trace> --stage planner` answers "what did the Planner suggest".

## 7. Configuration (`configs/agent.yaml`, validated at load)

Required sources per query family, budgets (tool calls, seconds, tokens, replans), reconciliation rules
(spec 9.5), confidence rubric thresholds (e.g. a source older than 7 days from `as_of` is stale), prompt versions.
No magic numbers in code.

## 8. Build order

Each slice ends with the scenario cards re-run and compared against the B2 traces.

1. **Models, config, orchestrator skeleton, Gatekeeper-light, Planner, plan validator.** Check: for each card the
   plan covers its `required_evidence` sources; the validator rejects a plan that skips Excel.
2. **Workers and evidence mappers.** Check: Evidence Items match each card's `required_evidence` (evidence recall).
3. **Calculator recipes and Composer.** Check: card numbers equal the card's expected numbers; confidence stated.
4. **Reconciler.** Check: the STORE-A conflict (310 vs 358.9 kg) appears with value used and rule.
5. **Verifier (number-traceability first).** Check: an injected unsupported number is caught and repaired.

## 9. Decisions for you

1. **Plan granularity.** The spec's plan lists exact tool calls with `$s1.materials`-style references between
   steps. I propose steps as `source` + `goal` + optional hints, with each worker (an LLM loop limited to its
   server's tools) choosing the calls. Reason: literal `$ref` substitution makes the plan brittle, and small
   per-source tool sets also cut prompt size (B2 sends 28 tool schemas on every request, about 2.7k tokens, which
   matters on Groq's 8k tokens-per-minute free tier). Cost: the plan is less precise than the spec's example.
2. **Evidence by code.** Deterministic mappers (5.2) rather than LLM-written Evidence Items. I recommend it.
3. **Calculator recipes in code** (5.3) rather than LLM-chosen calc calls. I recommend it for P1.
4. **Pull Reconciler and number-traceability Verifier forward.** The spec puts both in P2, but the B2 results make
   them the highest-value pieces. Slices 4 and 5 above are in spec P2 order; do you want them before the first
   full comparison, or keep the spec's phase boundary?
5. **Model for B4 in development.** Same Groq `gpt-oss-20b` as B2 (fair comparison, free tier) versus a stronger
   model for the Planner and Composer. A different model changes the comparison, so I'd stay with one model until
   B4 works, then re-run both baselines on the stronger one.

## 10. Not decided here

Recommender and action feasibility (P2), emails and chat claim extraction (P2), follow-up handling (P3), the React
trace panel (reads the same JSONL), and caching tool results for replay (TR-7: the traces already hold full tool
results, so a replay layer can be added without changing the format).
