"""
Unit test untuk Module 21: Observability & Tracing dengan Langfuse (app/main.py).
Memverifikasi:
1. _build_langfuse_client() fallback ke _NoOpLangfuse saat API key kosong atau masih placeholder,
   serta menginisialisasi Langfuse SDK ketika key valid diberikan.
2. /chat/stream membuat 1 trace 'chat_stream' dengan span bersarang 'retrieval' -> 'rerank' ->
   generation 'llm_generate_stream', lalu menutup trace + flush() SETELAH token terakhir di-yield.
3. Pemutusan stream di tengah jalan (GeneratorExit via close()) tetap mengeksekusi finally
   (generation.end, trace.update, dan flush).
4. Error retrieval (httpx.ConnectError) tetap membalas 200 dengan fallback NO_CONTEXT sambil
   mencatat level='ERROR' pada span retrieval dan trace.update().
5. Error LLM streaming mencatat level='ERROR', dan kegagalan Langfuse (flush error) tidak pernah
   mengganggu respons /chat/stream.
6. Mode use_rag=False tetap mencatat trace & generation tanpa membuat span retrieval/rerank.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import httpx

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402
import app.main as main_mod  # noqa: E402


class _SpyObservation:
    def __init__(self, events, kind, name, **kwargs):
        self.events = events
        self.kind = kind
        self.name = name
        self.events.append(("start", kind, name, kwargs))

    def end(self, **kwargs):
        self.events.append(("end", self.kind, self.name, kwargs))


class _SpyTrace:
    def __init__(self, events, name, **kwargs):
        self.events = events
        self.events.append(("trace", name, kwargs))

    def span(self, name, **kwargs):
        return _SpyObservation(self.events, "span", name, **kwargs)

    def generation(self, name, **kwargs):
        return _SpyObservation(self.events, "generation", name, **kwargs)

    def update(self, **kwargs):
        self.events.append(("trace_update", kwargs))


class _SpyLangfuse:
    def __init__(self, events, fail_flush=False):
        self.events = events
        self.fail_flush = fail_flush

    def trace(self, name, **kwargs):
        return _SpyTrace(self.events, name, **kwargs)

    def flush(self):
        self.events.append(("flush",))
        if self.fail_flush:
            raise RuntimeError("Langfuse unreachable")


class TestModule21LangfuseObservability(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main_mod.app)
        self.sample_hits = [
            {
                "_id": "turunan-0",
                "text": "Aturan rantai turunan fungsi komposisi dy/dx = dy/du * du/dx.",
                "metadata": {"source": "turunan.md"},
            },
            {
                "_id": "turunan-1",
                "text": "Turunan fungsi pangkat f(x) = x^n adalah n x^(n-1).",
                "metadata": {"source": "turunan.md"},
            },
        ]

    def test_build_langfuse_client_fallback_and_configured_keys(self):
        with patch.dict(
            os.environ,
            {
                "LANGFUSE_PUBLIC_KEY": "pk-lf-xxxxxxxx",
                "LANGFUSE_SECRET_KEY": "sk-lf-xxxxxxxx",
                "LANGFUSE_HOST": "http://langfuse:3000",
            },
            clear=False,
        ):
            cli = main_mod._build_langfuse_client()
            self.assertIsInstance(cli, main_mod._NoOpLangfuse)

        fake_ctor = MagicMock(return_value="fake-langfuse-instance")
        with (
            patch.object(main_mod, "Langfuse", fake_ctor),
            patch.dict(
                os.environ,
                {
                    "LANGFUSE_PUBLIC_KEY": "pk-lf-real-key-123",
                    "LANGFUSE_SECRET_KEY": "sk-lf-real-secret-456",
                    "LANGFUSE_HOST": "http://langfuse:3000",
                },
                clear=False,
            ),
        ):
            cli = main_mod._build_langfuse_client()
            self.assertEqual(cli, "fake-langfuse-instance")
            fake_ctor.assert_called_once_with(
                public_key="pk-lf-real-key-123",
                secret_key="sk-lf-real-secret-456",
                host="http://langfuse:3000",
            )

        # Pastikan langfuse_cls=None tidak jatuh ke core.observability.Langfuse (bug sentinel)
        import core.observability as obs_mod

        with (
            patch.object(obs_mod, "Langfuse", MagicMock(return_value="should-not-be-used")),
            patch.object(main_mod, "Langfuse", None),
            patch.dict(
                os.environ,
                {
                    "LANGFUSE_PUBLIC_KEY": "pk-lf-real-key-123",
                    "LANGFUSE_SECRET_KEY": "sk-lf-real-secret-456",
                    "LANGFUSE_HOST": "http://langfuse:3000",
                },
                clear=False,
            ),
        ):
            cli = main_mod._build_langfuse_client()
            self.assertIsInstance(cli, main_mod._NoOpLangfuse)

    def test_chat_stream_records_nested_retrieval_rerank_generation_and_flushes_after_last_token(self):
        events = []
        spy_lf = _SpyLangfuse(events)
        fake_reranker = MagicMock()
        fake_reranker.rerank.side_effect = lambda q, cands, top_k=3: cands[:top_k]

        def _stream_tokens(_msgs):
            events.append(("yield", "Rumus "))
            yield "Rumus "
            events.append(("yield", "aturan rantai."))
            yield "aturan rantai."

        with (
            patch.object(main_mod, "langfuse_client", spy_lf),
            patch.object(main_mod, "reranker", fake_reranker),
            patch.object(main_mod, "embed_text", return_value=[0.1] * 768),
            patch.object(main_mod.vector_store, "search_hybrid", return_value=self.sample_hits),
            patch.object(main_mod.ollama_client, "chat_stream", side_effect=_stream_tokens),
        ):
            resp = self.client.post(
                "/chat/stream",
                json={
                    "messages": [{"role": "user", "content": "Jelaskan aturan rantai turunan"}],
                    "use_rag": True,
                    "search_method": "hybrid",
                    "use_reranking": True,
                },
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.text, "Rumus aturan rantai.")

        started = [(e[1], e[2]) for e in events if e[0] == "start"]
        ended = [(e[1], e[2]) for e in events if e[0] == "end"]
        self.assertEqual(
            started,
            [("span", "retrieval"), ("span", "rerank"), ("generation", "llm_generate_stream")],
        )
        self.assertEqual(
            ended,
            [("span", "retrieval"), ("span", "rerank"), ("generation", "llm_generate_stream")],
        )

        # Pastikan flush() dipanggil SETELAH token terakhir di-yield
        last_yield_idx = max(i for i, e in enumerate(events) if e[0] == "yield")
        flush_idx = next(i for i, e in enumerate(events) if e[0] == "flush")
        self.assertGreater(flush_idx, last_yield_idx)

        gen_end_kwargs = next(e[3] for e in events if e[0] == "end" and e[2] == "llm_generate_stream")
        self.assertEqual(gen_end_kwargs["output"], "Rumus aturan rantai.")
        self.assertIn("latency_ms", gen_end_kwargs["metadata"])
        self.assertEqual(gen_end_kwargs["metadata"]["approx_output_tokens"], 3)

        # Pastikan detail chunk (source & preview) tercatat pada span retrieval dan rerank
        retrieval_end = next(e[3] for e in events if e[0] == "end" and e[2] == "retrieval")
        self.assertEqual(retrieval_end["output"]["candidate_count"], 2)
        self.assertEqual(len(retrieval_end["output"]["chunks"]), 2)
        self.assertEqual(retrieval_end["output"]["chunks"][0]["source"], "turunan.md")
        self.assertIn("Aturan rantai", retrieval_end["output"]["chunks"][0]["preview"])

        rerank_end = next(e[3] for e in events if e[0] == "end" and e[2] == "rerank")
        self.assertEqual(len(rerank_end["output"]["chunks"]), 2)
        self.assertEqual(rerank_end["output"]["chunks"][0]["source"], "turunan.md")
        self.assertIn("Aturan rantai", rerank_end["output"]["chunks"][0]["preview"])

    def test_traced_chat_stream_closes_trace_even_when_client_disconnects_early(self):
        events = []
        spy_lf = _SpyLangfuse(events)
        trace = spy_lf.trace("chat_stream", input={"message": "tes putus"})

        def _infinite_tokens(_msgs):
            yield "token-1 "
            yield "token-2 "
            yield "token-3"

        with (
            patch.object(main_mod, "langfuse_client", spy_lf),
            patch.object(main_mod.ollama_client, "chat_stream", side_effect=_infinite_tokens),
        ):
            gen = main_mod.traced_chat_stream(trace, [{"role": "user", "content": "tes"}])
            self.assertEqual(next(gen), "token-1 ")
            gen.close()

        self.assertTrue(any(e[0] == "end" and e[2] == "llm_generate_stream" for e in events))
        self.assertTrue(any(e[0] == "trace_update" for e in events))
        self.assertTrue(any(e[0] == "flush" for e in events))

    def test_retrieval_error_logs_error_level_and_falls_back_gracefully(self):
        events = []
        spy_lf = _SpyLangfuse(events)
        captured = []

        def _fake_stream(msgs):
            captured.append(msgs)
            yield "Jawaban generik tanpa konteks."

        with (
            patch.object(main_mod, "langfuse_client", spy_lf),
            patch.object(main_mod, "embed_text", return_value=[0.1] * 768),
            patch.object(main_mod.vector_store, "search_hybrid", side_effect=httpx.ConnectError("opensearch down")),
            patch.object(main_mod.ollama_client, "chat_stream", side_effect=_fake_stream),
        ):
            resp = self.client.post(
                "/chat/stream",
                json={"messages": [{"role": "user", "content": "Apa rumus determinan matriks?"}]},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertIn("Jawaban generik", resp.text)
        self.assertTrue(captured[0][0]["content"].startswith(main_mod.MATHAI_SYSTEM_PROMPT_NO_CONTEXT))

        retrieval_end = next(e[3] for e in events if e[0] == "end" and e[2] == "retrieval")
        self.assertEqual(retrieval_end.get("level"), "ERROR")
        err_updates = [e[1] for e in events if e[0] == "trace_update" and e[1].get("level") == "ERROR"]
        self.assertTrue(err_updates)
        self.assertIn("retrieval_failed", err_updates[0]["output"]["error"])

    def test_llm_stream_error_and_langfuse_flush_error_never_crash_endpoint(self):
        events = []
        spy_lf = _SpyLangfuse(events, fail_flush=True)

        with (
            patch.object(main_mod, "langfuse_client", spy_lf),
            patch.object(main_mod, "reranker", None),
            patch.object(main_mod, "embed_text", return_value=[0.1] * 768),
            patch.object(main_mod.vector_store, "search_hybrid", return_value=self.sample_hits),
            patch.object(main_mod.ollama_client, "chat_stream", side_effect=httpx.ConnectError("ollama down")),
        ):
            resp = self.client.post(
                "/chat/stream",
                json={"messages": [{"role": "user", "content": "Rumus turunan x^2?"}]},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertIn("[Error LLM]", resp.text)
        gen_end = next(e[3] for e in events if e[0] == "end" and e[2] == "llm_generate_stream")
        self.assertEqual(gen_end.get("level"), "ERROR")
        self.assertTrue(any(e[0] == "flush" for e in events))

    def test_use_rag_false_skips_retrieval_and_rerank_spans(self):
        events = []
        spy_lf = _SpyLangfuse(events)

        with (
            patch.object(main_mod, "langfuse_client", spy_lf),
            patch.object(main_mod.ollama_client, "chat_stream", return_value=iter(["Tanpa RAG."])),
        ):
            resp = self.client.post(
                "/chat/stream",
                json={
                    "messages": [{"role": "user", "content": "Berapa 2 + 2?"}],
                    "use_rag": False,
                },
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.text, "Tanpa RAG.")
        started = [(e[1], e[2]) for e in events if e[0] == "start"]
        self.assertEqual(started, [("generation", "llm_generate_stream")])
        self.assertTrue(any(e[0] == "flush" for e in events))


class TestModule21WebChatTracing(unittest.TestCase):
    def test_web_chat_stream_traces_retrieval_chunks_rerank_and_flushes_after_last_token(self):
        import rag

        events = []
        spy_lf = _SpyLangfuse(events)
        sample_rag_hits = [
            {
                "id": "matriks-1",
                "text": "Determinan matriks 2x2 adalah ad - bc.",
                "metadata": {"source_file": "kelas_11/bab_06_matriks.md", "bab": "Matriks", "kelas": "11"},
                "distance": 0.12,
                "rerank_score": 8.4,
            }
        ]

        def _fake_stream(_msgs):
            events.append(("yield", "Det = "))
            yield "Det = "
            events.append(("yield", "ad - bc."))
            yield "ad - bc."

        with (
            patch.object(rag, "langfuse_client", spy_lf),
            patch.object(rag, "query_knowledge_chromadb", return_value=sample_rag_hits),
            patch.object(rag, "list_user_documents", return_value=[]),
            patch.object(rag, "_stream_ollama_chat", side_effect=_fake_stream),
        ):
            output = "".join(
                rag.generate_answer_stream(
                    query="Apa rumus determinan matriks 2x2?",
                    user_id=7,
                    chat_id="chat-abc",
                    use_rag=True,
                    search_method="hybrid",
                    use_reranking=True,
                )
            )

        self.assertEqual(output, "Det = ad - bc.")
        trace_evt = next(e for e in events if e[0] == "trace")
        self.assertEqual(trace_evt[1], "web_chat_stream")
        self.assertEqual(trace_evt[2]["session_id"], "chat-abc")
        self.assertEqual(trace_evt[2]["user_id"], "7")

        started = [(e[1], e[2]) for e in events if e[0] == "start"]
        self.assertEqual(
            started,
            [("span", "retrieval"), ("generation", "llm_generate_stream")],
        )

        retrieval_end = next(e[3] for e in events if e[0] == "end" and e[2] == "retrieval")
        self.assertEqual(retrieval_end["output"]["candidate_count"], 1)
        self.assertTrue(retrieval_end["output"]["reranked"])
        self.assertEqual(retrieval_end["output"]["chunks"][0]["source"], "kelas_11/bab_06_matriks.md")
        self.assertIn("Determinan matriks", retrieval_end["output"]["chunks"][0]["preview"])
        self.assertAlmostEqual(retrieval_end["output"]["chunks"][0]["rerank_score"], 8.4)

        last_yield_idx = max(i for i, e in enumerate(events) if e[0] == "yield")
        flush_idx = next(i for i, e in enumerate(events) if e[0] == "flush")
        self.assertGreater(flush_idx, last_yield_idx)

    def test_web_chat_stream_use_rag_false_and_error_handling(self):
        import rag

        events = []
        spy_lf = _SpyLangfuse(events)
        with (
            patch.object(rag, "langfuse_client", spy_lf),
            patch.object(rag, "_stream_ollama_chat", return_value=iter(["OK"])),
        ):
            out = "".join(rag.generate_answer_stream(query="2 + 2?", use_rag=False))
        self.assertEqual(out, "OK")
        self.assertEqual(
            [(e[1], e[2]) for e in events if e[0] == "start"],
            [("generation", "llm_generate_stream")],
        )

        err_events = []
        err_spy = _SpyLangfuse(err_events)
        with (
            patch.object(rag, "langfuse_client", err_spy),
            patch.object(rag, "_stream_ollama_chat", side_effect=RuntimeError("ollama down")),
        ):
            with self.assertRaises(RuntimeError):
                list(rag.generate_answer_stream(query="2 + 2?", use_rag=False))
        gen_end = next(e[3] for e in err_events if e[0] == "end" and e[2] == "llm_generate_stream")
        self.assertEqual(gen_end.get("level"), "ERROR")
        self.assertTrue(any(e[0] == "flush" for e in err_events))

        # Error sebelum LLM dipanggil (di _build_rag_messages) tetap menutup trace dengan ERROR & flush()
        pre_events = []
        pre_spy = _SpyLangfuse(pre_events)
        with (
            patch.object(rag, "langfuse_client", pre_spy),
            patch.object(rag, "_build_rag_messages", side_effect=RuntimeError("rag prep failed")),
        ):
            with self.assertRaises(RuntimeError):
                list(rag.generate_answer_stream(query="turunan x^2?", use_rag=True))
        err_updates = [e[1] for e in pre_events if e[0] == "trace_update" and e[1].get("level") == "ERROR"]
        self.assertTrue(err_updates)
        self.assertIn("rag prep failed", err_updates[0]["output"]["error"])
        self.assertTrue(any(e[0] == "flush" for e in pre_events))

    def test_web_chat_non_stream_and_chat_service_forwards_chat_id(self):
        from types import SimpleNamespace
        import rag
        from services.chat_service import ChatService

        events = []
        spy_lf = _SpyLangfuse(events)
        sample_rag_hits = [
            {
                "id": "limit-1",
                "text": "Limit sin(x)/x saat x mendekati 0 adalah 1.",
                "metadata": {"source_file": "kelas_12/tl_bab_02_limit.md", "bab": "Limit", "kelas": "12"},
                "distance": 0.15,
            }
        ]
        with (
            patch.object(rag, "langfuse_client", spy_lf),
            patch.object(rag, "query_knowledge_chromadb", return_value=sample_rag_hits),
            patch.object(rag, "list_user_documents", return_value=[]),
            patch.object(rag, "_call_ollama_chat", return_value="Nilainya 1."),
        ):
            ans = rag.generate_answer(
                query="Berapa limit sin(x)/x?",
                user_id=9,
                chat_id="chat-sync-1",
                use_rag=True,
            )
        self.assertEqual(ans, "Nilainya 1.")
        trace_evt = next(e for e in events if e[0] == "trace")
        self.assertEqual(trace_evt[1], "web_chat")
        self.assertEqual(trace_evt[2]["session_id"], "chat-sync-1")
        retrieval_end = next(e[3] for e in events if e[0] == "end" and e[2] == "retrieval")
        self.assertEqual(retrieval_end["output"]["chunks"][0]["source"], "kelas_12/tl_bab_02_limit.md")
        gen_end = next(e[3] for e in events if e[0] == "end" and e[2] == "llm_generate")
        self.assertEqual(gen_end["output"], "Nilainya 1.")
        self.assertTrue(any(e[0] == "flush" for e in events))

        # Verifikasi ChatService.stream_message meneruskan chat_id ke rag.generate_answer_stream
        svc = ChatService(db=MagicMock())
        fake_chat = SimpleNamespace(id="chat-fwd-42", user_id=5)
        fake_msg_in = SimpleNamespace(
            use_rag=True,
            search_method="hybrid",
            use_reranking=True,
        )
        with (
            patch.object(
                svc,
                "_save_user_and_load_history",
                return_value=(fake_chat, SimpleNamespace(id=1), "11", "Matriks", None, "determinan?", []),
            ),
            patch.object(rag, "generate_answer_stream", return_value=iter(["hasil"])) as mock_stream,
        ):
            streamed = "".join(svc.stream_message("chat-fwd-42", 5, fake_msg_in))
        self.assertEqual(streamed, "hasil")
        self.assertEqual(mock_stream.call_args.kwargs["chat_id"], "chat-fwd-42")


if __name__ == "__main__":
    unittest.main(verbosity=2)
