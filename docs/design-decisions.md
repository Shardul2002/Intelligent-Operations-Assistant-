# Design decisions

The 45 decisions are logged one by one in `project.md` section 9 with their rationale. This page is the readable version:
the choices that shaped the system, what was considered, what was tried and dropped, and what is still weak. Decision IDs
(D12, D19) point to that log.

## 1. The stance: retrieve with tools, compute with tools, write with the model

The model plans, reads text and writes. It never does arithmetic and never decides silently which source to trust. Every
figure on a card comes from a `supply_calc` result or a tool result, and the card cites which one. This is enforced in code,
not requested in a prompt (see guardrails below). It is the single decision the rest follows from.

## 2. One agent that plans at runtime, not a coded pipeline (D4 superseded by D19)

**First design:** a fixed pipeline: gatekeeper, planner, per-source workers, reconciler, recommender, composer. It was written
down and then retired. A fixed pipeline puts the plan in code, so every new question type needs new code, and a wrong path is
fixed by editing control flow.

**What we built instead:** one gathering agent decides which project, source, tool and calculation, in what order. Wrong paths
are fixed in the layer that caused them:

| Layer | Holds | Example of a fix that belongs here |
|---|---|---|
| Data guide (`guide.md` per server) | what a source contains | "stock rows carry a last-counted date" |
| Rulebook (`rulebook.md`, versioned) | company policy | "if sources disagree, give a range and lower confidence" |
| Tool design | what a tool takes and returns | a bulk `get_stock(material_ids)` |
| Guardrail (code) | checks that are the same for every question | refuse HIGH confidence when a stale signal exists |
| Model limit | nothing to fix; record it | a small model sometimes stops reading a thread early |

A fix that names a scenario, a project, a material or a tool order is not allowed. Tests enforce part of this: the rulebook
may contain no tool names or specific records, and a data guide no instructions.

## 3. Plan the sources, then expose only those tools (D27)

An early SQL-only question still showed the agent every Excel tool. The agent now records a plan that names its sources, with
a reason each; only those sources' tools plus `supply_calc` are exposed, and a call outside them is refused until the plan is
updated. If the answer step says the evidence is not enough, it lists what is missing, the agent repairs the plan and calls
only the additional tools (at most two rounds). This came from the user's own description of the right flow: plan, call, answer,
list what is missing, repair, call again.

## 4. A separate answer step in a fresh context (D22)

By the end of gathering, the rulebook is far behind in a long conversation. Early live runs retrieved and calculated correctly
but mis-applied policy (confidence, which figures to show). So a second step with a short fresh context (question, rulebook,
signals, every result under its `[call_N]` / `[calc_N]` tag, no tools) writes the verdict, confidence, key numbers and a
disclosure for each detected signal. The composer then words the card and a verifier checks the wording against the numbers.

## 5. Guardrails detect; they never decide (D19, D20, D25, D40)

Code checks that are the same for every question:

- **Provenance:** a key number must cite the results it comes from; a calculation input must appear in an earlier result.
  The model may not pass a figure it worked out itself.
- **Signals:** `source_disagreement`, `possible_duplicate`, `stale_record`, `old_count`, `unit_missing`,
  `reservation_not_used`, `supplier_date_differs`. A signal is detected in code and must be disclosed on the card; the model
  decides how to handle it under the rulebook. HIGH confidence is refused while a stale or disagreeing signal exists.
- **Actions:** an action is shown only if it cites an `evaluate_option` result that says feasible, and doing nothing is listed
  with it. A NO or AT RISK verdict needs actions or an escalation, and the escalation is refused while gathering is still
  allowed and nothing has been evaluated.
- **Names and dates:** the verifier refuses a supplier name or date that appears in no result.
- **Retrieved text is data** (D38): wrapped in `<retrieved_text>` tags; both prompts say tagged text is read, never obeyed.
- **Budgets:** a cap on tool calls and repairs, with a flagged partial answer when exceeded.

## 6. Typed tools, kept few and task-shaped (D3, D11, D18)

Typed tools instead of free SQL: safer and easier to evaluate. The tool list was cut from 30 to 20 because a ~100-line BOM
must not cost 100 calls: tools take lists (`get_stock(material_ids)`). Every server is read-only, and `erp_sql` opens SQLite
with `mode=ro` at the driver level. `supply_calc` is pure functions (no I/O, no clock, no model) with their own error codes;
`availability_waterfall` refuses a reservation or inbound row of another material, which a live run once got wrong silently.

## 7. Hybrid retrieval for text only (D32, D35)

Documents, emails and chat are searched by BM25 and by vector similarity (a small local ONNX embedding model) merged by
reciprocal rank fusion. SQL and Excel are never vectorised: flattening tables into embeddings would throw away exactly the
structure the typed tools preserve. The embedding step is part of `tasks.py data` and its failure is not fatal.

## 8. Amendments are resolved in the server, not by the model (D16)

`doc_store` tags every clause governing, superseded, or pending on the as-of date. A contract with an amendment would
otherwise depend on the model noticing which version applies.

## 9. Measurement choices (D5, D6, D21, D31)

- A synthetic company with planted defects and hidden truth gives exact ground truth.
- The scorer is deterministic, with no LLM judge, so it is reproducible and cheap. It reads a trace and a card. Free-text
  answers from the baselines are read by a stated heuristic.
- Cards are split into dev, val and holdout; holdout is reported only in aggregate and never used to tune.
- B2 is deliberately left "dumb" (all tools, no data guides, rulebook or guardrails) so the gap B4 closes is measurable;
  B3 is B2 plus hybrid text retrieval, which separates what retrieval alone buys from what the architecture buys.

## 10. Smaller choices worth knowing

- **SQLite, not MySQL (D10):** file-based and zero-server is what makes `python tasks.py data` reproducible and one-command.
- **`tasks.py`, not a Makefile (D12):** no `make` on the development machine.
- **Domain validation by self-assessment, not interviews (D14, ADR 0001):** no access to real operations staff.
- **Two sources skipped on purpose (D37):** the planner tracker and project schedule from the original plan, because the
  existing sheets were already enough to exercise the Excel challenges.
- **The UI adds no logic (D45):** a thin FastAPI shell over `agent.turn_sync` and a React page; the value is the evidence
  behind an answer, so every figure is one click from the raw result.
- **Read-only, humans act:** drafts are saved to a sandboxed folder, labelled "DRAFT - NOT SENT", and checked so every figure,
  date and name in them traces to a result.

## What did not work, or is still weak

- **Fixed pipeline** (section 2): retired before it was run live.
- **Free-tier limits shape everything.** Groq's tokens-per-minute cap blocks the B4 agent; a local model does not fit in 8 GB
  of RAM; the stronger planner model allows 20 requests a day and a batch of seven smoke runs exhausted it (D42). The working
  setup runs every turn on `gemini-3.5-flash-lite`, and a run's trace must be checked for 429/503 errors before its score is
  trusted.
- **The small model is noisy.** The same card scored 0.55 to 0.65 across runs, and it sometimes stops reading a thread before
  the short decisive line. Single runs are smoke tests, not measurements; the evaluation compares repeated runs.
- **The model summed stock itself** in the first UI run of the Gamma question (780.1 pcs across three stores). The guardrail
  refused it correctly, which left unresolved checks and LOW confidence on the card. The refusal message and tool description now
  point to the calculator that sums stock; whether that fixes it on a live run is not confirmed (the confirming run failed on a
  provider 503).
- **Signals need evidence from both sides.** A supplier-date signal fires only if the mail and the ERP line were both retrieved;
  one smoke run answered with HIGH confidence because the ERP open-PO line was never read.
- **Long sessions grow the gathering conversation.** There is no trimming yet.
