# Project: Material Readiness Copilot

Working name: **Material Readiness Copilot** (placeholder; rename freely)
Version 0.3 | 18 Oct 2026 | Read with `requirements.md` (what) and `instructions.md` (how to build).

---

## 1. The story in one paragraph
Project-based manufacturers lose days to a question that should take seconds: "Will we have the material for this project, and if not, what do we do?" The facts sit in the ERP, a planner's Excel tracker, stores sheets, supplier emails and contract PDFs, and they disagree. This project builds an assistant that a director can ask in plain language. It plans which sources to check, pulls evidence through MCP tools from each format, reconciles conflicts visibly, computes the answer with deterministic tools, and replies with a short decision card: verdict, key numbers, and ranked, feasibility-checked actions with cited evidence. It is evaluated on a synthetic company with planted ground truth, against baselines.

## 2. Why this is a strong portfolio project
- It addresses a problem leaders recognise, not a demo-friendly toy.
- It deals with the unglamorous reality: messy Excel, conflicting sources, stale data, hedged emails, contract amendments.
- It separates what LLMs are good at (planning, reading text, writing) from what they are bad at (arithmetic, deciding which source to trust silently).
- It measures things: correctness, grounding, conflict detection, abstention, action feasibility, with baselines and ablations, including honest failure analysis.

## 3. Core design stance
1. **Retrieve with tools, compute with tools, write with the LLM.** Numbers come from `supply_calc`, never from the model.
2. **Evidence or it did not happen.** Every number and claim in a card links to an Evidence Item.
3. **Conflicts are findings, not noise.** Show them, apply a visible rule, give a range.
4. **Decision first.** Verdict, numbers, actions. Detail on demand.
5. **Recommendations must be feasible.** Check MOQ, terms, approvals, donor slack before showing anything.
6. **Say when you do not know.** Clarify, abstain, lower confidence.
7. **Read-only.** Humans act.
8. **Measure the architecture.** The planner-executor design must beat a single agent with all tools, or we report that it did not.

## 4. Glossary
| Term | Meaning |
|---|---|
| Project | A customer order built to a BOM with milestone dates and contract terms |
| BOM | Bill of materials: materials and quantities a project needs |
| Usable stock | On-hand minus quality hold minus stock reserved for other projects |
| Inbound | Open PO quantity expected to arrive by a date |
| LD (liquidated damages) | Contractual penalty for late delivery, usually a percentage per week with a cap |
| ASL | Approved supplier list |
| Evidence Item | Typed record of one fact with source, location, as-of date, method, confidence |
| Answer Card | Short structured response: verdict, numbers, reasons, conflicts, ranked actions |
| Scenario card | YAML test definition with question, as-of date, expected result and planted challenges |
| Planted challenge (CH) | A deliberate real-world difficulty injected into the data and tested |
| As-of date | The synthetic world's "today"; the agent never uses the real date |

## 5. Architecture

```
 User question
            |
      [ Gatekeeper ]  classify, resolve entities, clarify or abstain
            |
        [ Planner ]  plan JSON (steps, tools, dependencies, budget)
            |
   +------+--------+--------+---------+---------+
   |      |        |        |         |
[SQL   [Excel   [Docs   [Emails   [Chat/Notes
 worker] worker]  worker] worker]   worker]       <- run in parallel where independent
   |      |        |        |         |
 erp_sql excel_files doc_store emails chat_notes   <- MCP servers (read-only)
   \      |        |        |         /
    +---- Evidence Items (typed, cited) ----+
                      |
              [ Reconciler ]  conflicts, precedence, ranges
                      |
              [ supply_calc MCP ]  waterfall, cover, explosion, options
                      |
              [ Recommender ]  candidate actions + feasibility checks
                      |
               [ Composer ]  writes the card from computed results
                      |
               [ Verifier ]  claims vs evidence; repair once
                      |
                Answer Card  +  Trace view  +  Evidence drawer
```

Evaluation harness wraps this: scenario cards → agent → card → scored against `truth/`.

## 6. Repository layout (proposed)

```
material-readiness-copilot/
  README.md  project.md  requirements.md  instructions.md
  tasks.py  pyproject.toml   # tasks.py replaces Makefile - D12, no `make` on the dev machine
  configs/                  # as_of, budgets, reconciliation rules, units, thresholds
  data/                     # generated (git-ignored): erp.db, excel/, docs/, emails/, chat_notes/, truth/
  scenarios/                # scenario cards (YAML), hand-written hard cases
  docs/                     # ADRs, design decisions, eval reports
  src/mrc/
    schemas/                # pydantic: plan, evidence, card, scenario
    datagen/                # structured gen, Excel renderer, doc renderer, email/chat gen, defect planter
    mcp_servers/
      erp_sql/  excel_files/  doc_store/  emails/  chat_notes/  supply_calc/  drafts/
    agent/
      gatekeeper.py  planner.py  workers/  reconciler.py
      recommender.py  composer.py  verifier.py  orchestrator.py
      prompts/              # versioned
    baselines/              # b1_no_tools, b2_single_agent, b3_rag
    eval/                   # runner, scorers, judge, reports
    api/                    # FastAPI backend serving the React frontend
  frontend/                 # React chat app (plan/trace panel, evidence drawer)
  tests/                    # unit, tool contract, scenario, fault injection
  notebooks/                # exploration only
```

## 7. Milestones

| Phase | Weeks | Content | You can show |
|---|---|---|---|
| P0 Foundations | 1 | Domain validation, data generator v0, ERP data, `erp_sql`, scenario cards for QF1/QF2, B1/B2 skeletons | `make data`; B2 answering a few questions |
| P1 End to end | 2 to 4 | Excel + docs servers, `supply_calc`, Gatekeeper, Planner, workers, Composer, card, trace, React chat shell, 20-question golden set | Flagship demo 1 and 2 working; first comparison table vs B1 to B3 |
| P2 Messy reality | 5 to 7 | `emails` + `chat_notes` servers, claim extraction, Reconciler, Verifier, abstention, recommendations v1, QF3/QF4, 50 questions, ablations | Demo 3; ablation table |
| P3 Decisions and polish | 8 to 10 | QF5/QF6, ranked trade-offs, drafts, follow-ups, evidence drawer polish, 80 questions, report, video | Demo 4; full report and write-up |

Timeline is indicative for one person at part-time pace; adjust to your budget.

## 8. Flagship demos (scripted; each maps to scenario cards)

1. **"Can we dispatch Project Alpha by 30 Nov? What is blocking?"** (QF1). Copper busbar is short. ERP says the PO arrives 20 Nov, the supplier email says 5 Dec, and the planner's Excel says 28 Nov (stale). The card shows the conflict, the rule used, the gap, the contract penalty exposure, and ranked actions: partial air expedite (feasible under the supplier agreement, fee shown) versus reallocating 200 kg from Project Gamma (which has slack, but the donor is affected).
2. **"How long can we support 25 mm MS plate for Type B projects?"** (QF2). Units differ between ERP (kg) and the stores sheet (MT), part of the stock is on quality hold per a chat message, and a second project reserves some. Output: days of cover as a range with a stated consumption basis.
3. **"Which projects are at risk in the next 30 days because of materials?"** (QF3). Ranked list, grouped by shared cause, with days to impact and penalty exposure.
4. **"Is everything fine for Delta?"** (CH10) There are two Deltas. The system asks one clarifying question. Then a question about data we do not have, which it declines with a stated reason rather than guessing.

## 9. Decision log (living)

| # | Decision | Rationale | Revisit when |
|---|---|---|---|
| D1 | Question-answering assistant, not a nightly monitoring system | Matches the real interaction (leaders ask); far smaller to build well | A proactive mode is wanted after P3 |
| D2 | Five source servers (SQL, Excel, Docs, Emails, Chat/Notes) + one calculation server | Mirrors real data landscape; keeps retrieval and arithmetic separate; small enough set to build well before widening | A source proves unnecessary or a 6th (e.g. scanned reports) is needed |
| D3 | Typed tools before free SQL | Safer and easier to evaluate | Guarded SQL in P2 if time allows |
| D4 | Planner-executor with explicit state machine; measure vs single agent | Needed for the story; avoids assuming multi-agent is better | Ablation shows no benefit **Superseded by D19** (one runtime-planning agent instead of fixed stages) |
| D5 | Synthetic world with planted challenges and hidden truth | Gives exact ground truth for scoring | Real data becomes available |
| D6 | As-of date in world config | Deterministic tests | n/a |
| D7 | Conservative verdict when conflicts unresolved | Leaders prefer a warning to a false all-clear | Evidence of excess false alarms in eval |
| D8 | React chat app as the primary UI, from P1 | The interaction is a conversation; a CLI alone undersells the product for a portfolio demo | n/a |
| D9 | Prompt-injection handling deferred | Keep scope tight for now; FR-X3's general "treat text as data" rule still applies | Revisit once core QA loop is solid, before any real deployment |
| D10 | `erp_database` stays SQLite, not MySQL | Considered switching (18 Oct session) because a MySQL client was used against the SQLite script by mistake. SQLite's file-based, zero-server nature is what makes `make data SEED=<n>` reproducible, portable and dependency-free (DR-G1, NFR-4, DEL-1's one-command setup); TR-5 already names Postgres, not MySQL, as the only sanctioned alternative. Fix was to point the tool/workflow at a SQLite file, not change the engine. | A real multi-user deployment is wanted (out of scope for v0.3, see `requirements.md` section 2) |
| D11 | Added `get_stock_bulk`/`get_reservations_bulk` to `erp_sql`, alongside (not replacing) the single-material tools in requirements.md section 8.2 | B2 baseline run on the QF1 scenario card (20 Oct session) showed a 13-line BOM already costing ~26 tool calls (one `get_stock` + one `get_reservations` per material); projects average ~100 BOM lines (section 3), so unbatched per-material calls would blow past NFR-1/NFR-2 budgets before the Planner even exists. Bulk tools take `material_ids: list[str]` (capped at 200) and return all rows in one call; single-material tools stay for targeted lookups after `find_material` | A real multi-hop Planner exists and can parallelise single-material calls cheaply instead (unlikely to remove the need - bulk still cuts raw tool-call count) |
| D12 | `tasks.py` (plain Python, argparse) replaces the `Makefile` named in section 6's repo layout and in requirements.md TR-9 | `make` is not installed on the dev machine (Windows, no Git-for-Windows MinGW variant or Chocolatey `make`) and the project avoided adding a new external tool just to get `make data`/`make setup`/`make test` working. `python tasks.py <task>` needs only the Python already in use. Also added `--seed` to `generate_erp.py`'s CLI (missing before this session) so `data --seed <n>` can satisfy DR-G1/instructions.md section 6's "`make data SEED=<n>`" promise | Development moves to a machine/CI image with `make` available and a real Makefile is wanted for cross-platform familiarity (trivial to add alongside tasks.py, since both just shell out) |
| D13 | P0 scenario-card count capped at 2 (1 QF1, 1 QF2), not the "10 scenario cards runnable" exit criterion in requirements.md section 14 | Deliberate scope call (20 Oct session): both query families are represented and exercise distinct challenge tags (QF1: CH3/CH13; QF2: CH1/CH4), enough to validate B1/B2 end to end without over-investing in hand-computed ground truth for one source type before Excel/docs/emails/calc/Planner exist. More cards are cheap to add later from the same process once there's more of the system to test them against | P1 begins and a real golden set (EV-1's 20-question target) is needed to compare B1-B3 |
| D14 | DEL-7 domain-validation interviews skipped; substituted with a self-assessment (`docs/adr/0001-domain-validation-self-assessment.md`) | No access to real operations leaders/planners during P0 (solo portfolio project). The self-assessment checks the core premise against documented industry patterns (ATP/CTP as a named ERP capability, shadow Excel trackers, reservation contention in ETO environments, etc.) rather than first-hand testimony, and says so explicitly | Any real practitioner conversation becomes available, even informally - update the ADR and this row rather than silently treating the premise as interview-validated |
| D15 | `supply_calc` built with six tools: `convert_units`, `days_between`, `explode_requirements`, `availability_waterfall`, `days_of_cover`, `contract_penalty`. Adds `days_between` and `contract_penalty` (neither in requirements.md section 8.2's list; penalty exposure is QF1's contract-terms output and percentage arithmetic is still arithmetic, FR-C1; it uses the governing terms the caller read from `doc_store`, as a schedule table or rate+cap); defers `supplier_reliability` (FR-C6, P2) and `evaluate_option`/`compare_options` (P3). Also `excel_files.read_table` takes `material_ids`/`max_rows` beyond section 8.2's signature | Day counts must come from the calculator too (instructions.md rule 1), and CH4 needs calendar vs working days stated; the QF2 window (43 days) was previously a hand-computed number in the scenario card. The deferred tools belong to phases whose sources (emails, PO history use, options) don't exist yet. Calc results carry `assumptions`/`warnings` instead of `as_of`, since the server does no retrieval and has no source date | Holiday calendars become relevant to working-day counts, or P2 starts and `supplier_reliability` is built |
| D16 | `doc_store` built with keyword search only (no embeddings), clause-aware parsing, and a per-clause status (governing / superseded_by_vN / pending) computed as the latest version in force on `as_of` that contains the clause number; `get_clauses` takes `clause`/`version`/`governing_only` beyond section 8.2's signature. Contracts generated as DOCX (originals) and PDF (Alpha's amendment) with `python-docx`/`reportlab`, parsed with `python-docx`/`pypdf` | requirements.md 8.2 asks for hybrid keyword+embedding search, but the corpus is 5 documents and embeddings add a model dependency with nothing to rank; the interface can take them later. Status is computed here, not left to the LLM, because a superseded clause cited as current is the CH8 failure; both texts are still returned so the Reconciler/answer can cite them. The server reports which text governs, it does not judge disputes between the contract and other sources | Corpus grows past a few dozen documents, or a query fails to find a clause that keyword search should have (add embeddings behind the same tool) |
| D17 | Added `erp_sql.list_projects(project_type)` and `get_open_pos_bulk(material_ids)` (and `material_id` in open-PO rows); corrected the QF1 SQL-only card's inbound figures (396.0 -> 224.9, 232.2 -> 80.1) | B2 had to fake 'Type B projects' with a fuzzy `find_project('B')`, and an agent needs an exact type filter; open POs need a bulk form for the same reason as D11. The card had used full ordered quantity as inbound, but inbound is the unreceived remainder (FR-C2; 171.1 and 152.1 had already been received) - the card's own `usable_now` figures were right, only inbound was wrong, and the YES verdict is unchanged | A scenario card's ground truth is disputed: recompute from the data and log the change here |
| D18 | Agent-facing tools cut from 30 to 20: `erp_sql` 15 -> 7 (`find_projects(query, project_type)`, `find_material`, `get_project`, `get_bom`, and `get_stock` / `get_reservations` / `get_open_pos` taking `material_ids` lists), `excel_files` 5 -> 3 (`list_workbooks`, `profile_sheet`, `read_table`); `doc_store` 4 and `supply_calc` 6 unchanged. Each server also publishes a short data guide as an MCP resource `guide://<server>` (`guide.md` beside it). Removed tools stay as plain functions in `queries.py`. Supersedes D11's single-plus-bulk pairs and the D17 `list_projects` / `get_open_pos_bulk` names | Tool-choice quality and prompt size degrade as tool lists grow; six `erp_sql` tools were single/bulk duplicates, two were schema browsers B2 called to no purpose, two were unused by any scenario. Tools should be few and task-shaped. Data meaning belongs where the data lives, so a wrong path is fixed in a guide or the rulebook, never in a coded plan (D19) | A scenario needs a hidden tool (e.g. QF4 needs `get_po_history`), or a guide stops being enough and needs retrieval |
| D19 | B4 is one agent that plans and acts at runtime from three kinds of context, with coded guardrails. Data meaning lives in per-server data guides (`guide://<server>`); company policy lives in `src/mrc/agent/rulebook.md` (versioned); the plan itself is never coded. Code only detects and checks (evidence provenance, arithmetic through `supply_calc`, disclosure of detected data-quality signals, budgets). Retired from the first B4 draft (kept at git `6138543`): the gatekeeper's entity resolution, the planner and validator, per-source workers, per-question-type calculation recipes, the `required_sources` table, and the reconciler's value-choosing rules (now `signals.py`, detection only). Supersedes D4's fixed-stage state machine | A coded plan only covers the scenarios it was written for, and a coded rule hides what the agent was told. If a path is wrong the cause is context (guide, rulebook, tool design), a missing guardrail, or the model, and each is fixed in its own layer with the error classified in the log. Failures stay diagnosable because every plan, revision, tool call and guardrail verdict is traced | The agent plans poorly on the available model (compare on a stronger one before adding structure), or a question type needs coordination no single loop handles (QF3 multi-project questions) |
| D20 | B4 agent loop built (`src/mrc/agent/agent.py`, `guardrails.py`). Three mechanics beyond what D19 listed, all generic: (1) data-tool results are tagged `[call_N]` and `supply_calc` results `[calc_N]`, and key numbers cite those tags instead of evidence ids, which the agent never sees; (2) each detected signal gets a stable id (`sig_N`, from `Signal.key`), is shown to the agent in the tool result that first revealed it, and must be disclosed by id in `submit_answer`; (3) a guardrail violation is sent back as a repair up to `max_repairs` times, after which the card goes out with confidence LOW and the problem listed. Calculation inputs must appear in an earlier result, the question or `as_of`; a key number's value must appear in the results it cites | The agent needs a handle to cite results and signals; showing signals early lets it plan around them (code still never picks a value). Tracing numbers by value is a guardrail, not a recipe, and it catches mental arithmetic without naming any tool or question | A model passes the checks by coincidence (a typed number that happens to equal some other number in a result), or `max_repairs` proves too low or too high on live runs |
| D21 | First automated scorer, `src/mrc/eval/score.py`: deterministic (no LLM judge), reads only a B4 trace and its scenario card, writes `<trace_id>.scores.json`. Checks: behaviour (answer / clarify / abstain), verdict, confidence (lower than expected is partial, higher is a fail), expected numbers and dates found on the card, superseded values absent, required-evidence recall, disclosure of detected signals, brevity (150 words). For this the agent records its final card and outcome in the `agent` stage output. Not scored yet: planted-defect recall (needs `data/truth/`), B2's free-text answers, LLM-judged metrics | One run per card is not a stable baseline (D19 notes B2 varies run to run); a script makes repeated runs comparable and every check reproducible. Reading the trace alone means a run can be re-scored when the scorer improves | A card expectation cannot be checked without tying a number to a material (small integers can match by coincidence), or B2 needs scoring too (add answer extraction) |
| D22 | B4 is split into two steps: the gathering agent (plans, retrieves, runs `supply_calc`; ends with `done_gathering`, `ask_user` or `abstain`) and a separate answer step in a fresh context (question, rulebook, signals, calculation and data results; no tools) that writes verdict, confidence, key numbers and disclosures under the same guardrails. The composer and verifier follow as before. Partly reverses D19 ("one agent"); planning stays at runtime and nothing is coded as a plan | Live runs (gemini-3.5-flash-lite, Alpha dispatch card) planned, retrieved, calculated and disclosed correctly but mis-applied the rulebook at the last step (confidence HIGH where stale data caps it at MEDIUM; headline figures not the ones the verdict rests on), after 30+ turns of context. Hypothesis: the rulebook is diluted in a long conversation and a short focused step applies it better. Not proven: three runs, one model | Compare against the single-step version on the same card, several runs each, scored with D21. If confidence and numbers do not improve, or a stronger model fixes the single-step version alone, revert to one agent |
| D23 | `supply_calc.availability_waterfall` now refuses (`invalid_input`) an active reservation row with no `project_id` when `for_project` is set; the scorer accepts usable-now plus inbound shown as one available total | A live run passed a reservation row without `project_id`, so the calculator could not tell the project's own reservation from another's and deducted it, understating availability by 54.4 kg; the same run passed no reservations for a second material, overstating it. A silent default there is a wrong number with no signal. The scorer change: the rulebook defines available as usable now plus inbound, so one total is an equivalent way to show both | An agent legitimately has reservation rows with no owner (then make `project_id` optional again and warn instead); omitted rows (the second error) remain undetected by code |
| D24 | `supply_calc.availability_waterfall` takes a list of materials (`items`, each with its own `target_uom`, stock, reservations and inbound; `needed_by` and `for_project` shared) and returns one result per material; one invalid item refuses the whole call. The single-material function stays in `calculations.py`, and the bulk one calls it per item | A live run spent 13 of its 23 gathering turns on one waterfall call per BOM line. That broke D18 (a ~100-line BOM must not cost 100 calls) and would exhaust the 40-call budget on a project of about 30 lines. Every extra turn also resends the whole conversation, so cost grows with the square of the turns | A result per material is too large to put in one tool response for a very long BOM (then split into batches), or partial results are wanted when one item is invalid |
| D25 | New signal `reservation_not_used` (`signals.detect_unused_reservations`): an active reservation retrieved for a material that no availability calculation for that material received (matched by reservation id, else quantity and holder; a reservation held by the project the calculation is for is not flagged). It is shown to the agent in the calculation result that revealed it, must be disclosed like any signal, and clears if a later calculation includes the row. Scorer: new `calculations` check (expected figures found in the calculator results, scoped to the named material, separate from what the card shows); the disclosure check counts the new signal | A live run retrieved another project's 70.3 pcs reservation and passed none to the calculator, overstating availability; the calculator cannot see a row it was never given, and the card happened not to show that material. Detection stays code, the choice stays the agent's (D19). A wrong figure that the card does not display is still a wrong calculation | Flagging is noisy (agents legitimately leave rows out, for example after deduplicating), or other inputs get omitted the same way (stock, inbound rows) and need their own signal |
| D26 | The answer step marks the one key number that answers the question (`headline: true`; required when the verdict is N/A, at most one otherwise). It becomes the composer's `must_state`, and the verifier refuses a headline that does not state that figure (numerically, whatever the formatting), sending the composer back with the exact reason; the template fallback leads with it. Scorer: a `headline` check for cards that name `expected.answer_figure`; the penalty card now does (`penalty_inr`) | A live run on the penalty card answered correctly in its key numbers (INR 480,000) but its headline said the penalty was INR 24,000,000, the contract value. The verifier only checks that a number exists in some result, and the scorer found the right figure among the key numbers, so neither saw a card whose headline contradicted it | A headline legitimately needs no single figure (a yes/no question with several decisive numbers: then leave none marked), or a model states the figure but attaches it to the wrong thing, which presence alone cannot catch |
| D27 | **Built (tests pass; not yet run live).** The plan names its sources (`record_plan(sources, steps)`, each with a reason), and only the planned sources' tools plus `supply_calc` are exposed to the gathering agent; a call outside them is refused until `update_plan` adds the source. The answer step may return `insufficient` with a `missing` list; the gaps go back to the gathering agent, which repairs the plan and calls only the additional tools; bounded by `max_gap_rounds` (2), after which the answer is given at LOW confidence with the gaps under `not_verified`. A rulebook line (policy, no tool names) tells the agent to check every source that holds the same fact. `LLM_PLANNER_MODEL` (optional, default the same as `LLM_MODEL`) selects a stronger model for the planning turns only (the first turn, and the turn after a gap report); every other turn uses `LLM_MODEL`. First live run (card 3) added two prompt rules (a-v5, an-v5): a source is named only for a fact the question needs from it, and a calculation answers the question only if its inputs are the items the question is about (it had headlined a cover figure computed on another material variant). Design: `docs/design/b4-pipeline.md` | Live runs on cards meant for one source still opened others, the tool list is re-sent each turn, and the plan was free text that constrained nothing. A source chosen up front is traceable and scorable; narrowing cuts tokens; the gap loop is the net under under-planning. The plan is still the agent's choice each time (D19 stands: no coded plans) | After building: tokens per run, sources-planned vs required evidence, gap rounds used, and whether weaker models under-plan |
| D28 | A key number's `text` must be the figure as a person would say it (`"113.2 days"`, `"INR 480,000"`): the guardrail refuses text over 40 characters or containing braces, brackets or quotes, and the answer prompt (an-v7) says so | A live card-3 run set the headline key number's text to a whole calculator result object; the composer was refused twice for not stating it and the template fallback printed the JSON as the headline (the scorer still passed it, because the right figure was inside) | If a legitimate figure needs more than 40 characters, or the template fallback is still seen printing raw values |
| D29 | `supply_calc.availability_waterfall` (bulk) refuses a reservation or inbound row that carries no `material_id` or carries another material's, naming the row (`invalid_input`); a stock row may omit it (a sheet row can) but if present it must match | A live card-3 run copied another variant's open purchase order (683.5 kg, MAT-0201) into MAT-0211's availability, giving a 175.2-day upper bound the data does not support; the agent had dropped the `material_id` field when copying, and the provenance guardrail only checks that a number appears in some result, not whose it is. Same pattern as D23 (ownerless reservation) | Agent runs show the agent stripping or mislabelling `material_id` often enough to cost calls (then the tool description or a repair message needs work), or sheet-derived stock rows turn out to need the same check |
| D30 | The ERP generator plants two shortages (DEF-005, DEF-006, `ch_tag: shortage`) after every random draw: on the last project that has a BOM, for the first two materials that no other project uses and that have an open PO line, usable stock is cut to 40% of the requirement (no holds; split 50/30/20 over the stores). With the default seed this is Gamma's MAT-0204 and MAT-0205; the PO for MAT-0204 arrives long after dispatch, the one for MAT-0205 one day after | Ground truth from SQL showed every BOM line of Alpha, Beta and Gamma covered by stock alone, so every readiness question answered YES and a system that always says YES would score well. No new random draws, so nothing else moves: a before/after diff of all 15 tables and the three workbooks changed only those six stock rows and nine sheet cells; the four existing cards are unaffected (their projects do not use these materials) | A card needs a shortage the world does not have (AT RISK needs supplier-date evidence, which comes with the emails source in P2) |
| D31 | Golden set grown from 4 to 12 cards: dev 6, val 3, holdout 3. New: Gamma dispatch (NO, two blockers, a trap each), Beta dispatch with the stores sheets (YES, three traps), cable-gland runway for Type C (short: 6.0 days), gasket-sheet runway for Type A (an empty BOM caveat), Gamma penalty (full-week rounding), and three adversarial cards (unknown project, empty BOM, ambiguous scope). Card fields added: `clarify_expected`; an abstaining card also accepts an answer with verdict CANNOT DETERMINE (and a question if `clarification_ok`); adversarial cards are scored on behaviour alone. The scorer now reads B1/B2 free text (verdict from the first sentence, figures anywhere, a trailing `?` is a clarification; confidence and disclosure `na`), and `python -m mrc.eval.compare` prints the card-by-system table with summaries by split, family or challenge (holdout shown only in aggregate unless asked). `tests/test_scenario_cards.py` recomputes the cards' key figures from the data | P1 needs 20 cards and a first B1-B4 table. 12 is what this seed supports with distinct behaviour per card (the world has 4 projects, 25 materials, 3 reservations); the remaining 8 are better added once the table shows where the systems differ, and after emails/chat (P2) bring AT RISK cases. The free-text reading is a heuristic and is the weakest link of the comparison, so it is stated wherever the numbers are shown | After the first full B1/B2/B4 runs: whether the heuristic misreads answers, which cards separate the systems, and what to add next |

## 10. How to use these files
- `requirements.md`: the contract. Cite IDs (for example FR-R2, CH7) in tickets and commits.
- `project.md`: story, architecture, plan. Update the decision log when a choice changes.
- `instructions.md`: rules for building. Load it first in each development session.

## 11. Portfolio checklist
- [ ] README opens with the real problem and a 60-second demo GIF
- [ ] `make setup && make data && make demo` works from a clean clone
- [ ] Four flagship demos scripted and reproducible
- [ ] Evaluation report with baselines, ablations, confidence intervals, failure analysis
- [ ] "What did not work" section, with evidence
- [ ] Domain interview notes and the changes they caused
- [ ] Short video and write-up
