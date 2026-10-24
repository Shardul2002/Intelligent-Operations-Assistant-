"""Read a trace.

    python -m mrc.tracing show    <trace.jsonl>                 # timeline: one line per stage / call
    python -m mrc.tracing show    <trace.jsonl> --full          # ...with messages, tool results, stage outputs
    python -m mrc.tracing show    <trace.jsonl> --stage planner # what the planner received and produced
    python -m mrc.tracing metrics <trace.jsonl>                 # counts per stage and in total, as JSON
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mrc.tracing import metrics, timeline


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console default (cp1252) chokes on non-ASCII text
    parser = argparse.ArgumentParser(prog="python -m mrc.tracing", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="print the timeline")
    show.add_argument("trace", type=Path)
    show.add_argument("--full", action="store_true", help="include each event's detail")
    show.add_argument("--stage", help="print one stage's full input and output instead of the timeline")
    met = sub.add_parser("metrics", help="print computed metrics as JSON")
    met.add_argument("trace", type=Path)
    args = parser.parse_args()

    events = metrics.load_events(args.trace)
    if args.command == "metrics":
        print(json.dumps(metrics.compute(events), indent=2, ensure_ascii=False))
    elif args.stage:
        print(timeline.render_stage(events, args.stage), end="")
    else:
        print(timeline.render(events, full=args.full), end="")


if __name__ == "__main__":
    main()
