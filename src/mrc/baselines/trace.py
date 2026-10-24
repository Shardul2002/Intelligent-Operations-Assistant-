"""LEGACY run records (schema 1), superseded by mrc.tracing (event traces in results/traces/).
Kept only so the two hand-scored records already committed in results/baselines/ stay checkable;
nothing new writes this format.

Run records for baseline runs, so results can be compared across systems.

One JSON file per run in results/baselines/ (instructions.md section 3: one trace per query; section 8:
deterministic metrics in code). A record holds the raw material - question, every tool call with its
args and full result, the final answer, model and git commit - plus the metrics that follow mechanically
from the tool calls. Nothing here judges correctness: scoring against a scenario card belongs to
src/mrc/eval/, which can recompute everything from the raw tool calls stored here.

Records are small and meant to be committed (unlike data/, which is regenerated).
"""

from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from mrc.baselines import llm_client

REPO_ROOT = Path(__file__).resolve().parents[3]
RESULTS_DIR = REPO_ROOT / "results/baselines"
SCHEMA_VERSION = 1


def _git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                             text=True, timeout=10, check=True)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def compute_metrics(tool_calls: list[dict[str, Any]], latency_s: float | None, llm_calls: int | None,
                    prompt_tokens: int | None, completion_tokens: int | None, stop_reason: str) -> dict[str, Any]:
    """Metrics derivable from the tool calls alone. 'repeated_calls' counts calls identical (server, tool,
    args) to an earlier one - wasted budget. 'errors_returned' counts tool results carrying an error envelope."""
    errors = 0
    for call in tool_calls:
        try:
            if "error" in json.loads(call["result"]):
                errors += 1
        except (ValueError, TypeError):
            pass
    keys = [(c["server"], c["tool"], json.dumps(c["args"], sort_keys=True)) for c in tool_calls]
    return {
        "tool_calls": len(tool_calls),
        "llm_calls": llm_calls,
        "latency_s": latency_s,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "servers_used": dict(Counter(c["server"] for c in tool_calls)),
        "errors_returned": errors,
        "repeated_calls": len(keys) - len(set(keys)),
        "stop_reason": stop_reason,
    }


def build_record(
    *, baseline: str, scenario: str, question_index: int, question: str, as_of: str | None, answer: str,
    stop_reason: str, tool_calls: list[dict[str, Any]], latency_s: float | None, servers: list[str],
    llm_calls: int | None = None, prompt_tokens: int | None = None, completion_tokens: int | None = None,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "baseline": baseline,
        "scenario": scenario,
        "question_index": question_index,
        "question": question,
        "as_of": as_of,
        "git_commit": _git_commit(),
        "llm": {
            "provider": os.environ.get("LLM_PROVIDER", "groq"),
            "model": llm_client.model(),
            "max_tokens": llm_client.max_tokens(),
        },
        "servers": servers,
        "metrics": compute_metrics(tool_calls, latency_s, llm_calls, prompt_tokens, completion_tokens, stop_reason),
        "tool_calls": tool_calls,
        "answer": answer,
    }


def write_record(record: dict[str, Any], out_dir: Path = RESULTS_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    day = record["recorded_at"][:10]
    stem = f"{day}_{record['baseline']}_{record['llm']['provider']}_{record['scenario']}_q{record['question_index']}"
    path, n = out_dir / f"{stem}.json", 2
    while path.exists():  # never overwrite an earlier run
        path, n = out_dir / f"{stem}_{n}.json", n + 1
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
