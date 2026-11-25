# The synthetic company and how it is generated

Everything the system reads is generated, so every answer has a known truth. One command rebuilds all of it:

```
python tasks.py data              # seed and as-of date come from configs/world.yaml
python tasks.py data --seed 7     # same world shape, different random draws
```

## Ground rules

- **Deterministic.** The same seed gives the same content. The SQLite data is byte-identical; the `.xlsx`, `.docx` and `.pdf`
  files differ only in embedded timestamps. This is what lets scenario cards hand-compute their expected answers once.
- **A fixed "today".** `as_of: 2026-10-19` in `configs/world.yaml`. The agent reads it from the config and never uses the
  real clock.
- **Structured tables come from code; text comes from templates.** There is no LLM in the generators.
- **Each generator plants mess on purpose** and writes every planted item to `data/truth/*.json` with a challenge tag
  (`CH1` to `CH18`, defined in `requirements.md` section 5). That folder is the hidden ground truth.
- **`data/truth/` is off-limits to agent code.** Only `src/mrc/eval/` reads it. MCP servers, baselines and the agent never
  import or open it; that would be cheating relative to what the system must deduce from evidence.
- **Later generators read the ERP.** Excel, documents, emails and chat quote ERP facts (stock rows, PO dates, dispatch
  dates) so that they agree with SQL except where a defect is planted. So the build order is fixed: ERP, Excel, documents,
  emails, chat, then the embedding warm-up.

## Scope (`configs/world.yaml`)

4 projects (Alpha PRJ-1000, Beta PRJ-1001, Gamma PRJ-1002, Delta PRJ-1003), 25 materials, 8 suppliers, 3 stores. The size is
deliberately small and "decent": the aim is reasoning over messy evidence, not scale. Larger scope is a config change.

## The generators

| Generator | Writes | Contents |
|---|---|---|
| `generate_erp.py` | `data/erp_database.db` | materials, suppliers, approved-supplier links, stores, projects, milestones, BOM lines, stock, reservations, purchase orders and lines, date-revision history, goods receipts, transfers |
| `generate_excel.py` | `data/excel/` (5 workbooks) | stores sheets for STORE-A/B/C, a supplier scorecard, an expedite log |
| `generate_docs.py` | `data/docs/` | one customer contract per project (docx) plus an amendment (pdf) |
| `generate_docs_more.py` | `data/docs/` | 8 supplier agreements and one amendment, the approved supplier list, 4 material specifications with approved substitutes, the expedite-approval SOP, 2 quality hold notices each with a release version (24 files in all) |
| `generate_emails.py` | `data/emails/` | 15 supplier threads, 42 messages, one JSON file per thread |
| `generate_chat.py` | `data/chat/` | 6 internal chat threads (25 messages) and 4 sets of meeting minutes |
| `mrc.retrieval.warm` | `data/cache/passages.npz` | embeds every text (223) for hybrid search; failure is reported, not fatal |

## What is planted

Each row is one planted defect, its challenge tag, and what a careless system gets wrong.

**ERP** (`data/truth/defects.json`)

| ID | Tag | Plant | Trap |
|---|---|---|---|
| DEF-001 | CH9 | Delta (PRJ-1003) has no BOM lines | inventing a requirement instead of saying the BOM is missing |
| DEF-002 | CH3 | one stale stock row | trusting an old count |
| DEF-003 | mess | one duplicate PO line | double counting inbound quantity |
| DEF-004 | CH7 | a PO line whose promised date was revised | using the old date |
| DEF-005, 006 | shortage | on Gamma, two materials' usable stock cut to 40% of the requirement | answering YES by default; the readiness answer must be NO |

**Excel** (`excel_defects.json`): EXC-001 a value that conflicts with the ERP (CH2); EXC-002/003 stale and stale-optimistic
records (CH3); EXC-004 a supplier with no history (CH9); EXC-005 an expedite approval above the approver's authority (CH8);
EXC-006 a pending expedite (CH7); EXC-007 supplier-name variants (CH1). The files also carry merged cells, a hidden sheet,
units inside cells, mixed date formats and cached formula values (CH5).

**Documents** (`docs_defects.json`): DOC-001 an amendment that supersedes the dispatch date, penalty rate and cap, with the
original still showing the old values (CH8); DOC-002 a conditional force-majeure clause (CH8); DOC-003 penalty terms in a
table inside a PDF (CH5); DOC-004 a supplier-agreement amendment that lowers an MOQ from 500 to 200 while the supplier's mail
still says 500 (CH8); DOC-005 an agreement term that differs from the supplier's mail (CH2); DOC-006 an approval lapsed in the
supplier list but not in the ERP (CH2); DOC-007 approved substitutes (CH1); DOC-008 a hold notice with a later release version
(CH7); DOC-009 approval authority limits (CH8).

**Emails** (`email_defects.json`): EML-001 a later firm correction (CH7); EML-002 hedged, then corrected (CH7); EML-003 a
conditional offer that is not a promise (CH7); EML-004 a hold, then released (CH7); EML-005 a duplicate PO line confirmed by the
supplier (CH11); EML-006 supplier alias and abbreviation (CH1).

**Chat and minutes** (`chat_defects.json`): CHT-001 a quality hold the ERP never recorded, 250 pcs then 40 pcs after retest
(CH2); CHT-002 an unconfirmed reservation request (CH13); CHT-003 a fresh count that confirms the ERP (CH3); CHT-004 a
decision nobody owns, unanswered (CH7); CHT-005 a missing BOM explained in the minutes (CH9); CHT-006 hearsay later
confirmed by mail (CH7).

## Reading the text sources

The text MCP servers do the date and quantity extraction deterministically, with no LLM claim step. `emails` and `chat_notes`
return every message with ISO send dates, the vague phrase it used ("next week", "tentatively"), cue words (hedges,
corrections, holds) and any quantity mentioned, through the shared `mcp_servers/textmeta.py`. The agent reads the text and
decides; the server never decides which claim wins. `doc_store` tags every contract clause governing, `superseded_by_vN` or
pending on the as-of date, so amendment logic lives in code, not in the model.

## Scenario cards

`scenarios/{dev,val,holdout}/*.yaml` hold the questions. Their expected figures are computed directly from the generated data,
and `tests/test_scenario_cards.py` recomputes them, so regenerating with a different seed makes the cards stale on purpose.
Quote `"YES"` and `"NO"` in the YAML (unquoted they parse as booleans). Quantity questions use `verdict: "N/A"` and are scored
on the numbers. Adversarial cards expect abstention (`abstain_expected`) or a clarifying question (`clarify_expected`).

## Extending it

Add a challenge: plant it in the right generator, log it with a `CH` tag to its truth file, then write a card that exercises
it and hand-compute the answer from the data. Add a source: generator, MCP server with `queries.py` and `server.py`, a
`guide.md` (facts only, under 200 words; a test enforces it), registry entry, and a card per query family it feeds.
