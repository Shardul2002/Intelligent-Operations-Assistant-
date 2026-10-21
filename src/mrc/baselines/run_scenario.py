"""Feed a scenario card's question to a baseline and print the transcript + answer.

This is a manual eyeball check for now ("B2 gives first numbers", project.md P0 exit
criterion) - not the scored evaluation harness, which is a separate P1+ deliverable
under src/mrc/eval/.

Usage:
    python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml
    python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml --baseline b1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

from mrc.baselines import b1_no_tools
from mrc.baselines.b2_single_agent import run_sync as run_b2


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console default (cp1252) chokes on model output
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path, help="Path to a scenario card YAML file")
    parser.add_argument("--question-index", type=int, default=0, help="Which question variant to ask")
    parser.add_argument("--baseline", choices=["b1", "b2"], default="b2")
    args = parser.parse_args()

    card = yaml.safe_load(args.scenario.read_text())
    question = card["questions"][args.question_index]
    print(f"Q: {question}\n")

    if args.baseline == "b1":
        answer = b1_no_tools.run(question)
        print("--- answer (B1: no tools) ---")
        print(answer)
        return

    result = run_b2(question)
    print("--- tool calls ---")
    for call in result.tool_calls:
        print(f"[{call.server}.{call.tool}] args={call.args}")
        print(f"  -> {call.result}")

    print("\n--- answer (B2: single agent, all tools) ---")
    print(result.answer)
    print(f"\n(stop_reason={result.stop_reason}, tool_calls={len(result.tool_calls)})")


if __name__ == "__main__":
    main()
