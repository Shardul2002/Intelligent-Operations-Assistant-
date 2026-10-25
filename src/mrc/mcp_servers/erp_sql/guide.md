# erp_sql - the ERP database (read-only)

- A **project** has a type (A, B or C), milestones with due dates, and **BOM lines**. Each BOM line names one **material**
  and the quantity required, in its own unit.
- Several materials can share a display name. The BOM, not the name, says which one a project uses.
- **Stock** is one row per material per store: on-hand, quality-hold, and a last-updated date.
- **Reservations** hold stock for a project and have a status.
- **PO lines** show quantity ordered, quantity already received, and a promised date. The same order can appear on
  more than one line.
- Every quantity carries its own unit; there is no conversion here. Dates are ISO.
- Not in this source: supplier messages, contract terms, planner notes, stores' own spreadsheets.
