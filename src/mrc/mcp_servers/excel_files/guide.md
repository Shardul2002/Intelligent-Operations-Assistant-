# excel_files - spreadsheets (read-only)

- The stores' stock spreadsheets, one workbook per store (on-hand, quality-hold and last-counted date per material), a supplier
  scorecard (on-time rate, average delay and rating per supplier) and a log of expedite requests (fee, approver, status).
- Each file keeps its own layout. Title rows, two-row headers, merged cells and column order differ, and some columns and sheets
  are hidden. Quantities may be text with a unit ("358.9 kg") or a bare number, percentages may be written 0.92 or "95%", dates
  come in mixed formats, and formula cells may have no stored value and are not evaluated.
- `read_table` normalises a sheet and lists what it assumed or skipped in `warnings`; read them. Hidden sheets are named there
  and read only by name.
- The stock sheets are an independent record of stock, not a copy of the ERP, so the two can disagree. The scorecard and the log
  are kept by people and can lag what has happened since.
- Suppliers are written under short names, and some rows carry no supplier id.
- Not in this source: BOMs, purchase orders, reservations, project dates, contract terms.
