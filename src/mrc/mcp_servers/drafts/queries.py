"""Draft output (requirements.md FR-D1, FR-X2; project.md D44): the only thing in the system that writes, and it can only write a text
draft into one sandbox folder. It cannot send anything.

The file name is made here (DRAFT-0001.txt, ...): no argument is ever part of a path, so a draft cannot be written anywhere else. Every
draft starts with a line saying it is a draft and was not sent. What goes IN a draft (every figure, date and name from evidence) is
checked by the agent's guardrail before this tool is called; this server only keeps the sandbox.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "drafts"
KINDS = ("supplier_email", "internal_escalation")
MAX_BODY_CHARS = 4000
MAX_LINE_CHARS = 160
LABEL = "DRAFT - NOT SENT. Review before use; this system cannot send anything."


def drafts_dir() -> Path:
    return Path(os.environ.get("MRC_DRAFTS_DIR", REPO_ROOT / "data/drafts"))


def _as_of() -> str:
    return str(yaml.safe_load(CONFIG_PATH.read_text())["as_of"])


def _error(code: str, message: str) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": code, "message": message}}


def _one_line(text: str) -> str:
    return " ".join(str(text).split())[:MAX_LINE_CHARS]


def save_draft(kind: str, to: str, subject: str, body: str) -> dict[str, Any]:
    if kind not in KINDS:
        return _error("invalid_input", f"kind must be one of {list(KINDS)}, got {kind!r}")
    body = str(body).replace("\\n", "\n").strip()  # some models send a line break as the two characters backslash and n
    if not body:
        return _error("invalid_input", "a draft needs a body")
    if len(body) > MAX_BODY_CHARS:
        return _error("invalid_input", f"the body is {len(body)} characters; the limit is {MAX_BODY_CHARS}")
    folder = drafts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    taken = [int(m.group(1)) for p in folder.glob("DRAFT-*.txt") if (m := re.fullmatch(r"DRAFT-(\d{4})\.txt", p.name))]
    draft_id = f"DRAFT-{max(taken, default=0) + 1:04d}"
    path = folder / f"{draft_id}.txt"
    if path.resolve().parent != folder.resolve():  # cannot happen with a generated name; kept as the check the sandbox rests on
        return _error("denied", "the draft path is outside the sandbox")
    to_line, subject_line = _one_line(to), _one_line(subject)
    path.write_text(f"{LABEL}\nKind: {kind}\nTo: {to_line}\nSubject: {subject_line}\nAs of: {_as_of()}\n----\n{body}\n", encoding="utf-8")
    row = {"draft_id": draft_id, "kind": kind, "to": to_line, "subject": subject_line, "file": path.name, "words": len(body.split()), "saved": True}
    return {"source_id": SOURCE_ID, "location": f"draft:{draft_id}", "as_of": _as_of(), "count": 1, "truncated": False, "rows": [row],
            "warnings": ["a draft only: nothing was sent, and nothing can be sent from here"]}
