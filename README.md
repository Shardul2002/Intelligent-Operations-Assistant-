# Provenance Operations Assistant

[![CI](https://github.com/Shardul2002/Intelligent-Operations-Assistant-/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Shardul2002/Intelligent-Operations-Assistant-/actions/workflows/ci.yml)

**An LLM agent that answers "Will we have the material for this project, and if not, what do we do?" and shows the evidence
for every figure it gives.**

It plans which sources to check, reads an ERP, spreadsheets, contracts, supplier emails and chat through read-only MCP
tools, surfaces the places where they disagree, does all arithmetic in deterministic code, and returns a short decision card
with feasibility-checked actions.

`Python` · `MCP` · `LLM tool use` · `FastAPI` · `React + TypeScript` · `SQLite` · `hybrid retrieval (BM25 + embeddings)`

> The company, its data and its mess are synthetic and fictional. The subject is the engineering question: **how far can an
> LLM be trusted with an operations decision when the facts are scattered and contradict each other?**

<!-- Demo GIF: record it with docs/media/RECORDING.md, save as docs/media/demo.gif, then uncomment the next line.
![60-second demo](docs/media/demo.gif)
-->

## At a glance

| | |
|---|---|
| **7 MCP servers** | ERP, Excel, documents, emails, chat, a deterministic calculator, sandboxed drafts |
| **Evidence first** | every figure on a card links to the tool result or calculation behind it |
| **Guardrails in code** | the same checks for every question, not prompt requests |
| **Planted ground truth** | a seeded synthetic company with 34 planted defects and 19 hand-computed test cards |
| **Deterministic scoring** | no LLM judge; scores are computed from a run's trace |
| **Three baselines** | no tools, a single agent with all tools, and that agent with hybrid retrieval |
| **Documented reasoning** | 45 logged design decisions, including the ones that were reversed |

## The problem

In project-based manufacturing, a readiness question should take seconds and often takes days, because the answer is spread
over sources that disagree:

| Source | What it holds | A typical trap |
|---|---|---|
| ERP (SQLite) | stock, reservations, BOMs, purchase orders | a stale stock row, a duplicate PO line |
| Excel | stores sheets, supplier scorecard, expedite log | a value that conflicts with the ERP, hidden sheets, units inside cells |
| Documents (docx, pdf) | contracts, supplier agreements, specs, procedures, hold notices | an amendment that supersedes a clause |
| Emails | supplier threads | a hedged promise, later corrected |
| Chat and minutes | internal notes | a quality hold the ERP never recorded |

Give a language model all of these tools and it tends to answer confidently from one of them.

## What you get back

An illustrative, abridged card for *"Can we dispatch Project Gamma by 3 Nov?"* (figures from the scenario's ground truth):

> **NO** · confidence MEDIUM
> **Gamma cannot dispatch on 3 Nov: two materials are short.**
>
> | Material | Required | Usable now | Gap | Next delivery |
> |---|---|---|---|---|
> | Cable Gland PG16 | 159.3 pcs | 63.7 | 95.6 | 28 Nov |
> | Aluminium Sheet 3mm | 261.2 kg | 104.5 | 156.7 | 4 Nov, one day late |
>
> **Action:** expedite PO 4005 (fee and approver shown, with the date to act by) · **Caveats:** some stock counts are old
> **If nothing is done:** the contract's late-dispatch penalty applies

In the app, each figure opens the raw rows or calculation behind it. Follow-ups ("and PO 4003?"), what-ifs ("what if it
arrives on 2 Nov?") and draft supplier emails (saved for a person to send; nothing is ever sent) work in the same
conversation.

## Problems solved, and how

Each row is a way LLM agents fail, and what this system does about it. Most were found by reading traces of real runs.

| Failure | Solution |
|---|---|
| **The model does its own arithmetic** (it once added stock across stores itself) | All maths runs in `supply_calc`. A calculator input that appears in no earlier tool result is refused. |
| **Confident answer from a single source** | Code detects stale, conflicting, duplicate and unit-less data. Each finding must be disclosed, and HIGH confidence is refused while sources are stale or disagree. |
| **Invented names or dates** (a supplier that does not exist) | A verifier rejects any name or date that appears in no tool result. |
| **Rows from the wrong material slip into a calculation** | The calculator refuses rows with a missing or different material ID; unused reservations are flagged. |
| **Policy forgotten at the end of a long conversation** | A separate answer step, in a fresh context, applies the rulebook to the gathered evidence. |
| **Recommendations that cannot be done** | An action is shown only if a calculation says it is feasible (deadline, arrival date, MOQ, approval). |
| **Irrelevant tools tempt the agent** | The agent records a plan naming its sources; only those tools are exposed. Missing evidence sends it back to repair the plan. |
| **Superseded contract clauses** | The document server marks each clause governing, superseded or pending, so amendment logic is in code. |
| **Hedged or corrected emails** | Dates, vague phrases and cue words are extracted deterministically; a supplier date that differs from the ERP is flagged. |
| **Instructions hidden in retrieved text** | Documents, emails and chat are wrapped as data and never obeyed. All tools are read-only. |
| **Ambiguous or unanswerable questions** | The agent asks one clarifying question with options, or says it cannot determine and why. |

## Why this design

- **Trust is enforced, not requested.** A prompt asking a model to be careful is not a control. A refused tool call is.
- **One agent, not a coded pipeline.** The first design had fixed planner and worker stages; it was replaced because it put
  the plan in code. The agent now decides its path at runtime.
- **Every failure is fixed in its own layer:** *data guides* (what a source holds), a versioned *rulebook* (company policy),
  *tool design*, *guardrails*, or recorded as a *model limit*. Fixes that name a scenario or a material are not allowed, and
  tests keep the rulebook free of specific records.
- **Observable by default.** Every run writes a trace of model calls, tool calls, retries and decisions, so a provider outage
  can be told apart from a model mistake.
- **Vectors only where they help.** Text is searched with hybrid retrieval; tables stay behind typed tools.

Full reasoning, including what did not work: [docs/design-decisions.md](docs/design-decisions.md).

## Architecture

```mermaid
flowchart TD
    Q[User question] --> A

    subgraph Agent["Agent: decides its path at runtime"]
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
    G --> S3[(doc_store)]
    G --> S4[(emails)]
    G --> S5[(chat_notes)]
    G --> S6[["supply_calc<br/>waterfall · cover · penalty · options"]]
    G --> S7[["drafts<br/>sandboxed, never sent"]]

    C --> CARD[Decision card + trace]
    CARD --> UI["Web UI: card · evidence drawer · plan/trace/signals"]
```

## How it is measured

- A seeded generator builds the company and plants real-world mess, tagged against a catalogue of 18 challenge types. The
  true answers sit in a folder that only the scorer reads ([docs/data-generation.md](docs/data-generation.md)).
- 19 scenario cards, computed by hand from the data and split into dev (10), validation (5) and holdout (4), define the
  expected verdict, figures and behaviour. Holdout is never used for tuning.
- A deterministic scorer checks verdict, confidence, figures, evidence, disclosures, actions and brevity from the trace.

**Status:** development is complete. Cards have been smoke-tested on a small free-tier model, with large run-to-run
variance. The controlled comparison against the three baselines, with repeated runs, is **pending API capacity**, so this
README makes no headline performance claim.

## Quick start

Needs Python 3.11+ and Node 18+.

```
git clone <this repo> && cd <this repo>
python tasks.py quickstart      # install, generate the synthetic company, build the UI, serve it
```

Before asking a question, create a `.env` file in the repo root containing `LLM_PROVIDER=gemini` and
`GEMINI_API_KEY=<your key>` (a free key works). Then open http://127.0.0.1:8000 and pick a demo case.

```
python tasks.py setup           # pip install -e .[dev]
python tasks.py data            # regenerate the synthetic company (deterministic, seed in configs/world.yaml)
python tasks.py ui              # build the frontend and serve it with the API (--skip-build to reuse the build)
python tasks.py test            # test suite (offline; agent tests use scripted model replies)
python -m mrc.agent.chat --say "Can we dispatch Project Gamma by 3 Nov?"    # the agent in the terminal
```

`LLM_PROVIDER` can be `groq`, `openrouter` or `gemini`; `LLM_MODEL` overrides the model. Recorded runs used
`gemini-3.5-flash-lite`. On free tiers a question can take from seconds to several minutes.

## Run with Docker

Needs only Docker. Create the same `.env` file, then:

```
docker compose up --build       # first build takes several minutes; open http://127.0.0.1:8000
docker compose down             # stop and remove the container
```

The image builds the UI in a Node stage, generates the synthetic company during the build, and runs as a non-root user.
The API key is read from `.env` at run time and is never copied into the image. The port is published to your machine
only, because the app has no login.

## Run the published image

No clone or build needed. Every commit on `main` that passes the tests is built, smoke-tested and published to the GitHub
Container Registry by [CI](.github/workflows/ci.yml). With Docker and a `.env` file in the current folder:

```
docker pull ghcr.io/shardul2002/provenance-operations-assistant:latest
docker run --rm --env-file .env -p 127.0.0.1:8000:8000 ghcr.io/shardul2002/provenance-operations-assistant:latest
```

Then open http://127.0.0.1:8000. Each build is also tagged by commit (`:sha-<short commit>`), to run or roll back to an
exact version. While the package is private, log in first with `docker login ghcr.io` and a token that has `read:packages`.

## Repository map

| Path | What |
|---|---|
| `src/mrc/mcp_servers/` | the seven MCP servers, each with a short data guide |
| `src/mrc/agent/` | gathering loop, answer step, composer, verifier, guardrails, signals, sessions, rulebook |
| `src/mrc/baselines/` | the three baselines and the swappable LLM provider |
| `src/mrc/datagen/` | seeded generators with planted defects |
| `src/mrc/eval/` | scorer and comparison table |
| `src/mrc/tracing/` | run traces and metrics |
| `src/mrc/api/`, `frontend/` | FastAPI backend and React UI |
| `scenarios/`, `tests/` | scenario cards and the test suite |
| `docs/` | [design decisions](docs/design-decisions.md), [data generation](docs/data-generation.md), [agent pipeline](docs/design/b4-pipeline.md) |
| `project.md`, `requirements.md` | story with decision log, and the requirements contract |

## Limits and next steps

- The data is synthetic and small (4 projects, 25 materials): it tests reasoning over messy evidence, not scale.
- The domain was validated by self-assessment against documented industry patterns, not by interviews
  ([ADR 0001](docs/adr/0001-domain-validation-self-assessment.md)).
- Prompt-injection protection is a boundary marker; there is no dedicated attack test suite.
- Next: the repeated-run comparison and ablations, fault injection for tool failures, and trimming of long conversations.
