"""
Unit test untuk Module 22: Framework Evaluasi RAG
(app/evaluation.py, app/eval_testset.py, app/run_evaluation.py, app/llm_judge.py, app/ollama_client.py).
"""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import app.evaluation as eval_mod  # noqa: E402
from app.eval_testset import MATHAI_EVAL_TESTSET, QA_TESTSET  # noqa: E402
from app.evaluation import (  # noqa: E402
    evaluate_retriever,
    hit_rate_at_k,
    is_relevant,
    precision_at_k,
    reciprocal_rank,
)
from app.llm_judge import JUDGE_SYSTEM_PROMPT, judge_answer  # noqa: E402
from app.ollama_client import OllamaClient  # noqa: E402
from app.reranker import Reranker  # noqa: E402
from app.run_evaluation import evaluate, run_before_after_evaluation  # noqa: E402


class _FakeCrossEncoder:
    def __init__(self, target_keyword: str):
        self.target_keyword = target_keyword.lower()

    def predict(self, pairs):
        return [9.0 if self.target_keyword in doc.lower() else 0.5 for _, doc in pairs]


class TestModule22EvaluationMetrics(unittest.TestCase):
    def test_pure_module_has_no_http_dependency(self):
        self.assertNotIn("httpx", eval_mod.__dict__)

    def test_metrics_match_module22_dummy_example(self):
        dummy_results = [
            {"text": "Kantor cabang buka Senin-Jumat"},
            {"text": "Fotokopi KTP, Kartu Keluarga, slip gaji 3 bulan, NPWP untuk di atas 500 juta"},
            {"text": "Estimasi waktu pencairan 2-3 hari kerja"},
        ]
        must_contain = ["KTP", "Kartu Keluarga", "slip gaji", "NPWP"]

        self.assertAlmostEqual(precision_at_k(dummy_results, must_contain, k=3), 1 / 3)
        self.assertEqual(hit_rate_at_k(dummy_results, must_contain, k=3), 1.0)
        self.assertEqual(reciprocal_rank(dummy_results, must_contain), 0.5)

    def test_metrics_edge_cases_and_nested_source(self):
        self.assertFalse(is_relevant("Determinan matriks 2x2", []))
        self.assertTrue(is_relevant("DETERMINAN dan INVERS", ["determinan", "invers", "matriks", "ordo"]))
        self.assertFalse(is_relevant("Hanya determinan saja", ["determinan", "invers", "matriks", "ordo"]))

        self.assertEqual(precision_at_k([], ["matriks"], k=3), 0.0)
        self.assertEqual(precision_at_k([{"text": "matriks"}], ["matriks"], k=0), 0.0)
        self.assertEqual(hit_rate_at_k([], ["matriks"], k=3), 0.0)
        self.assertEqual(reciprocal_rank([{"text": "lain"}], ["matriks"]), 0.0)

        nested = [{"_source": {"text": "Rumus integral tentu dan luas daerah"}}]
        self.assertEqual(hit_rate_at_k(nested, ["integral", "luas"], k=3), 1.0)
        self.assertEqual(reciprocal_rank(nested, ["integral", "luas"]), 1.0)

        summary = evaluate_retriever(
            [{"question": "q", "must_contain": ["integral", "luas"]}],
            lambda _q: nested,
            k=3,
        )
        self.assertEqual(summary, {"precision@3": 1.0, "hit_rate@3": 1.0, "mrr": 1.0})

    def test_eval_testset_schema_and_alias(self):
        self.assertIs(QA_TESTSET, MATHAI_EVAL_TESTSET)
        self.assertGreaterEqual(len(QA_TESTSET), 10)
        for item in QA_TESTSET:
            self.assertIsInstance(item["question"], str)
            self.assertTrue(item["question"].strip())
            self.assertIsInstance(item["must_contain"], list)
            self.assertGreaterEqual(len(item["must_contain"]), 1)
            self.assertTrue(all(isinstance(kw, str) and kw.strip() for kw in item["must_contain"]))


class TestModule22RunEvaluationAndRerankDelta(unittest.TestCase):
    def test_before_vs_after_reranking_same_pool_and_hit_rate_20_invariance(self):
        # 20 kandidat: chunk relevan berada di peringkat #5 (di luar top-3 hybrid, masuk top-20)
        pool_20 = [
            {"_id": f"distractor-{i}", "text": f"Pengantar umum kurikulum matematika bagian {i}"}
            for i in range(19)
        ]
        pool_20.insert(
            4,
            {"_id": "relevant-matriks", "text": "Determinan matriks 2x2 adalah ad - bc dan invers matriks 1/det(A)."},
        )

        mock_store = MagicMock()
        mock_store.search_hybrid.side_effect = lambda q, emb, top_k=3, candidate_pool=20: pool_20[:top_k]

        reranker = Reranker(model=_FakeCrossEncoder("determinan matriks"))
        mini_testset = [
            {
                "question": "Bagaimana menentukan determinan dan invers matriks 2x2?",
                "must_contain": ["determinan", "invers", "matriks"],
            }
        ]

        embed_mock = MagicMock(return_value=[0.1] * 768)
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = run_before_after_evaluation(
                store=mock_store,
                reranker=reranker,
                embed_fn=embed_mock,
                testset=mini_testset,
                k=3,
                candidate_pool=20,
            )

        # Pastikan embedding di-cache (1x per pertanyaan, tidak dihitung ulang di before & after)
        self.assertEqual(embed_mock.call_count, len(mini_testset))

        # Verifikasi kedua pemanggilan search_hybrid memakai candidate_pool=20 identik
        self.assertEqual(mock_store.search_hybrid.call_count, 2)
        before_call, after_call = mock_store.search_hybrid.call_args_list
        self.assertEqual(before_call.kwargs["top_k"], 3)
        self.assertEqual(before_call.kwargs["candidate_pool"], 20)
        self.assertEqual(after_call.kwargs["top_k"], 20)
        self.assertEqual(after_call.kwargs["candidate_pool"], 20)

        # Sebelum reranking: chunk relevan di posisi #5 -> tidak masuk top-3 (0.0 semua)
        self.assertEqual(result["before"], {"precision@3": 0.0, "hit_rate@3": 0.0, "mrr": 0.0})
        # Sesudah reranking: chunk relevan naik ke posisi #1 -> P@3=1/3, Hit@3=1.0, MRR=1.0
        self.assertAlmostEqual(result["after"]["precision@3"], 1 / 3)
        self.assertEqual(result["after"]["hit_rate@3"], 1.0)
        self.assertEqual(result["after"]["mrr"], 1.0)
        self.assertGreater(result["delta"]["precision@3"], 0.0)
        self.assertGreater(result["delta"]["hit_rate@3"], 0.0)
        self.assertGreater(result["delta"]["mrr"], 0.0)

        # Invariansi Hit Rate@20: reranking hanya menyortir ulang pool 20 yang sama
        reranked_full = reranker.rerank(mini_testset[0]["question"], pool_20, top_k=20)
        self.assertEqual(
            hit_rate_at_k(pool_20, mini_testset[0]["must_contain"], k=20),
            hit_rate_at_k(reranked_full, mini_testset[0]["must_contain"], k=20),
        )

        output_text = buf.getvalue()
        self.assertIn("SEBELUM Reranking", output_text)
        self.assertIn("SESUDAH Reranking", output_text)
        self.assertIn("--- Perbandingan ---", output_text)

    def test_evaluate_empty_testset_returns_zeros(self):
        self.assertEqual(evaluate(lambda _q: [], "Kosong", testset=[]), {"precision@3": 0.0, "hit_rate@3": 0.0, "mrr": 0.0})


class TestModule22LLMJudge(unittest.TestCase):
    def test_judge_answer_valid_output_and_prompt_format(self):
        fake_client = MagicMock()
        fake_client.generate.return_value = "FAITHFULNESS: 5\nRELEVANCE: 4"

        res = judge_answer(
            judge_client=fake_client,
            context="Determinan matriks 2x2 adalah ad - bc.",
            question="Apa rumus determinan matriks 2x2?",
            answer="Rumus determinan matriks 2x2 adalah ad - bc.",
        )

        self.assertEqual(res["faithfulness"], 5)
        self.assertEqual(res["relevance"], 4)
        self.assertEqual(res["raw"], "FAITHFULNESS: 5\nRELEVANCE: 4")
        kwargs = fake_client.generate.call_args.kwargs
        self.assertEqual(kwargs["system_prompt"], JUDGE_SYSTEM_PROMPT)
        self.assertIn("KONTEKS:", kwargs["user_message"])
        self.assertIn("PERTANYAAN:", kwargs["user_message"])
        self.assertIn("JAWABAN:", kwargs["user_message"])

    def test_judge_answer_malformed_and_out_of_range_returns_none(self):
        fake_client = MagicMock()
        fake_client.generate.return_value = "Jawabannya cukup bagus menurut saya."
        malformed = judge_answer(fake_client, "ctx", "q", "a")
        self.assertIsNone(malformed["faithfulness"])
        self.assertIsNone(malformed["relevance"])
        self.assertEqual(malformed["raw"], "Jawabannya cukup bagus menurut saya.")

        fake_client.generate.return_value = "FAITHFULNESS: 10\nRELEVANCE: 0"
        out_of_range = judge_answer(fake_client, "ctx", "q", "a")
        self.assertIsNone(out_of_range["faithfulness"])
        self.assertIsNone(out_of_range["relevance"])

        fallback_msg = "Maaf, layanan AI Ollama sedang tidak dapat dijangkau."
        fake_client.generate.return_value = fallback_msg
        offline = judge_answer(fake_client, "ctx", "q", "a")
        self.assertIsNone(offline["faithfulness"])
        self.assertIsNone(offline["relevance"])
        self.assertEqual(offline["raw"], fallback_msg)

    def test_ollama_client_generate_delegates_to_chat_stream(self):
        client = OllamaClient(base_url="http://localhost:11434", model="llama3.2:3b")
        with patch.object(client, "chat_stream", return_value=iter(["FAITHFULNESS: 5\n", "RELEVANCE: 5"])) as m_stream:
            out = client.generate(system_prompt="SYS", user_message="USR")
        self.assertEqual(out, "FAITHFULNESS: 5\nRELEVANCE: 5")
        m_stream.assert_called_once_with([
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "USR"},
        ])


if __name__ == "__main__":
    unittest.main(verbosity=2)
