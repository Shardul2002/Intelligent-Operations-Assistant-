"""Hybrid retrieval over text: BM25 (exact words and identifiers) plus vector search (paraphrase), merged by reciprocal
rank fusion. For the text sources only; SQL and Excel stay typed tools (project.md D32).

Why both: BM25 is strong on exact tokens such as `CTR-PRJ-1002` or "clause 4.1", which embeddings handle poorly; vectors
find "damages for late delivery" when the clause says "penalty", which BM25 cannot. Reciprocal rank fusion needs no score
calibration between the two: a chunk's fused score is the sum of 1 / (RRF_K + rank) over the rankers that returned it.

No vector database: the corpus is a few hundred chunks, so the vectors are a numpy matrix and a search is one matrix
product. A real store becomes worth its setup when the corpus is large enough for that to be slow.

The embedder is injectable (tests use a fake one); `get_embedder()` returns the real one, a small local ONNX model
(fastembed), loaded lazily so importing this module costs nothing and an index built without vectors never loads it.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import numpy as np

MODEL_NAME = "BAAI/bge-small-en-v1.5"  # 384 dimensions, about 130 MB, runs on CPU without torch
RRF_K = 60  # the usual constant: damps the lead of rank 1 over rank 2
POOL = 20   # how many of each ranker's results are fused
BM25_K1, BM25_B = 1.5, 0.75
CACHE_DIR = Path(__file__).resolve().parents[3] / "data" / "cache"  # under data/, which is gitignored and regenerable

Mode = Literal["hybrid", "bm25", "vector"]


def tokenize(text: str) -> list[str]:
    """Lower-case alphanumeric tokens; an identifier like MAT-0211 gives 'mat' and '0211', so both halves can match."""
    return re.findall(r"[a-z0-9]+", text.lower())


class BM25:
    """Okapi BM25 over a fixed list of texts."""

    def __init__(self, texts: list[str]) -> None:
        self.docs = [Counter(tokenize(t)) for t in texts]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        frequency = Counter(term for d in self.docs for term in d)
        n = len(self.docs)
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in frequency.items()}

    def scores(self, query: str) -> list[float]:
        terms = tokenize(query)
        out = []
        for doc, length in zip(self.docs, self.lengths):
            norm = BM25_K1 * (1 - BM25_B + BM25_B * length / self.avg) if self.avg else BM25_K1
            out.append(sum(self.idf.get(t, 0.0) * doc[t] * (BM25_K1 + 1) / (doc[t] + norm) for t in terms if t in doc))
        return out


class Embedder(Protocol):
    def passages(self, texts: list[str]) -> np.ndarray: ...
    def query(self, text: str) -> np.ndarray: ...


class FastEmbedder:
    """The real embedder. Vectors are normalised, so a dot product is the cosine. Passage vectors are cached on disk, one
    per text (keyed by the model and the text itself), so a restart does not re-embed anything and a search over a subset of
    a corpus (one contract, one PO, one channel) uses the vectors of the whole corpus."""

    def __init__(self, model_name: str = MODEL_NAME) -> None:
        self.model_name = model_name
        self._model = None
        self._cache: dict[str, np.ndarray] | None = None

    def _load(self):
        if self._model is None:
            import os

            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # Windows without developer mode: copy, don't warn
            from fastembed import TextEmbedding  # imported here: heavy, and not needed unless vectors are used

            # the model is cached under data/cache (not the system temp folder, which gets cleared and forces a re-download)
            self._model = TextEmbedding(model_name=self.model_name, cache_dir=str(CACHE_DIR / "models"))
        return self._model

    @staticmethod
    def _normalise(m: np.ndarray) -> np.ndarray:
        return m / np.maximum(np.linalg.norm(m, axis=-1, keepdims=True), 1e-12)

    def _key(self, text: str) -> str:
        return "t" + hashlib.sha1((self.model_name + "\x00" + text).encode("utf-8")).hexdigest()[:24]

    def _cache_path(self) -> Path:
        return CACHE_DIR / "passages.npz"

    def _load_cache(self) -> dict[str, np.ndarray]:
        if self._cache is None:
            path = self._cache_path()
            try:
                with np.load(path) as stored:
                    self._cache = {k: stored[k] for k in stored.files}
            except (OSError, ValueError):
                self._cache = {}
        return self._cache

    def passages(self, texts: list[str]) -> np.ndarray:
        cache = self._load_cache()
        keys = [self._key(t) for t in texts]
        missing = {k: t for k, t in zip(keys, texts) if k not in cache}
        if missing:
            vectors = self._normalise(np.array(list(self._load().passage_embed(list(missing.values()))), dtype=np.float32))
            cache.update(dict(zip(missing, vectors)))
            try:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                np.savez(self._cache_path(), **cache)
            except OSError:  # a read-only checkout still works, just without the cache
                pass
        return np.array([cache[k] for k in keys], dtype=np.float32).reshape(len(keys), -1)

    def query(self, text: str) -> np.ndarray:
        return self._normalise(np.array(list(self._load().query_embed([text])), dtype=np.float32))[0]


_EMBEDDER: Embedder | None = None


def get_embedder() -> Embedder:
    global _EMBEDDER
    if _EMBEDDER is None:
        _EMBEDDER = FastEmbedder()
    return _EMBEDDER


@dataclass(frozen=True)
class Hit:
    index: int            # position of the chunk in the list the index was built from
    score: float          # fused score (hybrid), BM25 score (bm25) or cosine (vector)
    bm25_rank: int | None  # 1-based rank in the BM25 results, None if it was not among them
    vector_rank: int | None


class HybridIndex:
    def __init__(self, texts: list[str], embedder: Embedder | None = None) -> None:
        self.texts = texts
        self.bm25 = BM25(texts)
        self._embedder = embedder
        self._vectors: np.ndarray | None = None

    def _matrix(self) -> np.ndarray:
        if self._vectors is None:
            self._vectors = (self._embedder or get_embedder()).passages(self.texts)
        return self._vectors

    def _bm25_ranking(self, query: str) -> list[tuple[int, float]]:
        scored = [(i, s) for i, s in enumerate(self.bm25.scores(query)) if s > 0]
        return sorted(scored, key=lambda p: (-p[1], p[0]))[:POOL]

    def _vector_ranking(self, query: str) -> list[tuple[int, float]]:
        if not self.texts:
            return []
        sims = self._matrix() @ (self._embedder or get_embedder()).query(query)
        order = sorted(range(len(sims)), key=lambda i: (-float(sims[i]), i))[:POOL]
        return [(i, float(sims[i])) for i in order]

    def search(self, query: str, k: int = 5, mode: Mode = "hybrid") -> list[Hit]:
        keyword = self._bm25_ranking(query) if mode in ("hybrid", "bm25") else []
        semantic = self._vector_ranking(query) if mode in ("hybrid", "vector") else []
        b_rank = {i: r for r, (i, _) in enumerate(keyword, 1)}
        v_rank = {i: r for r, (i, _) in enumerate(semantic, 1)}
        if mode == "bm25":
            return [Hit(i, s, b_rank[i], None) for i, s in keyword[:k]]
        if mode == "vector":
            return [Hit(i, s, None, v_rank[i]) for i, s in semantic[:k]]
        fused = {i: sum(1 / (RRF_K + r[i]) for r in (b_rank, v_rank) if i in r) for i in {*b_rank, *v_rank}}
        order = sorted(fused, key=lambda i: (-fused[i], i))[:k]
        return [Hit(i, fused[i], b_rank.get(i), v_rank.get(i)) for i in order]
