"""Embed every text the hybrid search indexes, so the cache exists before any search (project.md D35).

    python -m mrc.retrieval.warm

Run by `python tasks.py data` after the sources are generated. The cache is one vector per text under data/cache/passages.npz;
a text whose content did not change is never embedded again, so re-running after regenerating data embeds only what is new. The
first run downloads the embedding model (about 50 MB, cached under data/cache/models). Nothing here calls an LLM.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from mrc.mcp_servers.chat_notes import queries as chat
from mrc.mcp_servers.doc_store import queries as docs
from mrc.mcp_servers.emails import queries as emails
from mrc.retrieval.hybrid import CACHE_DIR, Embedder, get_embedder


def collect() -> dict[str, list[str]]:
    """source -> the texts its hybrid search indexes."""
    return {"doc_store": docs.index_texts(), "emails": emails.index_texts(), "chat_notes": chat.index_texts()}


def run(embedder: Embedder | None = None) -> dict[str, int]:
    """Embed (and cache) every indexed text; returns how many texts each source has."""
    embedder = embedder or get_embedder()
    counts = {}
    for source, texts in collect().items():
        embedder.passages(texts)
        counts[source] = len(texts)
    return counts


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    started = time.perf_counter()
    try:
        counts = run()
    except Exception as exc:  # no model, no network, or a source not generated yet: say so, do not hide it
        print(f"embedding warm-up failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    cache = Path(CACHE_DIR / "passages.npz")
    size = f"{cache.stat().st_size / 1024:.0f} KB" if cache.exists() else "not written"
    print(f"Embedded {sum(counts.values())} texts ({', '.join(f'{k} {v}' for k, v in counts.items())}) in "
          f"{time.perf_counter() - started:.1f}s; cache {cache} ({size})")


if __name__ == "__main__":
    main()
