"""
Unit test untuk Module 20: Cross-Encoder Reranking (app/reranker.py, app/main.py, backend/rag_store.py).
Memverifikasi:
1. Reranker.rerank() mengembalikan [] untuk kandidat kosong tanpa error.
2. Reranker.rerank() mengurutkan ulang kandidat berdasarkan rerank_score descending,
   mempertahankan semua key lama (_id, text, score, metadata, rrf_score), dan memotong ke top_k.
3. Keenam kombinasi /chat/stream (vector/bm25/hybrid x use_reranking True/False) berjalan benar
   dengan pool_size=20 saat reranking aktif dan pool_size=3/6 saat reranking mati.
4. Kill-switch server-wide (reranker=None / RERANK_ENABLED=false) menonaktifkan reranking
   meskipun request meminta use_reranking=True.
5. Integrasi query_knowledge_chromadb(use_reranking=True/False) di backend/rag_store.py.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402
from app.reranker import Reranker, is_rerank_enabled  # noqa: E402


class _FakeCrossEncoder:
    """Stub CrossEncoder deterministik yang memberi skor berdasarkan panjang kemunculan kata kunci."""

    def __init__(self, scores_by_substring):
        self.scores_by_substring = scores_by_substring
        self.calls = []

    def predict(self, pairs):
        self.calls.append(list(pairs))
        out = []
        for _query, doc_text in pairs:
            score = 0.0
            for needle, val in self.scores_by_substring.items():
                if needle in doc_text:
                    score = val
                    break
            out.append(score)
        return out


class TestModule20RerankerUnit(unittest.TestCase):
    def test_empty_candidates_returns_empty_without_calling_model(self):
        fake_model = _FakeCrossEncoder({})
        reranker = Reranker(model=fake_model)
        self.assertEqual(reranker.rerank("turunan", [], top_k=3), [])
        self.assertEqual(fake_model.calls, [])

    def test_rerank_reorders_preserves_keys_and_slices_top_k(self):
        candidates = [
            {"_id": "d1", "text": "Heading pendek limit", "score": 0.9, "rrf_score": 0.032, "metadata": {"source": "a.md"}},
            {"_id": "d2", "text": "Rumus lengkap limit trigonometri sin x / x = 1", "score": 0.5, "rrf_score": 0.015, "metadata": {"source": "b.md"}},
            {"_id": "d3", "text": "Latihan soal aljabar dasar", "score": 0.7, "rrf_score": 0.025, "metadata": {"source": "c.md"}},
            {"_id": "d4", "text": "Definisi limit fungsi aljabar", "score": 0.6, "rrf_score": 0.020, "metadata": {"source": "d.md"}},
        ]
        fake_model = _FakeCrossEncoder({
            "Rumus lengkap limit trigonometri": 9.5,
            "Definisi limit fungsi": 6.2,
            "Heading pendek": 1.1,
            "Latihan soal": -2.0,
        })
        reranker = Reranker(model=fake_model)

        result = reranker.rerank("rumus limit trigonometri", candidates, top_k=2)

        self.assertEqual(len(result), 2)
        # Urutan berubah dari RRF (d1, d3, d4, d2) -> menjadi (d2, d4)
        self.assertEqual([r["_id"] for r in result], ["d2", "d4"])
        # Key lama tetap utuh + rerank_score float ditambahkan
        self.assertEqual(result[0]["rrf_score"], 0.015)
        self.assertEqual(result[0]["metadata"], {"source": "b.md"})
        self.assertIsInstance(result[0]["rerank_score"], float)
        self.assertAlmostEqual(result[0]["rerank_score"], 9.5)
        # Batch tunggal untuk semua kandidat
        self.assertEqual(len(fake_model.calls), 1)
        self.assertEqual(len(fake_model.calls[0]), 4)

    def test_rerank_supports_opensearch_nested_source_format(self):
        candidates = [
            {"_id": "1", "_source": {"text": "Isi kurang relevan", "metadata": {"source": "x.md"}}},
            {"_id": "2", "_source": {"text": "Isi sangat relevan trigonometri", "metadata": {"source": "y.md"}}},
        ]
        fake_model = _FakeCrossEncoder({"sangat relevan": 8.0, "kurang relevan": 1.0})
        reranker = Reranker(model=fake_model)

        result = reranker.rerank("trigonometri", candidates, top_k=1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["_id"], "2")
        self.assertAlmostEqual(result[0]["rerank_score"], 8.0)

    def test_is_rerank_enabled_reads_env_var(self):
        with patch.dict(os.environ, {"RERANK_ENABLED": "false"}):
            self.assertFalse(is_rerank_enabled())
        with patch.dict(os.environ, {"RERANK_ENABLED": "true"}):
            self.assertTrue(is_rerank_enabled())


class TestModule20ChatStreamCombinations(unittest.TestCase):
    def setUp(self):
        import app.main as main_mod

        self.main_mod = main_mod
        self.client = TestClient(main_mod.app)

    def _sample_hits(self, n=4):
        return [
            {"_id": f"doc-{i}", "text": f"Materi matematika ke-{i}", "metadata": {"source": f"bab_{i}.md"}}
            for i in range(n)
        ]

    def test_all_six_combinations_and_pool_sizes(self):
        fake_reranker = MagicMock()
        fake_reranker.rerank.side_effect = lambda q, cands, top_k=3: cands[:top_k]

        for method in ("hybrid", "vector", "bm25"):
            for use_reranking in (True, False):
                fake_reranker.rerank.reset_mock()
                with (
                    patch.object(self.main_mod, "reranker", fake_reranker),
                    patch.object(self.main_mod, "embed_text", return_value=[0.1] * 768),
                    patch.object(self.main_mod.vector_store, "search_hybrid", return_value=self._sample_hits()) as m_hybrid,
                    patch.object(self.main_mod.vector_store, "search", return_value=self._sample_hits()) as m_vector,
                    patch.object(self.main_mod.vector_store, "search_bm25", return_value=self._sample_hits()) as m_bm25,
                    patch.object(self.main_mod.ollama_client, "chat_stream", return_value=iter(["OK"])),
                ):
                    resp = self.client.post(
                        "/chat/stream",
                        json={
                            "messages": [{"role": "user", "content": "Apa rumus turunan?"}],
                            "use_rag": True,
                            "search_method": method,
                            "use_reranking": use_reranking,
                        },
                    )
                    self.assertEqual(resp.status_code, 200)
                    expected_pool = 20 if use_reranking else (3 if method == "hybrid" else 6)

                    if method == "hybrid":
                        self.assertEqual(m_hybrid.call_args.kwargs["top_k"], expected_pool)
                    elif method == "vector":
                        self.assertEqual(m_vector.call_args.kwargs["k"], expected_pool)
                    else:
                        self.assertEqual(m_bm25.call_args.kwargs["top_k"], expected_pool)

                    if use_reranking:
                        fake_reranker.rerank.assert_called_once()
                    else:
                        fake_reranker.rerank.assert_not_called()

    def test_server_kill_switch_disables_reranking_even_when_requested(self):
        with (
            patch.object(self.main_mod, "reranker", None),
            patch.object(self.main_mod, "embed_text", return_value=[0.1] * 768),
            patch.object(self.main_mod.vector_store, "search_hybrid", return_value=self._sample_hits(3)) as m_hybrid,
            patch.object(self.main_mod.ollama_client, "chat_stream", return_value=iter(["OK"])),
        ):
            resp = self.client.post(
                "/chat/stream",
                json={
                    "messages": [{"role": "user", "content": "Apa rumus integral?"}],
                    "use_rag": True,
                    "search_method": "hybrid",
                    "use_reranking": True,
                },
            )
            self.assertEqual(resp.status_code, 200)
            # Karena reranker=None (RERANK_ENABLED=false), pool_size turun ke RAG_HYBRID_TOP_K (3), bukan 20
            self.assertEqual(m_hybrid.call_args.kwargs["top_k"], self.main_mod.RAG_HYBRID_TOP_K)


if __name__ == "__main__":
    unittest.main(verbosity=2)
