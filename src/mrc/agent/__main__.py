"""Ask the B4 agent a question.

    python -m mrc.agent "Can we dispatch Project Alpha by 22 Nov? What is blocking?"

Writes a trace (results/traces/, see src/mrc/tracing/README.md) and prints the answer card.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

from mrc.agent import orchestrator
from mrc.agent.config import load_config, world_as_of
from mrc.agent.models import Outcome
from mrc.baselines import llm_client
from mrc.tracing.tracer import DEFAULT_OUT_DIR, Tracer


def run_traced(question: str, *, scenario: str | None = None, trace_dir: Path = DEFAULT_OUT_DIR) -> tuple[Outcome, Tracer]:
    cfg, as_of = load_config(), world_as_of()
    with Tracer(trace_dir, question=question, system="b4", scenario=scenario, as_of=as_of, model=llm_client.model(),
                prompt_versions=cfg.prompt_versions, config=cfg.model_dump()) as tracer:
        outcome = asyncio.run(orchestrator.run(question, tracer, as_of, cfg))
    return outcome, tracer


def print_outcome(outcome: Outcome, tracer: Tracer) -> None:
    if outcome.kind != "card":
        print(f"[{outcome.kind}] {outcome.message}")
        for o in outcome.options:
            print(f"  - {o}")
    else:
        c = outcome.card
        print(f"VERDICT: {c.verdict}   CONFIDENCE: {c.confidence}\n{c.headline}\n")
        for k in c.key_numbers:
            print(f"  {k.label}: {k.text}")
        for line in c.why:
            print(f"  * {line}")
        if c.conflicts_and_caveats:
            print("\nConflicts and caveats:")
            for line in c.conflicts_and_caveats:
                print(f"  - {line}")
        if c.not_verified:
            print("\nNot verified: " + "; ".join(c.not_verified))
    print(f"\ntrace:    {tracer.path}\ntimeline: {tracer.path.with_name(tracer.path.stem + '.timeline.txt')}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question")
    parser.add_argument("--trace-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()
    print_outcome(*run_traced(args.question, trace_dir=args.trace_dir))


if __name__ == "__main__":
    main()
