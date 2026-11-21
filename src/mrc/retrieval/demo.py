"""Show how the retrievers rank a text source for a query, side by side.

    python -m mrc.retrieval.demo "what do we pay if we ship late"
    python -m mrc.retrieval.demo --source emails "will the plate arrive late" "expedite fee"
    python -m mrc.retrieval.demo --source chat "anything on hold"       # sources: docs (default), emails, chat

The first run downloads the embedding model and caches it; later runs are quick. Needs `python tasks.py data`.
"""

from __future__ import annotations

import sys

from mrc.mcp_servers.chat_notes import queries as chat
from mrc.mcp_servers.doc_store import queries as docs
from mrc.mcp_servers.emails import queries as emails
from mrc.retrieval.hybrid import HybridIndex

SHOWN = 4


def _corpus(source: str) -> tuple[list[str], list[str]]:
    """(label, indexed text) for every item of a source, exactly as its hybrid search indexes them."""
    if source == "emails":
        entries, texts = emails._index_entries()
        return [m["message_id"] for _, m in entries], texts
    if source == "chat":
        entries, texts = chat._index_entries()
        return [m["message_id"] if kind == "chat" else t["minutes_id"] for kind, t, m in entries], texts
    entries, texts = docs._index_entries(docs._load_all())
    return [f"{d['contract_id']} v{d['version']} cl.{c['clause']}" for d, c in entries], texts


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    source = "docs"
    if args[:1] == ["--source"] and len(args) >= 2:
        source, args = args[1], args[2:]
    if source not in ("docs", "emails", "chat"):
        raise SystemExit("--source must be docs, emails or chat")
    labels, texts = _corpus(source)
    index = HybridIndex(texts)
    print(f"{len(texts)} {source} items indexed")
    for query in args or ["what do we pay if we ship late"]:
        print(f"\nQ: {query}")
        for mode in ("bm25", "vector", "hybrid"):
            hits = index.search(query, k=SHOWN, mode=mode)
            shown = ", ".join(f"{labels[h.index]} ({h.score:.3f})" for h in hits) or "(nothing)"
            print(f"  {mode:<7} {shown}")


if __name__ == "__main__":
    main()
