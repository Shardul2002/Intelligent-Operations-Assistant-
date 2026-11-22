# supply_calc - deterministic calculations (no data of its own)

- It computes only from the numbers you pass in; it fetches nothing. Inputs come from the other sources, so each
  one should trace back to evidence.
- Same inputs always give the same result. Every result lists its `assumptions` and `warnings`.
- Units: known mass, length and count units convert; `sheet` is its own unit, not `pcs`. An unknown unit or an
  impossible conversion returns an error, never a guess.
- Bad input returns a structured error (`invalid_input`, `unknown_unit`, `incompatible_units`).
- It does no reconciliation: if two sources disagree, decide which figures to pass in.
- `availability_waterfall` takes any number of materials per call, each in its own target unit; reservation and inbound rows must name their material.
- `supplier_reliability` normalises a scorecard row; a blank is no history, not zero.
- `shift_date` moves a date by whole days, calendar or working.
- `evaluate_option` and `compare_options` check and rank ways to close a shortage (expedite, substitute, reorder); they look nothing up.
