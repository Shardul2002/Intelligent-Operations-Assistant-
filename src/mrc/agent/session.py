"""A conversation with the agent (FR-S1, FR-S2; project.md D43): what survives from one turn to the next.

A session holds the gathering conversation (the model's messages, tool calls and results), a snapshot of the run state (evidence,
calculations, data results, provenance, signals, the plan and its sources), the turns so far with their cards, and the clarifying
question the user has not yet answered. It is plain JSON, saved under results/sessions/ (override with MRC_SESSIONS_DIR), so a
conversation survives a restart and a trace can be replayed against it.

What it is for:
- clarify and resume: `ask_user` ends a turn; the user's reply is the next turn and the run continues where it stopped;
- follow-ups: the next question starts from the evidence already gathered, so the agent fetches only what is new;
- what-ifs: a hypothetical turn is answered against the same evidence, and its card shows the earlier answer for comparison.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]


def sessions_dir() -> Path:
    return Path(os.environ.get("MRC_SESSIONS_DIR", REPO_ROOT / "results/sessions"))


@dataclass
class Session:
    session_id: str
    as_of: str
    messages: list[dict[str, Any]] = field(default_factory=list)  # the gathering conversation, system prompt first
    state: dict[str, Any] = field(default_factory=dict)           # _Run.snapshot()
    turns: list[dict[str, Any]] = field(default_factory=list)     # {user, outcome, card, question_for_user, trace_id}
    pending: str | None = None                                    # a clarifying question waiting for the user's answer

    @classmethod
    def new(cls, as_of: str) -> "Session":
        return cls(session_id=uuid.uuid4().hex[:12], as_of=as_of)

    @property
    def path(self) -> Path:
        return sessions_dir() / f"{self.session_id}.json"

    def last_card(self) -> dict[str, Any] | None:
        """The card of the most recent turn that produced one, for a follow-up or a what-if to compare with."""
        return next((t["card"] for t in reversed(self.turns) if t.get("card") and t.get("outcome") == "answered"), None)

    def history(self) -> str:
        """What was asked and answered so far, one short entry per turn, for the answer step's fresh context."""
        lines = []
        for t in self.turns:
            card = t.get("card") or {}
            answer = (f"{card.get('verdict')}: {card.get('headline')}" if t.get("outcome") == "answered" else
                      f"asked the user: {t.get('question_for_user')}" if t.get("outcome") == "clarify" else str(t.get("outcome")))
            lines.append(f"- The user said: {t['user']}\n  Result: {answer}")
        return "\n".join(lines)

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"session_id": self.session_id, "as_of": self.as_of, "messages": self.messages, "state": self.state,
                                         "turns": self.turns, "pending": self.pending}, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        return self.path

    @classmethod
    def load(cls, session_id: str) -> "Session":
        data = json.loads((sessions_dir() / f"{session_id}.json").read_text(encoding="utf-8"))
        return cls(**data)
