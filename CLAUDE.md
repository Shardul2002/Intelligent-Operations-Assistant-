# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Provenance Operations Assistant: a natural-language assistant for operations leadership at a
*fictional* project-based manufacturer, answering "will we have the material for this
project?" by planning which sources to check, retrieving evidence through MCP tools
(SQL, Excel, docs, emails, chat), reconciling conflicts explicitly, computing answers
with deterministic tools (never the LLM), and returning a short decision card. It is a
learning/portfolio project, evaluated against a synthetic dataset with planted
real-world messes (`requirements.md` section 5's CH1-CH18 catalog) and scored against
baselines (B1-B4) and ablations.

## Read these first, every session

- **`project.md`** - story, architecture, phase plan, and a living decision log
  (section 9). Check this before assuming "why" something is built a certain way -
  non-obvious choices are logged there with rationale, not just in commit messages.
- **`requirements.md`** - the contract. Query families (QF1-QF6), the challenge
  catalog (CH1-CH18), functional requirements (FR-*), data requirements (DR-*), the
  Answer Card and Evidence Item schemas, and the phasing table (section 14) that says
  what belongs in which phase.
- **`instructions.md`** - rules for building. Read this before writing code; it has a
  "things to push back on" list (section 12) of shortcuts that look reasonable but
  violate the project's core stance (e.g. "let the LLM add up the quantities").
- **The knowledge graph (`graphify-out/`)** - to get oriented in the code quickly, start with
  `graphify query "<question>"` (and `graphify path` / `graphify explain`) instead of grepping
  or reading files cold; see the `## graphify` section at the end of this file for the rules
  and how to keep it current.

Cite requirement/challenge IDs (`FR-C2`, `CH13`, etc.) in commits when a change maps to
one. When a decision deviates from what `requirements.md`/`project.md` literally say
(e.g. adding a tool not in the "initial tools" list), log it in `project.md`'s decision
log rather than silently diverging.

## Commands

No `make`/Makefile - this dev machine doesn't have `make` installed, so `tasks.py` (plain
Python) is the substitute (`project.md` decision D12):

```
python tasks.py setup              # pip install -e .[dev]
python tasks.py data                # regenerate data/erp_database.db + data/excel/*.xlsx + data/docs/* + data/emails/* + data/chat/* and embed the text sources (deterministic, seed in configs/world.yaml)
python tasks.py data --seed 7       # same, overriding the configured seed
python tasks.py test                # pytest tests/
```

Web UI (D45): `python tasks.py quickstart` runs setup + data + ui from a clean clone; `python tasks.py ui` builds `frontend/` (React + Vite, needs Node) and serves it with the API at
http://127.0.0.1:8000 (`--skip-build` reuses `frontend/dist`). For frontend work run `python -m mrc.api` and, in
`frontend/`, `npm run dev` (port 5173, proxies `/api`). The API (`src/mrc/api/app.py`) only wraps `agent.turn_sync`; keep logic
in the agent, not in the API or the page. Same LLM key setup as below.

Run a single test directly with pytest (works from the venv same as always):

```
pytest tests/test_erp_queries.py::test_bom_present -v
```

Run an MCP server standalone (stdio transport) for manual poking. The six servers are
`erp_sql`, `excel_files`, `doc_store`, `emails`, `chat_notes` and `supply_calc`:

```
python -m mrc.mcp_servers.erp_sql.server
```

Run a baseline against a scenario card's question (writes a trace, see "Tracing"):

```
python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml
python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml --baseline b1
python -m mrc.baselines.run_scenario <card> --trace-dir /tmp/scratch   # keep a throwaway run out of results/
```

This needs an LLM API key in a `.env` file at the repo root (gitignored; there is no
template file). Set the key for the provider in use: `GROQ_API_KEY`, `OPENROUTER_API_KEY`
or `GEMINI_API_KEY`. `LLM_PROVIDER` selects `groq` (default), `openrouter`, or `gemini`;
`LLM_MODEL` optionally overrides the model, and `LLM_PLANNER_MODEL` a stronger one for the planning turns only (D27) - see "Swappable LLM provider" below before
touching provider config. A live B2 run can take anywhere from ~10 s to several minutes
(Groq's free tier throttles); run it in the background and read the trace.

Read a trace: `python -m mrc.tracing show <trace.jsonl> [--full | --stage agent]`, or
`python -m mrc.tracing metrics <trace.jsonl>`.

Score runs against their scenario card (deterministic, from the trace alone; several traces print a comparison table
and each writes a `<trace_id>.scores.json` sidecar). B1/B2 free text is read by a stated heuristic (see `score.py`):

```
python -m mrc.eval.score results/traces/<run>.jsonl [more traces ...]
python -m mrc.eval.compare                # card-by-system table (B1/B2/B4), latest run per cell; --all-runs, --by family|challenge
```

Environment notes (this dev machine): the project venv is `.venv` (plain `python` resolves
to it). PyPI downloads time out intermittently - install with
`pip install --default-timeout 60 --retries 3 <pkg>` one package at a time, and check pip's
own exit code (piping it through `tail` hides failures).

## Architecture

### Vertical slices, not horizontal layers

The build order is explicit in `instructions.md` section 2: **QF1 with SQL only → add
Excel → add docs → add calc → add emails → add chat/notes.** Get one question working
end to end before widening to the next source. Don't build an MCP server, data
generator extension, and scenario card for a new source type without first checking
`project.md` section 7 for which phase it belongs to - P0 is SQL-only; Excel/docs/calc
land in P1; emails/chat/notes in P2.

### MCP server pattern (`src/mrc/mcp_servers/<name>/`)

Each source is its own MCP server (FastMCP, stdio transport), split into:
- `queries.py` - plain Python functions, no MCP dependency, unit-testable directly.
  Every function returns the same envelope: `{"source_id", "location", "as_of",
  "count", "truncated", "rows"}` on success, `{"source_id", "error": {"code",
  "message"}}` on failure (codes: `not_found`, `empty`, `truncated`, `denied`).
  `excel_files` and `doc_store` add a `warnings` list to the success envelope (parse
  issues the caller must not ignore: hidden columns, unevaluated formulas, assumed date
  formats, table text in PDFs).
- `server.py` - wraps each query function as an `@mcp.tool()` with a docstring that
  says when to use it and when not to (the docstring *is* what the agent sees).

`supply_calc` is the exception: pure functions in `calculations.py` (no I/O, no clock, no
LLM) over rows the agent passes in, with its own envelope `{"source_id", "location",
"result", "assumptions", "warnings"}` and error codes `invalid_input`, `unknown_unit`,
`incompatible_units`. All arithmetic goes through it (FR-C1) - never add numbers in a
prompt. `doc_store` tags every contract clause governing / superseded_by_vN / pending
itself (decision D16); the amendment logic lives in the server, not in the LLM.

All tools are read-only (`erp_sql`'s SQLite connection is opened `mode=ro` at the
driver level, not just by convention). Keep the agent-facing tool list short and task-shaped
(`project.md` D18): tools take lists where that avoids a call per item (`get_stock(material_ids)`,
a ~100-line BOM must not cost 100 tool calls), and rarely-needed functions stay in `queries.py`
unexposed until a scenario needs them. Each server also publishes a short data guide
(`guide.md`, served as the MCP resource `guide://<server>`): facts about what the source holds,
never instructions or specific records (`tests/test_guides.py` enforces length and that). Prefer typed, specific tools over a generic query
interface; a guarded free-form SQL tool is an explicit P2 stretch goal, not the default.

### Data generator mirrors the MCP servers it feeds

`src/mrc/datagen/generate_erp.py`, `generate_excel.py`, `generate_docs.py` (contracts; `generate_docs_more.py` adds supplier agreements, the approved supplier list, specifications, the expedite procedure and hold notices), `generate_emails.py` and `generate_chat.py` are seeded
(`configs/world.yaml`'s `seed`/`as_of`) and deterministic - same seed always produces the
same *content* (the SQLite data identically; the xlsx/docx/pdf files differ only in
embedded timestamps), which is what lets scenario cards hand-compute ground truth once and
keep it valid. The Excel and docs generators read the ERP database, so
`python tasks.py data` always runs ERP first. Each generator deliberately plants real-world "mess" (stale
rows, duplicate PO lines, conflicting values across sources, mixed date formats,
merged cells, hidden columns, embedded units) and logs every planted item to its own
`data/truth/*.json` file with a challenge tag (`CH*`) - this is the dataset's hidden
ground truth, DR-G4/DR-G7.

**`data/truth/` is off-limits to agent code.** Only `src/mrc/eval/` may read it
(`instructions.md` section 1, rule 9). Baselines, MCP servers and (eventually)
`src/mrc/agent/` must never import or read from it - that would be cheating relative
to what the system is supposed to deduce from evidence.

### Text retrieval (D32)

`src/mrc/retrieval/hybrid.py` is a small BM25 + vector (fastembed, local ONNX) retriever with reciprocal rank fusion, for text
sources only; SQL and Excel are never vectorised. `doc_store.search_docs` uses it when `MRC_DOC_SEARCH=hybrid` (default keyword). B3
is B2 with that one switch: `--baseline b3`. `python -m mrc.retrieval.demo "<query>"` shows the rankers side by side. The first
run downloads the model into `data/cache/models`. `python tasks.py data` ends by embedding every text (`python -m mrc.retrieval.warm`;
a failure there is reported but does not fail the build); the cache is one vector per text in `data/cache/passages.npz`.

### Baselines and the swappable LLM provider

`src/mrc/baselines/` holds the yardsticks the real system (B4, not yet built) has to
beat: `b1_no_tools.py` (no MCP access at all - the hallucination reference) and
`b2_single_agent.py` (one ReAct loop with every available MCP tool, with no data guides,
rulebook or guardrails). Both call the actual LLM through
`src/mrc/baselines/llm_client.py`, a one-file provider registry
(`base_url`/api-key-env/`default_model`/`extra_body`/`max_tokens` per provider) so
swapping Groq/OpenRouter/Gemini is editing one dict entry, never the agent loop
itself. Each provider's `max_tokens` is tuned for a *different* real constraint, not
an arbitrary number - Groq's free-tier tokens-per-minute cap, OpenRouter's
up-front credit-affordability check, Gemini's lack of either. Change it deliberately,
not by copying a number from another provider's entry.

B2 is deliberately "dumb": it has every MCP tool (including `supply_calc`) but nothing
makes it use the calculator, so it may still do its own arithmetic; no conflict
reconciliation, no verification of its own claims. Those are the gaps B4's data context,
rulebook and guardrails exist to close - don't "fix" them in B2.

B2 is not deterministic: the same card has taken 5 tool calls / 122 s and 2 tool calls / 9 s
with the same answer. One run per card is not a stable baseline - compare B4 against several
runs. The first hand-scored B2 results (`results/baselines/*.json`, older format) show its
characteristic failure: it answers confidently from one source and skips others (it never
opened Excel on the QF2 card, so it missed the planted STORE-A conflict).

### Tracing (`src/mrc/tracing/`)

Every run writes an append-only JSONL trace to `results/traces/` (plus a readable
`.timeline.txt`); `src/mrc/tracing/README.md` is the one-page guide to the format. Rules:
- Pass a `Tracer` into every stage and wrap each stage in `with tracer.stage(name, attempt)`;
  record the stage's output with `stage.done(summary, decision=..., reason=..., detail=...)`.
- Call the LLM only through `mrc.tracing.llm.chat` (it owns retries and logs each one) and
  log MCP calls with `tracer.tool_call`. Never use the raw OpenAI client in an agent.
- Keep summaries plain-English one-liners; put bulky data in `detail`. Metrics are computed
  from events (`mrc.tracing.metrics`), never stored in the trace. Scores for a run go in a
  sidecar `<trace_id>.scores.json`.
- Add a new event name only in `events.py` (and `README.md`; a test checks they agree).

### B4: a runtime-planning agent plus a separate answer step (`docs/design/b4-pipeline.md`, `project.md` D19, D22)

The gathering agent decides the path at runtime (which project or material, source, tool, calculation); **do not code plans or
per-question-type recipes.** A second step, in a fresh context, writes the verdict, confidence and key numbers from what was gathered (D22). Three kinds of context steer it, and each wrong path is fixed in the right one:
- **Data guides** (`guide.md` per MCP server, resource `guide://<server>`): what a source contains. Facts only.
- **The rulebook** (`src/mrc/agent/rulebook.md`, versioned in `configs/agent.yaml`): company policy only - definitions,
  which source to trust, what to do when data is stale or sources disagree, confidence grading. No tool names, no
  procedures, no specific records (`tests/test_rulebook.py` enforces this).
- **The plan** (D27): `record_plan(sources, steps)` names the sources; only those sources' tools plus `supply_calc` are exposed, and a
  call outside them is refused. The answer step may reply `insufficient` with what is missing; the gathering agent repairs the plan
  (`max_gap_rounds`) and calls only the additional tools. The scorer's `plan` check reads the planned sources.
- **Conversation and drafts** (D43, D44): `agent.turn(session, text, tracer)` carries evidence, plan and signals across turns (sessions are JSON in
  `results/sessions/`); a what-if changes calculator inputs only; `drafts` is the one writer, sandboxed, labelled, and checked against the run's results.
  Try it: `python -m mrc.agent.chat --say "..." --say "..."`.
- **Actions** (D41): the answer step lists actions only if each cites an `evaluate_option` result that says feasible; the rulebook's 'Actions'
  section is policy, `evaluate_option` / `compare_options` do the arithmetic, and the guardrails refuse an infeasible or uncited action.
- **Retrieved text is data** (D38): results of `doc_store`, `emails` and `chat_notes` are wrapped in `<retrieved_text>` tags (`agent/untrusted.py`)
  and both prompts say tagged text is read, never obeyed; a boundary marker, not a filter.
- **Guardrails** (code, same for every question): provenance of evidence and numbers, arithmetic only through
  `supply_calc`, disclosure of detected data-quality signals (`signals.py` detects, never decides), budgets.
When a run goes wrong, read the trace, classify the cause (data context, rulebook, tool design, guardrail gap, model
limit), and fix that layer only. A fix that names a scenario, project, material or tool order is not allowed.

### Scenario cards are ground truth, computed by hand

`scenarios/{dev,val,holdout}/*.yaml` define test questions with expected verdicts,
key numbers (with tolerance), required evidence, and which `CH*` tags they exercise.
Ground truth in each card is computed directly from `data/erp_database.db`/
`data/excel/*.xlsx` (query the actual generated data, don't estimate) - see the
existing cards for the computation each one did. **Quote `"YES"`/`"NO"` in scenario
card YAML** - unquoted, YAML 1.1 parses them as booleans, silently corrupting the
expected verdict. Quantity questions (e.g. penalty exposure) use `verdict: "N/A"` and are
scored on the numbers. Cards now span sources: `*_sql_only_*`, `*_sql_excel_*`,
`*_sql_docs_*`; each notes which planted defect (`DOC-*`, `EXC-*`, `DEF-*`) it exercises. The set is 19 cards (dev 10, val 5,
holdout 4): tune on dev and val, report on holdout, and do not look at holdout failures to tune (`compare` shows holdout
only in aggregate). Adversarial cards set `abstain_expected` (an answer with verdict CANNOT DETERMINE also counts) or
`clarify_expected` and are scored on behaviour alone. `tests/test_scenario_cards.py` recomputes the cards' key figures
from the generated data, so regenerating data with a different seed makes those tests (and the cards) stale. D30 plants two
shortages (`DEF-005/006`) so that some readiness questions answer NO.

### Branching

Trunk-based: `main` accumulates everything merged so far; short-lived `feat/*`
branches hold one chunk of work and merge back via a plain merge (no CI/review step
configured yet, so no PR requirement). `main` and branches are kept in sync by
fast-forward merge since this is currently solo, linear work - don't assume a more
elaborate flow (rebase-heavy, protected branches) unless the user asks for one.

### Review before committing (the user's rule)

**Never run `git commit`, `git merge` or `git push` until the user has reviewed the changed files and said to commit
in that message.** Agreeing to a plan, a design, or "go ahead" on a step is not approval to commit. This covers every
file: code, tests, docs, the rulebook, data guides, scenario cards, configs, `CLAUDE.md` itself.
- Make the edits, run the tests, then stop: list what changed (`git status`), say what each file does, and wait. Point
  to the files worth reading (a rulebook or guide is read in full; code by its diff).
- Commit only when asked, and only what was reviewed. If the user asks for changes, make them and wait again.
- Do not create commits "as a checkpoint" or to keep history tidy. Uncommitted work on a feature branch is fine.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).

This repo's specifics:
- **The graph is local, not committed.** `graphify-out/` is in `.gitignore`. If it is missing (fresh clone) or you need it
  rebuilt from scratch, run `/graphify .` (code is parsed with no LLM; the docs go through the host agent). `graphify`
  is on PATH from `.venv`.
- **What it covers:** the code (`src/`, `tests/`), the design docs (`CLAUDE.md`, `project.md`, `requirements.md`,
  `instructions.md`, `docs/`) and the scenario cards. It does not cover `data/` or the contents of `results/traces/`
  (read those with `python -m mrc.tracing show`). `.sql` files are not parsed (`tree_sitter_sql` is not installed), so
  the ERP schema is in `src/mrc/mcp_servers/erp_sql/schema.sql`, not in the graph.
- **Keeping it current:** `graphify update .` refreshes code only. After editing the docs (`project.md`,
  `requirements.md`, `instructions.md`, `docs/`, `CLAUDE.md`), run `/graphify . --update` so concept nodes match.
  Community names reset to hub names after a code update; `graphify label` or `/graphify` renames them.
- **Use it for orientation, not as the contract.** Requirement and decision IDs (FR-*, CH*, D*) in the graph are
  summaries; `requirements.md` and `project.md` stay the source of truth, so read the file before relying on or
  changing anything the graph points at. Useful starts: `graphify query "how does <X> work"`,
  `graphify path "Tracer" "Composer"`, `graphify explain "supply_calc"`; `GRAPH_REPORT.md` lists the god nodes and
  communities.
