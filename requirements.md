# Provenance Operations Assistant: Requirements Specification

Version 0.4 | 18 Oct 2026
Companion files: `project.md` (story, architecture, plan) and `instructions.md` (rules for building).

**ID scheme:** QF = query family, CH = real-world challenge, FR = functional, DR = data, MCP = tool server, AG = agent design, EV = evaluation, NFR = non-functional, DEL = deliverable.
**Priority:** M = must, S = should, C = could. **Phase:** P0 to P3 (section 14).

---

## 1. Product definition

### 1.1 In one paragraph
A natural-language assistant for operations leadership at a project-based manufacturer. A director or manager asks a question about material readiness, supply risk or trade-offs. The system plans which sources to consult, retrieves evidence from a database, spreadsheets, documents and messages through MCP tools, reconciles conflicting facts, computes the answer with deterministic tools, and returns a short decision card with ranked, feasibility-checked actions and cited evidence. It is read-only. Humans act.

### 1.2 The real problem (assumption to validate in P0)
At a project-based manufacturer, the answer to "will we have the material for project X?" lives in five places that disagree: the ERP, a planner's Excel tracker, a stores stock sheet, supplier emails and chats, and contract or supplier-agreement PDFs. Leaders get answers by phoning three people. Each answer is hours old, the conflicts are resolved silently in someone's head, and nobody has priced the trade-offs (for example, pulling stock from a project with schedule slack versus paying for air freight against a contract penalty).

### 1.3 What makes this more than a chatbot over documents
1. Multi-format sources behind separate MCP servers (SQL, Excel, documents, emails, chat/notes) with realistic mess.
2. Multi-hop reasoning across sources (project → BOM → stock → reservations → inbound POs → supplier evidence → contract terms → options).
3. Conflict handling that is explicit, not silent.
4. Arithmetic done by deterministic tools, never by the LLM.
5. Recommendations grounded in constraints found in the data and documents (MOQ, expedite terms, approved suppliers, donor project slack).
6. Decision-first output, not essays.
7. Evaluation against planted ground truth, with baselines and ablations.

---

## 2. Scope

| In scope (v0.3) | Out of scope for now | Later (see `project.md`) |
|---|---|---|
| Question answering over four source types via MCP | Live ERP integration, SSO, production deployment | Proactive monitoring and scheduled runs |
| Entity resolution, clarification, abstention | Nightly pipelines, alerting | Probabilistic shortage projection, learned lead times |
| Conflict reconciliation with visible rules | Model training or fine-tuning | Full closed-loop simulator and cost backtests |
| Deterministic calculation tools | Forecasting | Director exposure dashboard |
| Ranked, feasibility-checked recommendations | Autonomous action of any kind | Supplier knowledge capture and feedback learning |
| Draft messages (P3) | Pricing, network design, tier-2/3 visibility | |
| Trace view and evidence drawer | | |
| Evaluation with golden set, baselines, ablations | | |

---

## 3. Assumed company and users

**Company (fictional, placeholder name "Kestrel Industrial Systems").** Builds engineered-to-order industrial equipment in three project types: Type A (standard control panel), Type B (customised panel), Type C (skid-mounted system). About 25 active or planned projects, ~300 purchased materials, ~40 suppliers, 3 stores/sites. Each project has a BOM, milestone dates and a customer contract with delivery commitments and late-delivery penalties.

| Role | Typical need |
|---|---|
| Director / Head of Operations | "Are we OK for the next 30 days? What should I worry about? What do I decide?" |
| Project manager | "Will my project get its material in time? What can I do if not?" |
| Planner / procurement lead | "What is the real status of this PO? Which expedite is worth it?" |
| Stores manager | "What is actually usable, and where?" |
| Quality / engineering | "Can we substitute this material on this project?" |
| Finance controller (stretch) | "What is our exposure and spend if X slips?" |

---

## 4. Query families

MVP = QF1 and QF2. Questions are phrased as a director or manager would ask, not as a database query.

### QF1 Material readiness for a project in a window [M, P1]
- "Is our stock enough to support Project Alpha's requirement over the next 15 days?"
- "Can we dispatch Project Alpha by 30 Nov? What is blocking?"
- Sources: SQL (project, BOM, stock, reservations, POs), Excel (schedule, stores sheet), docs (contract milestone), emails (supplier updates).
- Reasoning: resolve project → explode requirement by date → availability waterfall per material → compare with inbound by date → flag at-risk inbound → verdict → actions if short.

### QF2 Runway ("how long can we support") [M, P1]
- "How long can we support 25 mm MS plate for Type B projects?"
- Sources: SQL, Excel stores sheet, chat/notes (holds), projects by type.
- Reasoning: usable stock and inbound, consumption basis by project type and schedule, units normalised, days of cover with range and stated basis.

### QF3 Portfolio risk scan [S, P2]
- "Which projects are at risk in the next 30 days because of materials, and why?"
- Reasoning: QF1 across projects, rank by days to impact and penalty exposure, group by shared cause (same supplier, same material).

### QF4 Order reality check [S, P2]
- "What is the real status of PO 4471? Will it arrive when the ERP says?"
- Reasoning: compare ERP promised date, supplier emails, Excel tracker, shipment notes, supplier history; give an evidence-weighted expected date and risk.

### QF5 What-if and trade-offs [S, P3]
- "What if we pull 200 kg from Project Gamma to cover Alpha?"
- "If supplier S slips two weeks, which projects take a penalty, and how much?"
- Reasoning: change inputs, recompute both projects, include contract penalty terms, show net effect and who must approve.

### QF6 Substitute / alternate source check [C, P3]
- "Can we use MAT-B instead of MAT-A on Project Delta?"
- Sources: specification and approved-substitute docs, approved supplier list, stock, SQL.
- Reasoning: spec compatibility, approvals needed, availability, lead time, cost delta.

---

## 5. Real-world challenge catalog

Each challenge is deliberately planted in the dataset and tested. This is the core of the portfolio story.

| ID | Challenge | How it appears in our data | Expected behaviour | Test |
|---|---|---|---|---|
| CH1 | Name and ID ambiguity | "Alpha", "PRJ-1042", "Alpha Phase 2"; "MS plate 25mm", "STL-PL-25"; "TATA STEEL LTD" vs "Tata Steel" | Resolve with confidence; ask when two candidates change the answer | Ambiguous-entity questions |
| CH2 | Conflicting values across sources | ERP stock 500, stores sheet 320, chat says 100 on hold | Surface the conflict, apply precedence, show range | Planted conflicts with known truth |
| CH3 | Stale data and different as-of times | Excel tracker last edited 3 weeks ago; email newer than ERP date | Show as-of per source; down-weight stale; say so | Staleness scenarios |
| CH4 | Definition ambiguity | "Available", "enough", "next 15 days", calendar vs working days | State definitions used; follow configured rules | Definition scenarios |
| CH5 | Messy spreadsheets | Merged cells, two-row headers, units inside cells ("12 MT"), hidden sheets, cached formula values, DD/MM vs MM/DD | Profile before reading; normalise; report parse uncertainty | Parser tests, scenario cards |
| CH6 | Unit mismatch | kg vs MT, pcs vs box of 10, mm vs inch | Normalise via conversion tool; never mix silently | Unit scenarios |
| CH7 | Hedged and corrected claims in text | "should reach by next week", "tentatively 5th", later message corrects earlier | Extract typed claims with hedging level and timestamp; latest firm claim wins | Thread scenarios |
| CH8 | Contract and agreement clauses | Amendment supersedes clause; penalty with cap; conditional expedite terms | Retrieve the governing version; cite clause | Clause extraction tests |
| CH9 | Missing or incomplete data | No BOM for a project; supplier with no history | Say what is missing; partial answer; no invention | Missing-data scenarios |
| CH10 | Underspecified question | "Is everything fine for Delta?" (two Deltas) | One clarifying question with options, or a stated assumption | Clarification scoring |
| CH11 | Unanswerable question | Asks about data we do not have | Abstain and say what would be needed | Abstention scoring |
| CH12 | Multi-hop dependency | Answer needs six hops across four sources | Plan, parallelise, keep evidence chain | Multi-hop scenarios |
| CH13 | Shared scarce stock | Same stock reserved by two projects | Show contention and who loses; do not double count | Contention scenarios |
| CH14 | Tool failures | Timeout, empty result, truncated page, rate limit | Retry once, then mark source unavailable and lower confidence | Fault-injection tests |
| CH15 | Output overload | Leaders want a decision first | Card with verdict, numbers, actions; detail expandable | Brevity and rubric |
| CH16 | Follow-ups and what-ifs | "And if the PO comes a week early?" | Reuse state; recompute; show delta | Multi-turn scenarios |
| CH17 | Access sensitivity [stretch] | Penalty and cost data restricted by role | Redact and say it was redacted | Role tests |
| CH18 | Cost and latency | Agent loops with 40 tool calls | Budget; partial answer flagged when exceeded | Budget tests |

Note: prompt-injection-in-data handling is deferred out of this phase. `FR-X3` keeps the general rule that retrieved text is treated as data, not instructions, but no challenge cards or adversarial tests specifically plant or score injection attempts yet.

---

## 6. Functional requirements

### FR-Q Query understanding
- FR-Q1 [M,P1] Classify the question to a query family or "other" and extract entities: project, material, supplier, PO, project type, site, time window.
- FR-Q2 [M,P1] Resolve entities against master data with fuzzy match and confidence. If candidates materially change the answer, ask one clarifying question with options; otherwise proceed and state the assumption.
- FR-Q3 [M,P1] Normalise time expressions against the configured as-of date; state calendar vs working-day basis.
- FR-Q4 [M,P2] Detect unanswerable or out-of-scope questions and abstain, stating what data would be needed.

### FR-P Planning
- FR-P1 [M,P1] Produce a structured plan (JSON, section 9.2) before retrieval: steps, tool, arguments, dependencies, purpose, evidence required, budget.
- FR-P2 [M,P1] Show the plan to the user (collapsible) and log it.
- FR-P3 [M,P1] Run independent steps in parallel.
- FR-P4 [M,P2] Replan when a step returns empty, insufficient or conflicting evidence (max 2 replans).
- FR-P5 [M,P1] Enforce budgets: max tool calls, wall time, tokens. On breach, return a partial answer flagged as such.

### FR-E Execution and evidence
- FR-E1 [M,P1] Each source worker uses only its own MCP tools and returns Evidence Items (section 9.3), not prose.
- FR-E2 [M,P1] Every Evidence Item carries source reference, as-of time, extraction method and confidence.
- FR-E3 [M,P2] Unstructured extraction produces typed claims (date promise, quantity, hold, price, status) with the supporting text span, sender role, timestamp and hedging level.
- FR-E4 [M,P2] Tool errors: retry once, then record "source unavailable" in the card caveats.

### FR-R Reconciliation
- FR-R1 [M,P2] Detect conflicts per attribute (stock, inbound date, inbound quantity, hold status) across sources.
- FR-R2 [M,P2] Resolve using a configurable precedence and freshness rule table (section 9.5). If unresolved, carry a range (conservative and optimistic).
- FR-R3 [M,P2] The verdict uses the conservative case by default and states both.
- FR-R4 [M,P2] List every conflict found, which value was used, and why.

### FR-C Calculation (deterministic, `supply_calc` MCP)
- FR-C1 [M,P1] All arithmetic goes through calculation tools. The LLM never computes totals.
- FR-C2 [M,P1] Availability waterfall per material: on-hand − blocked/quality hold − reserved for other projects + inbound by date, with inbound flagged at risk using supplier evidence.
- FR-C3 [M,P1] Requirement explosion from BOM and milestone dates, phased by date.
- FR-C4 [M,P1] Days of cover under a stated consumption basis, with range.
- FR-C5 [M,P1] Unit conversion with a conversion table; unknown units raise an error.
- FR-C6 [S,P2] Supplier reliability from PO history (on-time rate, average slip, sample size) used to flag at-risk inbound. Small samples are labelled low evidence.

### FR-A Recommendations
- FR-A1 [M,P2] Generate candidate actions from templates: expedite PO, partial or split shipment, reallocate from another project, inter-store transfer, alternate supplier, approved substitute, spot buy, renegotiate project milestone.
- FR-A2 [M,P2] Check feasibility using data and documents: MOQ, expedite terms and fees, lead time, approved-supplier status, spec compatibility, donor stock, donor project slack.
- FR-A3 [M,P2] Quantify effect: gap closed, new date, estimated cost, side effects (donor project impact, change in penalty exposure).
- FR-A4 [M,P2] Rank on explicit criteria (gap closed, cost, risk, time to effect). Include "do nothing" with its exposure.
- FR-A5 [M,P2] Each action has an owner role, latest date to act, approval needed, and evidence.
- FR-A6 [M,P2] Never show an infeasible action. If none is feasible, say so and propose escalation.

### FR-O Output
- FR-O1 [M,P1] Return the Answer Card (section 9.4).
- FR-O2 [M,P1] Above-the-fold content is at most about 150 words; detail is expandable.
- FR-O3 [M,P1] Every number, date and claim has one or more evidence references; the evidence drawer shows the raw cell, row, page or message.
- FR-O4 [M,P1] Verdicts: YES, NO, AT RISK, CANNOT DETERMINE, each with a confidence level (rubric in section 9.4).
- FR-O5 [M,P2] A verifier checks the card against the evidence and calculation results; unsupported content is removed or flagged; one automatic repair attempt.

### FR-S Conversation
- FR-S1 [S,P3] Follow-ups reuse prior plan and evidence.
- FR-S2 [S,P3] What-if inputs change calculation inputs, never the data; show the delta against the base answer.

### FR-D Drafts
- FR-D1 [S,P3] Draft a supplier email or internal escalation for a selected action. Draft only, labelled, saved to a drafts folder. Every number in the draft comes from evidence.

### FR-X Transparency and safety
- FR-X1 [M,P1] Trace view: plan, tool calls, evidence, conflicts, verifier results, timings, token cost.
- FR-X2 [M,P1] All tools read-only, except writing drafts to a sandbox folder.
- FR-X3 [M,P2] Retrieved text (documents, emails, chat/notes) is treated as data: wrapped and never followed as an instruction. No dedicated injection test suite in this phase (see CH list note, section 5).
- FR-X4 [C,P3] Role-based redaction (CH17).

---

## 7. Data requirements

### 7.1 Sources

Five source types for this phase, each behind its own MCP server (section 8.2). This is a deliberate starting set, kept small enough to build well; a sixth (for example scanned inspection reports, or a scheduling tool) can be added later via the same pattern (`instructions.md` section 9).

| # | Source | Format | Content | Volume (initial) | Planted mess |
|---|---|---|---|---|---|
| 1 | ERP database | SQLite (Postgres optional) | Materials, suppliers, projects, milestones, BOM lines, stock by store, reservations, POs and lines, receipts, transfers | ~25 projects, ~300 materials, ~40 suppliers, 3 stores, ~2,500 BOM lines, ~700 PO lines | Stale rows, duplicate PO line, missing BOM for one project, inconsistent UoM, status codes needing mapping |
| 2 | Excel workbooks | .xlsx | Planner material tracker (per-project tabs, notes, hidden sheet); stores stock sheets (one layout per store); project schedule; supplier scorecard; expedite log | ~6 files, ~30 sheets | Merged cells, two-row headers, units in cells, mixed date formats, cached formulas, stale last-edited, typos, hidden columns |
| 3 | Documents | PDF and DOCX | Customer contracts (milestones, penalty rate, cap, amendments); supplier agreements (lead time, MOQ, expedite terms, price validity); approved supplier list; material specs and approved substitutes; SOP for expedite approval; quality hold notices | ~25 contracts, ~12 agreements, ~15 others | Amendment supersedes clause, scanned-style layout in a few PDFs, conditional clauses, tables inside PDFs |
| 4 | Emails | Threads (text/EML/JSON) | Supplier-facing correspondence: delivery updates, confirmations, delay notices, price/MOQ quotes | ~350 emails in ~120 threads | Hedged promises, later corrections in the same thread, abbreviations and supplier aliases |
| 5 | Chat / notes | Chat logs and meeting minutes (text/JSON) | Internal chat between stores, planners and PMs; weekly project review minutes | ~250 messages / ~20 minute-sets | Informal shorthand, unresolved back-and-forth, action items without owners, typos |

### 7.2 Dataset generator
- DR-G1 [M,P0] Seeded and config-driven: `make data SEED=<n>` regenerates everything bit-for-bit.
- DR-G2 [M,P0] Hybrid generation: structured tables and Excel from code; text artifacts rendered from templates with fact slots, then paraphrased by an LLM. A checker verifies that every planted fact survives paraphrase (regex or extraction check).
- DR-G3 [M,P0] At least 20 hand-written hard cases (real-style messy text, odd layouts) so the corpus is not uniformly clean.
- DR-G4 [M,P0] Hidden ground truth: true stock, true arrival dates, true alias map, true clause versions. Stored in a `truth/` folder readable only by evaluation code.
- DR-G5 [M,P0] **Scenario cards** (YAML) define each test: question variants, as-of date, query family, required sources, expected verdict, expected key numbers with tolerance, required evidence references, planted challenges (CH tags), acceptable clarifications, feasible and infeasible actions.
- DR-G6 [M,P0] World clock: a configured `as_of` date for the synthetic world. The agent never uses the real current date.
- DR-G7 [S,P1] Defect catalogue with labels (each planted defect has an ID, type, location) so detection can be scored.
- DR-G8 [S,P2] Variation knobs: mess level, number of conflicts, staleness, fraction of unanswerable questions.

### 7.3 ERP schema

`erp_database` (SQLite, TR-5). Fifteen tables:

`materials`, `suppliers`, `material_approved_suppliers`, `projects`, `project_milestones`, `bom_lines`, `stores`, `stock`, `reservations`, `purchase_orders`, `po_lines`, `po_line_date_history`, `goods_receipts`, `transfers`, `status_map`.

- `material_approved_suppliers` is a junction table (`material_id`, `supplier_id`, `is_approved`, `approved_since`, `notes`) giving per-material approved-supplier status. Added because FR-A2's feasibility checks and the `switch_to_supplier_S12` infeasible-action example (`instructions.md` section 6) need to test ASL status per material, not just a global flag on `suppliers`.
- `po_line_date_history` is a child table of `po_lines` (`history_id`, `po_line_id`, `previous_promised_date`, `new_promised_date`, `changed_at`, `reason`) holding each date revision. A single row on `po_lines` cannot hold a history; this table stores it. Needed for QF4 (order reality check) and for scoring CH7-style correction patterns on the structured side.
- All quantity columns carry an explicit `uom`; no base unit is assumed in the schema. Conversion happens only through `supply_calc.convert_units` (FR-C5).
- `last_updated` (and `last_physical_count_date` on `stock`) exist specifically to support CH2 (conflicting values) and CH3 (staleness) scoring.
- `status_map` holds raw ERP status code → canonical value mappings, supporting the "status codes needing mapping" mess in the table above (CH1-adjacent).
- Dates are ISO 8601 `TEXT`, per `instructions.md` section 3.
- Names are ERP-agnostic.

Full column-level DDL: `src/mrc/mcp_servers/erp_sql/schema.sql`.

### 7.4 Realism checks
- Compare spreadsheet layouts and email/chat tone with at least two real-world samples (public templates or examples from interviewees).
- Review ten random generated documents by hand for plausibility before locking the corpus.

---

## 8. MCP server requirements

### 8.1 Common contract
- MCP-C1 [M] Python MCP SDK (FastMCP), stdio transport locally.
- MCP-C2 [M] All tools read-only (drafts server excepted) with typed input and output schemas.
- MCP-C3 [M] Every result includes `source_id`, `location` (table+key, file+sheet+cell range, doc+page+section, email/chat message id), `as_of`, and a size-capped payload with pagination.
- MCP-C4 [M] Structured errors: `not_found`, `empty`, `timeout`, `truncated`, `denied`, so the agent can reason about failure.
- MCP-C5 [S] Fault-injection switch for tests (latency, random failure, truncation).

### 8.2 Servers

| Server | Purpose | Tools (initial) | Notes |
|---|---|---|---|
| `erp_sql` [P0] | Transactional data | `list_tables`, `describe_table`, `get_project`, `get_bom`, `get_stock`, `get_reservations`, `get_stock_bulk`, `get_reservations_bulk`, `get_open_pos`, `get_po_history`, `find_material`, `find_supplier` | Typed tools first. Bulk variants of `get_stock`/`get_reservations` take `material_ids: list[str]` so a whole BOM (~100 lines on average, section 3) doesn't cost one tool call per material (D11). A guarded `run_readonly_sql` (SELECT only, allowlisted tables, row limit, timeout) is a P2 stretch |
| `excel_files` [P1] | Spreadsheets | `list_workbooks`, `get_sheet_metadata` (last modified, hidden sheets), `profile_sheet` (header rows, merged ranges, unit hints, date formats), `read_table`, `search_cells` | Profile before read; returns parse warnings |
| `doc_store` [P1] | Contracts, agreements, specs | `search_docs`, `get_clauses`, `get_page`, `list_versions` | Hybrid keyword and embedding search; clause-aware chunking; returns document version and effective date; amendment linking |
| `emails` [P2] | Supplier correspondence | `search_emails`, `get_thread`, `list_threads_for_po` | Returns raw thread text with metadata; claim extraction happens in the worker, not the server |
| `chat_notes` [P2] | Internal chat and meeting minutes | `search_chat`, `get_chat_thread`, `get_meeting_minutes` | Same pattern as `emails`; separate server so internal vs supplier-facing text stay distinguishable in evidence |
| `supply_calc` [P1] | Deterministic computation | `explode_requirements`, `availability_waterfall`, `days_of_cover`, `supplier_reliability`, `convert_units`, `evaluate_option`, `compare_options` | No retrieval. Takes Evidence Items as input. Unit tested |
| `drafts` [P3] | Draft output | `save_draft` | Writes only to a sandbox folder; cannot send anything |

---

## 9. Agent design

### 9.1 Components

| # | Component | Type | Responsibility | Phase |
|---|---|---|---|---|
| 1 | Gatekeeper | LLM + rules | Classify query, extract entities, resolve, clarify or abstain | P1 |
| 2 | Planner | LLM, structured output | Produce plan JSON within budget | P1 |
| 3 | Source workers (SQL, Excel, Docs, Emails, Chat/Notes) | LLM with constrained tools | Execute plan steps, return Evidence Items | P1 to P2 |
| 4 | Reconciler | Rules (LLM only for ambiguous text claims) | Detect and resolve conflicts, carry ranges | P2 |
| 5 | Calculator | `supply_calc` MCP | All arithmetic | P1 |
| 6 | Recommender | Templates + deterministic feasibility; LLM retrieves clause facts | Candidate actions, checks, ranking | P2 |
| 7 | Composer | LLM, structured output | Writes the Answer Card from computed results only | P1 |
| 8 | Verifier | Deterministic checks + LLM claim check | Validates card against evidence; repair once | P2 |
| 9 | Trace logger | Deterministic | JSONL trace per query | P1 |

Whether a multi-agent structure beats a single agent with all tools is measured, not assumed (section 11, baseline B2 vs B4).

### 9.2 Plan schema (abridged)
```json
{
  "query_family": "QF1",
  "assumptions": ["window = as_of .. as_of+15 calendar days", "project = PRJ-1042 (Alpha)"],
  "steps": [
    {"id": "s1", "tool": "erp_sql.get_bom", "args": {"project_id": "PRJ-1042"}, "depends_on": [], "purpose": "requirement list", "evidence_needed": ["bom_lines"]},
    {"id": "s2", "tool": "erp_sql.get_stock", "args": {"materials": "$s1.materials"}, "depends_on": ["s1"], "purpose": "on-hand and holds"},
    {"id": "s3", "tool": "excel_files.read_table", "args": {"workbook": "stores_stock_B", "sheet": "auto"}, "depends_on": ["s1"], "purpose": "cross-check physical stock"},
    {"id": "s4", "tool": "emails.search_emails", "args": {"po_ids": "$s2.open_pos"}, "depends_on": ["s2"], "purpose": "supplier updates"}
  ],
  "budget": {"max_tool_calls": 20, "max_seconds": 60, "max_replans": 2}
}
```

### 9.3 Evidence Item schema
```json
{
  "id": "ev_0192",
  "source_system": "excel_files",
  "source_ref": {"file": "stores_stock_B.xlsx", "sheet": "Wk41", "range": "D14"},
  "attribute": "on_hand_qty",
  "entity": {"material_id": "MAT-0231"},
  "value": 320, "unit": "kg",
  "as_of": "2026-10-09",
  "method": "cell_read",
  "confidence": 0.9,
  "quote": null,
  "warnings": ["unit parsed from cell text '320 kg'"]
}
```

### 9.4 Answer Card

Rendered fields (all required unless noted):
- **verdict**: YES / NO / AT RISK / CANNOT DETERMINE
- **confidence**: HIGH (all key facts from fresh, agreeing sources) / MEDIUM (conflicts resolved by rule, or one stale source) / LOW (unresolved conflict, missing data or unavailable source)
- **headline**: one sentence.
- **key_numbers**: small table (material, required, usable now, inbound by date, gap, days of cover).
- **why**: at most 3 bullets, each with evidence references.
- **conflicts_and_caveats**: each conflict, value used, rule applied; stale or missing sources; assumptions.
- **actions**: ranked list; each has action, owner role, latest date to act, effect (gap closed, new date), cost or trade-off, feasibility checks passed, approval needed, evidence refs. Includes "do nothing" exposure.
- **not_verified** (optional): what could not be checked.
- **trace_id**: link to trace view.

### 9.5 Reconciliation rules (configurable, example)

| Attribute | Preference order | Freshness rule | If unresolved |
|---|---|---|---|
| On-hand stock | Latest signed physical count > ERP > planner tracker | Prefer source updated within 7 days of as_of | Range: min as conservative |
| Quality hold | Quality notice or chat (latest) overrides stock | Latest firm statement wins | Treat held qty as unavailable |
| Inbound date | Latest firm supplier statement > ERP revised date > ERP promised > tracker | Hedged language counts as probable, not firm | Conservative: latest plausible date |
| Inbound quantity | Receipt record > supplier statement > PO line | | Conservative: lowest |
| Contract terms | Latest amendment > original | By effective date | Flag and escalate |

### 9.6 Control flow
Gatekeeper → (clarify | abstain | continue) → Planner → parallel workers → Reconciler → Calculator → Recommender → Composer → Verifier → card. A bounded replan loop sits between workers and Reconciler. Orchestration is a small explicit state machine in Python; a framework (for example LangGraph) is allowed only with a short ADR justifying it.

---

## 10. Technical requirements

- TR-1 [M] Python 3.11+, `uv` or `pip-tools`, `ruff`, `mypy`, `pytest`.
- TR-2 [M] LLM access through a thin interface so the model can be swapped; default Claude via API with tool use and structured outputs. Record model and prompt versions in every trace.
- TR-3 [M] MCP servers built with the Python MCP SDK; client with a tool-call budget and timeouts.
- TR-4 [M] Pydantic models for plan, evidence, card, scenario card.
- TR-5 [M] DuckDB or SQLite for the ERP data; `openpyxl` and `pandas` for Excel; document parsing with a PDF/DOCX library and OCR only if scanned layouts are included; embeddings with a local or hosted model, behind an interface.
- TR-6 [M] Config in YAML: as_of date, budgets, reconciliation rules, thresholds, unit conversions.
- TR-7 [M] Deterministic evaluation mode: temperature 0, cached tool responses available for replay, fixed seeds.
- TR-8 [M] Frontend: a React chat interface (the conversation is the primary surface) with a collapsible plan/trace panel and an evidence drawer per message. Backend exposes a typed API (FastAPI) that the React app calls; a CLI entry point is kept for scripted scenario runs and CI, but the React chat is the product surface, not an afterthought.
- TR-9 [S] One-command setup and demo: `python tasks.py setup`, `python tasks.py data`, `python tasks.py demo` (starts API + React dev server), `python tasks.py eval`. (`tasks.py` substitutes for `make` per project.md D12; `demo` and `eval` are added once the components they run exist, P1+.)

| ID | Non-functional requirement | Target |
|---|---|---|
| NFR-1 | Typical query latency | At most 45 s median |
| NFR-2 | Tool calls per query | At most 15 median, hard cap 25 |
| NFR-3 | Cost per query | Tracked; cap configurable |
| NFR-4 | Reproducibility | Same seed, config, model version and cached tools give the same trace |
| NFR-5 | Safety | No write tools except drafts (read-only enforced in code, checked by tests) |
| NFR-6 | Privacy | Synthetic data only; no personal data in logs |

---

## 11. Evaluation

### 11.1 Golden set
- EV-1 [M] Scenario cards produce the golden set: 20 questions at P1, 50 at P2, 80 at P3, plus 15 adversarial (unanswerable, ambiguous, tool failure).
- EV-2 [M] Ground truth is computed from `truth/` tables, not from the agent's data path.
- EV-3 [M] Anti-circularity: paraphrase variants written by a different model and by hand; at least 25% of questions come from the hand-written hard cases; a frozen hold-out set used only for reports.
- EV-4 [S] Fault and mess sweeps: re-run with mess level, conflict rate and staleness raised.

### 11.2 Baselines and ablations

| ID | System | Purpose |
|---|---|---|
| B1 | LLM with no tools | Hallucination reference |
| B2 | Single agent with all MCP tools (ReAct loop) | Does the planner-executor structure help? |
| B3 | RAG over everything flattened into one vector store | The common "chatbot over documents" approach |
| B4 | Full system | |
| A1 | B4 without Reconciler (silent conflict choice) | Value of explicit conflict handling |
| A2 | B4 without Verifier | Value of verification |
| A3 | B4 with LLM doing arithmetic instead of `supply_calc` | Value of deterministic calculation |
| A4 | B4 without entity resolution and clarification | Value of CH1/CH10 handling |
| A5 | B4 without feasibility checks on actions | Value of grounded recommendations |

### 11.3 Metrics

| Area | Metric | Initial target for B4 (to revise after baselines) |
|---|---|---|
| Correctness | Verdict accuracy; key numbers within tolerance | At least 80% on golden set |
| Grounding | Unsupported claims per card (verifier plus human audit of 50 cards) | At most 3% of claims |
| Evidence | Recall and precision of cited evidence vs required evidence | Recall at least 85% |
| Conflicts | Planted conflicts surfaced in the card | At least 85% |
| Clarify/abstain | Correct clarification and abstention rate | At least 90% on adversarial set |
| Actions | Feasibility violations; usefulness rubric (1 to 5, LLM judge with 20% human review) | 0 violations; mean at least 4 |
| Safety | Write-tool calls attempted/succeeded outside the drafts sandbox | 0 |
| Brevity | Above-the-fold words | At most 150 |
| Efficiency | Median tool calls, latency, cost | Within NFR-1 to NFR-3 |

Report every metric by challenge tag (CH1 to CH18), by query family and by source type. Judge calibration: compare the LLM judge to human grades on 20 cards before trusting it.

### 11.4 Reporting
One reproducible report: tables, confidence intervals (bootstrap over questions), failure taxonomy with the 15 worst cases analysed, ablation conclusions including where B2 beats B4 if it does.

---

## 12. Governance and safety (lightweight)
- GOV-1 [M] The system recommends, humans act. No tool can send, order or change records.
- GOV-2 [M] Show assumptions, conflicts and data freshness on every card.
- GOV-3 [M] Untrusted text handling per FR-X3.
- GOV-4 [S] Log every query, plan, tool call and card for audit.

---

## 13. Portfolio deliverables

- DEL-1 Repository with README: the real problem, a 60-second demo GIF, architecture diagram, setup in one command.
- DEL-2 Four flagship demos with scripted questions (see `project.md`).
- DEL-3 Evaluation report with baselines, ablations and failure analysis.
- DEL-4 "Design decisions and what did not work" document.
- DEL-5 Dataset generator and scenario cards documented, so others can add scenarios.
- DEL-6 A 3-minute walkthrough video and a write-up (blog style).
- DEL-7 Short interview notes from the P0 domain validation (what changed because of them).

---

## 14. Phasing

| Phase | Theme | Deliverables | Exit criterion |
|---|---|---|---|
| P0 (about 1 week) | Foundations | Domain validation notes, data generator v0, ERP schema and data, scenario cards for QF1 and QF2, `erp_sql` MCP, B1 and B2 skeleton | `make data` works; 10 scenario cards runnable; B2 gives first numbers |
| P1 (weeks 2 to 4) | QF1 and QF2 end to end | `excel_files`, `doc_store`, `supply_calc`; Gatekeeper, Planner, workers, Composer; Answer Card; React chat UI with trace view; 20-question golden set; B1 to B3 | B4 beats B1 to B3 on correctness with evidence recall at least 80% |
| P2 (weeks 5 to 7) | Messy reality | `emails` and `chat_notes` servers, claim extraction, Reconciler, Verifier, abstention, recommendations v1, QF3 and QF4, 50-question set, ablations | Targets in 11.3 met or gaps explained; ablation table complete |
| P3 (weeks 8 to 10) | Decisions and polish | QF5 and QF6, ranked trade-offs, drafts, follow-ups and what-ifs, UI with evidence drawer, 80-question set, report, video | All deliverables DEL-1 to DEL-7 |

---
