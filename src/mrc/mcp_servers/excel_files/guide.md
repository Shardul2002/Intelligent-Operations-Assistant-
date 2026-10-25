# excel_files - the stores' stock spreadsheets (read-only)

- One workbook per store, each a physical stock sheet: on-hand, quality-hold, last-counted date, per material.
- Each store keeps its own layout. Column order, header rows and formats differ, and some columns are hidden.
- Quantities may be text with a unit ("358.9 kg") or a bare number with no unit. Dates come in mixed formats. Some
  formula cells have no stored value and are not evaluated.
- `read_table` normalises a sheet and lists what it assumed or skipped in `warnings`; read them.
- These sheets are an independent record of stock, not a copy of the ERP, so the two can disagree.
- Not in this source: BOMs, purchase orders, reservations, project dates.
