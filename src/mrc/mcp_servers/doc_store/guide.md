# doc_store - documents (read-only)

- Customer contracts (one per project), supplier agreements (minimum order quantity, lead time, expedite terms, price validity),
  an approved supplier list, material specifications with approved substitutes, an expedite-approval procedure and quality
  hold notices.
- Each document belongs to a series with its own id: an original (DOCX) and any **amendments** or releases (PDF), each a
  numbered version with an effective date. A later version replaces the clauses it names and leaves the rest in force. Each
  clause comes back tagged **governing**, **superseded_by_vN** or **pending** (not yet effective), as of the world date.
- Contracts cover the delivery milestone, contract value and late-delivery damages with a cap. Agreements cover order,
  expedite and price terms. Specifications list substitutes that are approved, approved on a condition, or not approved. The
  procedure names who approves which expedite fee. Hold notices state what is on hold and what was later released.
- A document can differ from the ERP and from what a supplier writes in mail; the governing version binds.
- Tables inside PDFs are extracted one cell per line; `warnings` says when a clause contains one.
- Not in this source: mail, chat, stock or order records.
