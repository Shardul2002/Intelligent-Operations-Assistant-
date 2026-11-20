"""The comparison table: every scored trace, by scenario card and by system (B1, B2, B4; B3 is not built).

    python -m mrc.eval.compare                       # latest trace per (system, card), summary by split
    python -m mrc.eval.compare --all-runs            # average every run of a (system, card): use this for variance
    python -m mrc.eval.compare --by family           # summary by query family; or --by challenge
    python -m mrc.eval.compare --holdout-detail      # show holdout cards row by row (default: aggregate only)

Each cell is the mean card score (pass = 1, partial = 0.5, fail = 0) with the number of runs in brackets. The summary adds
the pass-rate of the verdict check, of the evidence check, and the median tool calls and prompt tokens. Holdout cards are
shown only as aggregates unless asked (instructions.md: report on the frozen holdout, never tune on its failures).
B1 and B2 are free text, read by the heuristic described in score.py, so their verdict and numbers are approximate and their
confidence and disclosure are not scored.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from mrc.eval.score import REPO_ROOT, read_run, score_run
from mrc.tracing.metrics import load_events
from mrc.tracing.tracer import DEFAULT_OUT_DIR

SYSTEMS = ("b1", "b2", "b3", "b4")
CARDS_DIR = REPO_ROOT / "scenarios"


def collect(traces_dir: Path, cards_dir: Path, latest: bool = True) -> list[dict[str, Any]]:
    """One record per scored trace: system, card, split, family, challenges, score, check results, effort."""
    rows, skipped = [], []
    for path in sorted(traces_dir.glob("*.jsonl")):
        try:
            events = load_events(path)
            if not any(e["event"] == "trace_end" for e in events):  # a run that was stopped is not a result
                skipped.append(f"{path.name} (unfinished)")
                continue
            run = read_run(events)
            if run["outcome"] == "incomplete":  # an older trace format that never recorded how the run ended
                skipped.append(f"{path.name} (no outcome recorded)")
                continue
            card_path = next(iter(sorted(cards_dir.glob(f"*/{run['scenario']}.yaml"))), None) if run["scenario"] else None
            if card_path is None or run["system"] not in SYSTEMS:
                skipped.append(path.name)
                continue
            spec = yaml.safe_load(card_path.read_text(encoding="utf-8"))
            result = score_run(run, spec, events)
        except Exception as exc:  # an unreadable or half-written trace must not hide the others
            skipped.append(f"{path.name} ({type(exc).__name__})")
            continue
        rows.append({"trace": path.name, "system": run["system"], "scenario": run["scenario"], "split": card_path.parent.name,
                     "family": spec.get("family", "?"), "challenges": spec.get("challenges") or [],
                     "score": result["score"], "checks": {c["id"]: c["result"] for c in result["checks"]},
                     "tool_calls": result["metrics"]["tool_calls"], "tokens": result["metrics"]["prompt_tokens"]})
    if latest:  # trace names start with their date and time, so the last one per (system, card) is the newest
        newest: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            newest[(r["system"], r["scenario"])] = r
        rows = list(newest.values())
    rows.sort(key=lambda r: r["trace"])
    if skipped:
        print(f"(skipped {len(skipped)} trace(s) with no scored card or system: {', '.join(skipped[:3])}"
              f"{'...' if len(skipped) > 3 else ''})", file=sys.stderr)
    return rows


def _mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def _rate(rows: list[dict[str, Any]], check: str) -> str:
    seen = [r["checks"][check] for r in rows if r["checks"].get(check) in ("pass", "partial", "fail")]
    return f"{sum(c == 'pass' for c in seen) / len(seen):.0%} ({len(seen)})" if seen else "-"


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(r, widths)).rstrip() for r in rows)


def per_card(rows: list[dict[str, Any]], systems: list[str], holdout_detail: bool) -> str:
    cells: dict[tuple[str, str], list[float]] = defaultdict(list)
    meta: dict[str, str] = {}
    for r in rows:
        cells[(r["scenario"], r["system"])].append(r["score"])
        meta[r["scenario"]] = r["split"]
    table = [["split", "card", *systems]]
    for scenario in sorted(meta, key=lambda s: (meta[s], s)):
        if meta[scenario] == "holdout" and not holdout_detail:
            continue
        table.append([meta[scenario], scenario, *[
            f"{_mean(cells[(scenario, s)])} ({len(cells[(scenario, s)])})" if cells.get((scenario, s)) else "-" for s in systems]])
    return _table(table)


def summary(rows: list[dict[str, Any]], systems: list[str], by: str) -> str:
    def groups(r: dict[str, Any]) -> list[str]:
        return {"split": [r["split"]], "family": [r["family"]], "challenge": r["challenges"] or ["-"]}[by]

    keys = sorted({g for r in rows for g in groups(r)})
    table = [[by, "system", "runs", "mean score", "verdict ok", "evidence ok", "tool calls (median)", "prompt tokens (median)"]]
    for key in [*keys, "ALL"]:
        for system in systems:
            sel = [r for r in rows if r["system"] == system and (key == "ALL" or key in groups(r))]
            if not sel:
                continue
            table.append([key, system, str(len(sel)), str(_mean([r["score"] for r in sel])), _rate(sel, "verdict"),
                          _rate(sel, "evidence"), f"{statistics.median(r['tool_calls'] for r in sel):g}",
                          f"{statistics.median(r['tokens'] for r in sel):,.0f}"])
    return _table(table)


def render(rows: list[dict[str, Any]], by: str = "split", holdout_detail: bool = False) -> str:
    systems = [s for s in SYSTEMS if any(r["system"] == s for r in rows)]
    if not rows:
        return "No scored traces found."
    missing = [s for s in ("b1", "b2", "b3", "b4") if s not in systems]
    out = [per_card(rows, systems, holdout_detail), "", summary(rows, systems, by)]
    out.append("\nsystems with no scored traces: " + (", ".join(missing) if missing else "none") + "  (b3 is not built)")
    return "\n".join(out)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--traces", type=Path, default=DEFAULT_OUT_DIR, help="directory of trace .jsonl files")
    parser.add_argument("--cards", type=Path, default=CARDS_DIR, help="directory holding dev/ val/ holdout/ cards")
    parser.add_argument("--all-runs", action="store_true", help="average every run instead of only the latest per (system, card)")
    parser.add_argument("--by", choices=["split", "family", "challenge"], default="split")
    parser.add_argument("--holdout-detail", action="store_true", help="list holdout cards row by row")
    args = parser.parse_args()
    print(render(collect(args.traces, args.cards, latest=not args.all_runs), args.by, args.holdout_detail))


if __name__ == "__main__":
    main()
