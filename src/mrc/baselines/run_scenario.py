"""Feed a scenario card's question to a baseline and print the transcript + answer.

This is a manual check for now - not the scored evaluation harness, which is a separate P1+
deliverable under src/mrc/eval/. Every run writes a trace (results/traces/<trace_id>.jsonl plus a
readable .timeline.txt beside it); see src/mrc/tracing/README.md for how to read one.

Usage:
    python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml
    python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml --baseline b1
    python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml --baseline b3   # B2 + hybrid text search
    python -m mrc.baselines.run_scenario scenarios/dev/qf1_alpha_dispatch_sql_only_01.yaml --baseline b4
    python -m mrc.baselines.run_scenario <card> --trace-dir /tmp/scratch      # keep a throwaway run out of results/
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

from mrc.agent import agent as b4_agent
from mrc.agent.config import load_config
from mrc.baselines import b1_no_tools, b2_single_agent, b3_hybrid_rag, llm_client
from mrc.tracing.tracer import DEFAULT_OUT_DIR, Tracer


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console default (cp1252) chokes on model output
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path, help="Path to a scenario card YAML file")
    parser.add_argument("--question-index", type=int, default=0, help="Which question variant to ask")
    parser.add_argument("--baseline", choices=["b1", "b2", "b3", "b4"], default="b2")
    parser.add_argument("--trace-dir", type=Path, default=DEFAULT_OUT_DIR, help="Where to write the trace")
    args = parser.parse_args()

    card = yaml.safe_load(args.scenario.read_text())
    question = card["questions"][args.question_index]
    print(f"Q: {question}\n")

    prompt = {"b1": b1_no_tools.PROMPT_VERSION, "b2": b2_single_agent.PROMPT_VERSION,
              "b3": b3_hybrid_rag.PROMPT_VERSION}.get(args.baseline)
    versions = load_config().prompt_versions if args.baseline == "b4" else {"system_prompt": prompt}
    with Tracer(
        args.trace_dir, question=question, system=args.baseline, scenario=card["id"], as_of=card.get("as_of"),
        model=llm_client.model(), prompt_versions=versions,
        config={"provider": os.environ.get("LLM_PROVIDER", "groq"), "max_tokens": llm_client.max_tokens(),
                "question_index": args.question_index,
                "servers": sorted(b2_single_agent.SERVERS) if args.baseline in ("b2", "b3", "b4") else []},
    ) as tracer:
        if args.baseline == "b1":
            answer = b1_no_tools.run(question, tracer)
            print("--- answer (B1: no tools) ---")
            print(answer)
        elif args.baseline == "b4":
            result = b4_agent.run_sync(question, tracer, card.get("as_of"))
            print(f"--- B4 outcome: {result.outcome} ---")
            if result.question_for_user:
                print(result.question_for_user)
            if result.card:
                print(result.card.model_dump_json(indent=2))
            print(f"\n(tool_calls={result.tool_calls}, unresolved_violations={len(result.violations)})")
        else:
            result = (b3_hybrid_rag if args.baseline == "b3" else b2_single_agent).run_sync(question, tracer)
            print("--- tool calls ---")
            for call in result.tool_calls:
                print(f"[{call.server}.{call.tool}] args={call.args}")
                print(f"  -> {call.result}")
            print(f"\n--- answer ({args.baseline.upper()}: single agent, all tools) ---")
            print(result.answer)
            print(f"\n(stop_reason={result.stop_reason}, tool_calls={len(result.tool_calls)})")

    print(f"\ntrace:    {tracer.path}")
    print(f"timeline: {tracer.path.with_name(tracer.path.stem + '.timeline.txt')}")


if __name__ == "__main__":
    main()
