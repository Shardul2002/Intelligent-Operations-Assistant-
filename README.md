# Material Readiness Copilot

**"Will we have the material for this project, and if not, what do we do?"** An assistant for operations leaders at a
project-based manufacturer. It plans which sources to check, reads them through read-only MCP tools, shows where they
disagree, does every calculation with deterministic code, and answers with a short decision card: verdict, the figures
behind it, and ranked actions that have been checked for feasibility.

The company, its data and its mess are synthetic and fictional. The point is the engineering: how far an LLM agent can be
trusted on an operations question when the facts sit in an ERP, Excel sheets, contracts, supplier emails and chat, and they
do not agree.

<!-- Demo GIF: record it with docs/media/RECORDING.md, save as docs/media/demo.gif, then uncomment the next line.
![60-second demo](docs/media/demo.gif)
-->

## The problem

A director asks "Can Gamma dispatch on 3 Nov?". The answer is spread over five places that disagree:

| Source | What it holds | A typical trap |
|---|---|---|
| ERP (SQLite) | stock, reservations, BOMs, purchase orders | a stale stock row, a duplicate PO line |
| Excel | stores sheets, supplier scorecard, expedite log | a value that conflicts with the ERP, hidden sheets, units inside cells |
| Documents (docx, pdf) | contracts, supplier agreements, specs, SOPs, hold notices | an amendment that supersedes a clause, a table inside a PDF |
| Emails | supplier threads | a hedged promise, later corrected |
| Chat and minutes | internal notes | a quality hold the ERP never recorded |

A plain "LLM with all the tools" answers confidently from one source and skips the rest. This project is built to do
better, and to measure whether it does.

## What the answer looks like

A decision card, not an essay: **verdict** (YES / NO / AT RISK / CANNOT DETERMINE / N/A), **confidence**, the **key
figures** (each one links to the exact tool result or calculation behind it), a few lines of **why**, the **conflicts and
caveats** found, what was **not verified**, and **ranked actions** (expedite, approved substitute, reorder) each checked
for feasibility, with what doing nothing would cost. Follow-ups ("and PO 4003?"), what-ifs ("what if it arrives on 2 Nov?")
and drafts (a supplier email, saved for a person to send; nothing is ever sent) work in the same conversation.

## Architecture

```mermaid
flowchart TD
    Q[User question] --> A

    subgraph Agent["B4 agent: decides its path at runtime"]
        direction TB
        A["Gathering agent<br/>record_plan(sources) → only those sources' tools are exposed"]
        A -->|tool calls| G{{"Guardrails (code, same for every question)<br/>provenance · arithmetic only via supply_calc ·<br/>signals disclosed · budgets"}}
        G --> A
        A -->|evidence| AN["Answer step (fresh context, no tools)<br/>verdict · confidence · cited key numbers"]
        AN -->|insufficient: what is missing| A
        AN --> C["Composer + verifier<br/>wording checked against the numbers"]
    end

    G --> S1[(erp_sql)]
    G --> S2[(excel_files)]
    G --> S3[(doc_store<br/>hybrid BM25 + vectors)]
    G --> S4[(emails)]
    G --> S5[(chat_notes)]
    G --> S6[["supply_calc<br/>waterfall · cover · penalty · options"]]
    G --> S7[["drafts<br/>sandboxed, labelled, never sent"]]

    C --> CARD[Decision card + trace]
    CARD --> UI["Web UI: card · evidence drawer · plan/trace/signals"]
```

Three kinds of context steer the agent, and each wrong path is fixed in the right one (never by coding a plan):

- **Data guides** (`guide.md` per MCP server): what a source contains. Facts only.
- **The rulebook** (`src/mrc/agent/rulebook.md`, versioned): company policy. Definitions, which source to trust, what to do
  when data is stale or sources disagree, how to grade confidence.
- **Guardrails** (code): every number must trace to a tool result, arithmetic only through `supply_calc`, detected
  data-quality signals must be disclosed, high confidence is refused when sources are stale or disagree, an action must cite
  a calculation that says it is feasible.

Retrieved text (documents, emails, chat) is wrapped as data and never obeyed. All tools are read-only; the SQLite
connection is opened `mode=ro` at the driver level.

## Quick start

Needs Python 3.11+ and Node 18+ (for the UI).

```
git clone <this repo> && cd <this repo>
python tasks.py quickstart      # install, generate the synthetic company, build the UI, serve it
```

Before the app can answer, create a `.env` file in the repo root containing two lines (a free Gemini key works):
`LLM_PROVIDER=gemini` and `GEMINI_API_KEY=<your key>`. Then open http://127.0.0.1:8000 and click one of the demo cases. The pieces separately:

```
python tasks.py setup           # pip install -e .[dev]
python tasks.py data            # regenerate the whole synthetic company (deterministic, seed in configs/world.yaml)
python tasks.py ui              # build the frontend and serve it with the API (--skip-build to reuse the build)
python tasks.py test            # the test suite (offline; the agent tests use scripted model replies)
python -m mrc.agent.chat --say "Can we dispatch Project Gamma by 3 Nov?"    # same agent in the terminal
```

Other providers: `LLM_PROVIDER=groq|openrouter|gemini` plus the matching `*_API_KEY`; `LLM_MODEL` overrides the model.
The model used for the recorded runs is `gemini-3.5-flash-lite`. Free tiers rate-limit, so a single question can take
anywhere from 10 seconds to several minutes.

## What is in the repository

| Path | What |
|---|---|
| `src/mrc/mcp_servers/` | seven MCP servers: `erp_sql`, `excel_files`, `doc_store`, `emails`, `chat_notes`, `supply_calc`, `drafts` |
| `src/mrc/agent/` | the B4 agent: gathering loop, answer step, composer, verifier, guardrails, signals, sessions |
| `src/mrc/baselines/` | B1 (no tools), B2 (one agent, every tool, no guardrails), B3 (B2 + hybrid text retrieval) |
| `src/mrc/datagen/` | seeded generators for the synthetic company, with planted defects ([docs/data-generation.md](docs/data-generation.md)) |
| `src/mrc/eval/` | deterministic scorer and comparison table (reads the hidden truth; agent code never does) |
| `src/mrc/api/`, `frontend/` | FastAPI backend and React UI |
| `scenarios/` | 19 hand-computed scenario cards (dev 10, val 5, holdout 4) |
| `docs/` | [design decisions](docs/design-decisions.md), [B4 pipeline](docs/design/b4-pipeline.md) |
| `project.md`, `requirements.md`, `instructions.md` | story and decision log, the contract, the build rules |

## How it is evaluated

The dataset plants known mess (18 challenge types such as conflicting sources, stale data, amendments, hedged emails,
ambiguous names) and keeps the true answers hidden in `data/truth/`. Each scenario card holds a question, an expected
verdict, key numbers with tolerances and the challenges it exercises. The scorer is deterministic (no LLM judge) and reads
only a run's trace and the card. The systems compared are B1 to B4 and ablations of B4. Holdout cards are reported only in
aggregate and never used for tuning.

**Status:** all development is complete and the system has been smoke-tested card by card (single runs scoring roughly
0.65 to 1.0 on the cards run so far, with large run-to-run variance on a small free-tier model). The full comparison with
repeated runs is the last step and has not been run yet, so this README does not claim headline numbers.

## Honest limits

- The data is synthetic and small (4 projects, 25 materials). It tests reasoning over messy evidence, not scale.
- A small free-tier model is noisy: single runs vary, and rate limits dominate latency.
- The domain was validated by self-assessment against documented industry patterns, not by interviews
  ([docs/adr/0001](docs/adr/0001-domain-validation-self-assessment.md)).
- Prompt-injection hardening is limited to treating retrieved text as data; there is no dedicated attack test suite.
