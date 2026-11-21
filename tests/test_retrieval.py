"""Hybrid retrieval: BM25 and vector search fused by rank. A fake embedder with a tiny synonym table stands in for the real
model, so these tests need no download and are deterministic; what they check is the retrieval logic."""

import numpy as np
import pytest

from mrc.retrieval import hybrid
from mrc.retrieval.hybrid import BM25, HybridIndex, tokenize

CONCEPTS = [{"penalty", "damages", "fine", "fines", "penalties"}, {"delivery", "dispatch", "ship", "shipping", "late", "delay"},
            {"cap", "maximum", "limit", "exceed"}, {"value", "price", "cost"}]


class FakeEmbedder:
    """Counts concept words, so 'fines' and 'penalty' land in the same dimension; plus a hashed word so no vector is zero."""

    def _vec(self, text):
        v = np.zeros(len(CONCEPTS) + 8, dtype=np.float32)
        for t in tokenize(text):
            for i, group in enumerate(CONCEPTS):
                if t in group:
                    v[i] += 1.0
            v[len(CONCEPTS) + hash(t) % 8] += 0.05
        return v / np.linalg.norm(v)

    def passages(self, texts):
        return np.array([self._vec(t) for t in texts])

    def query(self, text):
        return self._vec(text)


TEXTS = [
    "CTR-PRJ-1002 clause 4.1 Delay Damages: the Supplier shall pay damages of 0.5% for each full week of delay.",
    "CTR-PRJ-1002 clause 3.1 Price: the Contract Value is INR 20,000,000.",
    "CTR-PRJ-1002 clause 4.2 Cap: total damages shall not exceed 10% of the Contract Value.",
    "CTR-PRJ-1001 clause 2.1 Dispatch Milestone: dispatch on or before 1 December 2026.",
]


def test_tokens_split_identifiers_so_both_halves_can_match():
    assert tokenize("MAT-0211 STORE-A, clause 4.1") == ["mat", "0211", "store", "a", "clause", "4", "1"]


def test_bm25_finds_an_exact_identifier_and_nothing_for_unseen_words():
    bm = BM25(TEXTS)
    scores = bm.scores("CTR-PRJ-1001")
    assert max(range(len(TEXTS)), key=scores.__getitem__) == 3
    assert bm.scores("zebra") == [0.0] * len(TEXTS)


def test_the_vector_side_finds_a_paraphrase_that_shares_no_word_with_the_clause():
    index = HybridIndex(TEXTS, FakeEmbedder())
    assert index.search("fines", mode="bm25") == []  # no clause contains the word
    top = index.search("fines", k=1, mode="vector")[0]
    assert top.index in (0, 2) and top.bm25_rank is None and top.vector_rank == 1
    assert index.search("fines", k=1)[0].index in (0, 2)  # hybrid keeps what only the vectors found


def test_a_chunk_found_by_both_rankers_outranks_one_found_by_only_one():
    index = HybridIndex(TEXTS, FakeEmbedder())
    hits = index.search("damages for delay", k=4)  # clause 4.1 has both the words and the concepts
    assert hits[0].index == 0 and hits[0].bm25_rank is not None and hits[0].vector_rank is not None
    assert hits[0].score > hits[1].score
    assert hits[0].score == pytest.approx(1 / (hybrid.RRF_K + hits[0].bm25_rank) + 1 / (hybrid.RRF_K + hits[0].vector_rank))


def test_an_exact_identifier_still_wins_in_hybrid_where_the_vectors_are_blind_to_it():
    hits = HybridIndex(TEXTS, FakeEmbedder()).search("CTR-PRJ-1001 dispatch", k=2)
    assert hits[0].index == 3 and hits[0].bm25_rank == 1


def test_modes_and_empty_corpus_are_handled():
    index = HybridIndex(TEXTS, FakeEmbedder())
    assert [h.bm25_rank for h in index.search("damages", mode="bm25")][0] == 1
    assert all(h.bm25_rank is None for h in index.search("damages", mode="vector"))
    assert HybridIndex([], FakeEmbedder()).search("anything") == []


def test_the_doc_store_search_is_keyword_by_default_and_hybrid_when_asked(monkeypatch):
    from mrc.mcp_servers.doc_store import queries

    monkeypatch.delenv(queries.SEARCH_MODE_ENV, raising=False)
    assert queries.search_mode() == "keyword"
    keyword = queries.search_docs("fines for late dispatch")
    monkeypatch.setenv(queries.SEARCH_MODE_ENV, "hybrid")
    monkeypatch.setattr(hybrid, "_EMBEDDER", FakeEmbedder())
    assert queries.search_mode() == "hybrid"
    result = queries.search_docs("fines for late dispatch")
    assert result["count"] > 0 and all("ranked_by" in r and "snippet" in r for r in result["rows"])
    assert any(r["ranked_by"]["vector"] is not None for r in result["rows"])
    assert "ranked_by" not in (keyword["rows"][0] if keyword.get("rows") else {})  # keyword rows are unchanged


def test_b3_is_b2_with_doc_search_switched_to_hybrid():
    from mrc.baselines import b2_single_agent, b3_hybrid_rag

    assert b3_hybrid_rag.SERVERS["doc_store"].env["MRC_DOC_SEARCH"] == "hybrid"
    assert b3_hybrid_rag.SERVERS["emails"].env["MRC_DOC_SEARCH"] == "hybrid"
    assert b3_hybrid_rag.SERVERS["chat_notes"].env["MRC_DOC_SEARCH"] == "hybrid"
    assert "MRC_DOC_SEARCH" not in (b2_single_agent.SERVERS["doc_store"].env or {})
    assert set(b3_hybrid_rag.SERVERS) == set(b2_single_agent.SERVERS) and b3_hybrid_rag.PROMPT_VERSION == b2_single_agent.PROMPT_VERSION


class _StubModel:
    """Stands in for the fastembed model: records what it was asked to embed."""

    def __init__(self):
        self.calls = []

    def passage_embed(self, texts):
        self.calls.append(list(texts))
        for t in texts:
            yield np.array([float(len(t)), 1.0, 0.0], dtype=np.float32)


def test_the_embedding_cache_is_per_text_so_a_subset_or_a_restart_embeds_nothing_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(hybrid, "CACHE_DIR", tmp_path)
    first = hybrid.FastEmbedder()
    first._model = stub = _StubModel()
    a = first.passages(["alpha", "beta"])
    first.passages(["beta", "gamma"])  # only the new text is embedded
    assert stub.calls == [["alpha", "beta"], ["gamma"]]
    assert np.allclose(np.linalg.norm(a, axis=1), 1.0)  # normalised, order kept
    again = hybrid.FastEmbedder()  # a new process: the vectors come from the file
    again._model = stub2 = _StubModel()
    b = again.passages(["gamma", "alpha"])
    assert stub2.calls == [] and b.shape == (2, 3) and np.allclose(b[1], a[0])


def test_every_text_source_names_the_texts_it_indexes_and_the_warm_up_embeds_them_all(tmp_path, monkeypatch):
    from pathlib import Path

    if not (Path(__file__).resolve().parents[1] / "data/chat").exists():
        pytest.skip("run `python tasks.py data` first")
    from mrc.retrieval import warm

    monkeypatch.setattr(hybrid, "CACHE_DIR", tmp_path)
    texts = warm.collect()
    assert set(texts) == {"doc_store", "emails", "chat_notes"} and all(len(v) > 0 for v in texts.values())
    assert len(texts["emails"]) == 42 and len(texts["chat_notes"]) == 29  # 42 messages; 25 messages + 4 minute-sets
    assert warm.run(FakeEmbedder()) == {k: len(v) for k, v in texts.items()}
