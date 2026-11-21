"""Show how the retrievers rank the real contract clauses for a query, side by side.

    python -m mrc.retrieval.demo "what do we pay if we ship late"
    python -m mrc.retrieval.demo "CTR-PRJ-1002 4.2" "who gets compensated when dispatch slips"

The first run downloads the embedding model (about 130 MB) and caches it; later runs are quick. Needs `python tasks.py data`.
"""

from __future__ import annotations

import sys

from mrc.mcp_servers.doc_store import queries
from mrc.retrieval.hybrid import HybridIndex

SHOWN = 4


def _clauses() -> tuple[list[str], list[str]]:
    docs = queries._load_all()
    labels, texts = [], []
    for d in docs:
        for c in d["clauses"]:
            labels.append(f"{d['contract_id']} v{d['version']} cl.{c['clause']}")
            texts.append(f"{d['contract_id']} version {d['version']} clause {c['clause']} {c['section']}: {c['text']}")
    return labels, texts


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    labels, texts = _clauses()
    index = HybridIndex(texts)
    print(f"{len(texts)} clauses indexed")
    for query in sys.argv[1:] or ["what do we pay if we ship late"]:
        print(f"\nQ: {query}")
        for mode in ("bm25", "vector", "hybrid"):
            hits = index.search(query, k=SHOWN, mode=mode)
            shown = ", ".join(f"{labels[h.index]} ({h.score:.3f})" for h in hits) or "(nothing)"
            print(f"  {mode:<7} {shown}")


if __name__ == "__main__":
    main()
