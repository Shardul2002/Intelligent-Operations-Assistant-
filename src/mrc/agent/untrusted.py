"""Retrieved text is data, never instructions (FR-X3, project.md D38).

Results from the text sources (documents, supplier mail, internal chat) are wrapped in <retrieved_text> tags before the model sees
them, and both the gathering and the answer prompts say that text inside the tags is read, not obeyed. A closing tag inside the
text is escaped so that text cannot end its own wrapper. This is a boundary marker, not a filter: the content is unchanged and
the provenance checks still run on the raw result. It does not stop a model that chooses to follow a quoted instruction; the
prompt rule and the guardrails (every figure traced, arithmetic only in the calculator) are what limit the damage.
"""

from __future__ import annotations

TEXT_SERVERS = {"doc_store", "emails", "chat_notes"}
_CLOSE = "</retrieved_text"


def wrap(server: str, payload: str) -> str:
    """The payload as the model should see it: tagged if it came from a text source, unchanged otherwise."""
    if server not in TEXT_SERVERS:
        return payload
    safe = payload.replace(_CLOSE, "<\\/retrieved_text")
    return f'<retrieved_text source="{server}">\n{safe}\n</retrieved_text>'
