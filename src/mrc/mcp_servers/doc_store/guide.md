# doc_store - customer contracts (read-only)

- One contract per project, id `CTR-<project id>`. An original agreement (DOCX) and any **amendments** (PDF), each a
  numbered version with an effective date.
- An amendment replaces the clauses it names and leaves the rest in force. Each clause comes back tagged **governing**,
  **superseded_by_vN** or **pending** (not yet effective), as of the world date.
- Clauses cover the delivery milestone, contract value, late-delivery damages (a rate, or a schedule table) with its
  cap, and the conditions that apply.
- Tables inside PDFs are extracted one cell per line; `warnings` says when a clause contains one.
- Not in this source: supplier agreements, quality notices, anything from emails or chat.
