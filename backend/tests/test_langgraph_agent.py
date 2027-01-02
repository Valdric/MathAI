"""
Unit test untuk Module 24: Desain Agent dengan LangGraph — Tool-Calling.
Memverifikasi:
1. OllamaClient.chat() mengirim stream=False ke /api/chat, menyertakan tools hanya jika diberikan, dan mengembalikan dict message utuh.
2. rag_search() memakai embed_text -> search_hybrid(top_k=20) -> reranker.rerank(top_k=3), fallback candidates[:3] bila reranker=None, serta menangani httpx.HTTPError & hasil kosong.
3. build_agent() menyusun StateGraph (call_model <-> call_tool), menjalankan loop tool-calling (3 observations Langfuse), jalur langsung tanpa tool (sapaan, 1 observation), serta tool tak dikenal tanpa crash.
4. Endpoint POST /chat mengembalikan ChatResponse(reply=...), mencatat trace chat_agent + flush(), menolak input kosong (400), sementara /chat/stream tetap utuh.
"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import httpx

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402
from app.agent import build_agent  # noqa: E402
from app.ollama_client import OllamaClient  # noqa: E402
from app.tools.rag_tool import RAG_TOOL_NAME, RAG_TOOL_SCHEMA, rag_search  # noqa: E402
from services.user_service import get_current_user  # noqa: E402


class TestModule24OllamaClientChat(unittest.TestCase):
    @patch("app.ollama_client.httpx.Client")
    def test_chat_without_tools_omits_tools_key_and_returns_message_dict(self, mock_client_cls):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "message": {"role": "assistant", "content": "Halo, saya MathAI!"}
        }
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_response

        client = OllamaClient(base_url="http://ollama:11434", model="llama3.2:3b")
        result = client.chat(messages=[{"role": "user", "content": "Halo"}])

        self.assertEqual(result, {"role": "assistant", "content": "Halo, saya MathAI!"})
        called_payload = mock_client.post.call_args.kwargs["json"]
        self.assertEqual(called_payload["stream"], False)
        self.assertEqual(called_payload["options"]["temperature"], 0.2)
        self.assertIn("num_ctx", called_payload["options"])
        self.assertNotIn("tools", called_payload)

    @patch("app.ollama_client.httpx.Client")
    def test_chat_with_tools_includes_tools_schema(self, mock_client_cls):
        tool_msg = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": RAG_TOOL_NAME, "arguments": {"query": "turunan sin x"}}}
            ],
        }
        mock_response = MagicMock()
        mock_response.json.return_value = {"message": tool_msg}
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_response

        client = OllamaClient(base_url="http://ollama:11434", model="llama3.2:3b")
        result = client.chat(
            messages=[{"role": "user", "content": "Apa rumus turunan sin x?"}],
            tools=[RAG_TOOL_SCHEMA],
        )

        self.assertEqual(result, tool_msg)
        called_payload = mock_client.post.call_args.kwargs["json"]
        self.assertEqual(called_payload["tools"], [RAG_TOOL_SCHEMA])


class TestModule24RagTool(unittest.TestCase):
    @patch("app.tools.rag_tool.embed_text", return_value=[0.1] * 768)
    def test_rag_search_uses_hybrid_top20_and_reranker_top3(self, mock_embed):
        mock_store = MagicMock()
        candidates = [{"_id": f"c{i}", "text": f"Materi ke-{i}"} for i in range(5)]
        mock_store.search_hybrid.return_value = candidates

        mock_reranker = MagicMock()
        mock_reranker.rerank.return_value = [
            {"_id": "c4", "text": "Rumus turunan sin x = cos x", "rerank_score": 9.8},
            {"_id": "c1", "text": "Contoh turunan trigonometri", "rerank_score": 7.1},
        ]

        out = rag_search("turunan sin x", mock_store, "http://ollama:11434", reranker=mock_reranker)

        mock_embed.assert_called_once_with("turunan sin x", base_url="http://ollama:11434")
        mock_store.search_hybrid.assert_called_once_with(
            query_text="turunan sin x",
            query_embedding=[0.1] * 768,
            top_k=20,
        )
        mock_reranker.rerank.assert_called_once_with("turunan sin x", candidates, top_k=3)
        self.assertIn("Rumus turunan sin x = cos x", out)
        self.assertIn("Contoh turunan trigonometri", out)

    @patch("app.tools.rag_tool.embed_text", return_value=[0.1] * 768)
    def test_rag_search_without_reranker_slices_top3(self, _mock_embed):
        mock_store = MagicMock()
        mock_store.search_hybrid.return_value = [
            {"text": "Chunk 1"},
            {"text": "Chunk 2"},
            {"text": "Chunk 3"},
            {"text": "Chunk 4"},
        ]
        out = rag_search("limit", mock_store, "http://ollama:11434", reranker=None)
        self.assertEqual(out, "Chunk 1\n\nChunk 2\n\nChunk 3")

    @patch("app.tools.rag_tool.embed_text", side_effect=httpx.ConnectError("down"))
    def test_rag_search_handles_http_error(self, _mock_embed):
        out = rag_search("matriks", MagicMock(), "http://ollama:11434")
        self.assertIn("Tidak dapat mengakses knowledge base", out)

    @patch("app.tools.rag_tool.embed_text", return_value=[0.1] * 768)
    def test_rag_search_handles_empty_results(self, _mock_embed):
        mock_store = MagicMock()
        mock_store.search_hybrid.return_value = []
        out = rag_search("tidak ada", mock_store, "http://ollama:11434")
        self.assertIn("Tidak ditemukan dokumen relevan", out)

    def test_rag_search_guards_empty_query(self):
        out = rag_search("   ", MagicMock(), "http://ollama:11434")
        self.assertIn("tidak boleh kosong", out)

    @patch("app.tools.rag_tool.embed_text", return_value=[0.1] * 768)
    def test_rag_search_falls_back_when_reranker_raises(self, _mock_embed):
        mock_store = MagicMock()
        mock_store.search_hybrid.return_value = [
            {"text": "Chunk 1"},
            {"text": "Chunk 2"},
            {"text": "Chunk 3"},
            {"text": "Chunk 4"},
        ]
        bad_reranker = MagicMock()
        bad_reranker.rerank.side_effect = RuntimeError("reranker crash")
        out = rag_search("turunan", mock_store, "http://ollama:11434", reranker=bad_reranker)
        self.assertEqual(out, "Chunk 1\n\nChunk 2\n\nChunk 3")


class TestModule24LangGraphAgent(unittest.TestCase):
    def test_build_agent_compiles_without_trace_or_reranker(self):
        agent = build_agent(None, None, "http://ollama:11434")
        self.assertIsNotNone(agent)
        self.assertTrue(hasattr(agent, "invoke"))

    @patch("app.agent.rag_search", return_value="Rumus suku ke-n: Un = a + (n-1)b")
    def test_agent_tool_call_loop_and_langfuse_observations(self, mock_rag_search):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": RAG_TOOL_NAME,
                            "arguments": {"query": "rumus suku ke-n barisan aritmetika"},
                        }
                    }
                ],
            },
            {
                "role": "assistant",
                "content": "Rumus suku ke-n barisan aritmetika adalah Un = a + (n-1)b.",
            },
        ]

        observations = []
        mock_trace = MagicMock()

        def _make_gen(**kwargs):
            observations.append(("generation", kwargs["name"]))
            return MagicMock()

        def _make_span(**kwargs):
            observations.append(("span", kwargs["name"]))
            return MagicMock()

        mock_trace.generation.side_effect = _make_gen
        mock_trace.span.side_effect = _make_span

        agent = build_agent(
            ollama_client=mock_ollama,
            vector_store=MagicMock(),
            ollama_base_url="http://ollama:11434",
            reranker=None,
            trace=mock_trace,
            model_name="llama3.2:3b",
        )
        final_state = agent.invoke(
            {
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "Apa rumus suku ke-n barisan aritmetika?"},
                ]
            }
        )

        self.assertEqual(
            final_state["messages"][-1]["content"],
            "Rumus suku ke-n barisan aritmetika adalah Un = a + (n-1)b.",
        )
        mock_rag_search.assert_called_once()
        # 3 observations: call_model -> tool:cari_dokumen_kb -> call_model
        self.assertEqual(
            observations,
            [
                ("generation", "agent_call_model"),
                ("span", f"agent_tool:{RAG_TOOL_NAME}"),
                ("generation", "agent_call_model"),
            ],
        )

    def test_agent_greeting_skips_tool_and_ends_directly(self):
        mock_ollama = MagicMock()
        mock_ollama.chat.return_value = {
            "role": "assistant",
            "content": "Halo! Saya MathAI, siap membantu belajar Matematika SMA.",
        }
        mock_trace = MagicMock()
        mock_trace.generation.return_value = MagicMock()

        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434", trace=mock_trace)
        final_state = agent.invoke(
            {
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "Halo, kamu siapa?"},
                ]
            }
        )

        self.assertIn("MathAI", final_state["messages"][-1]["content"])
        mock_trace.generation.assert_called_once()
        mock_trace.span.assert_not_called()

    def test_agent_handles_unknown_tool_gracefully(self):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "tool_khayalan", "arguments": {}}}],
            },
            {"role": "assistant", "content": "Maaf, tool tersebut tidak tersedia."},
        ]
        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434")
        final_state = agent.invoke(
            {"messages": [{"role": "user", "content": "tes tool asing"}]}
        )
        tool_msg = final_state["messages"][2]
        self.assertEqual(tool_msg["role"], "tool")
        self.assertIn("tidak dikenal", tool_msg["content"])
        self.assertEqual(final_state["messages"][-1]["content"], "Maaf, tool tersebut tidak tersedia.")

    @patch("app.agent.rag_search", return_value="Hasil dari JSON string args")
    def test_agent_parses_json_string_tool_arguments(self, mock_rag_search):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": RAG_TOOL_NAME,
                            "arguments": '{"query": "integral tentu"}',
                        }
                    }
                ],
            },
            {"role": "assistant", "content": "Selesai."},
        ]
        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434")
        agent.invoke({"messages": [{"role": "user", "content": "integral tentu"}]})
        mock_rag_search.assert_called_once()
        self.assertEqual(mock_rag_search.call_args[0][0], "integral tentu")

    def test_call_model_exception_ends_generation_with_error_level(self):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = httpx.ReadTimeout("timeout")
        mock_gen = MagicMock()
        mock_trace = MagicMock()
        mock_trace.generation.return_value = mock_gen

        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434", trace=mock_trace)
        with self.assertRaises(httpx.ReadTimeout):
            agent.invoke({"messages": [{"role": "user", "content": "tes timeout"}]})

        mock_gen.end.assert_called_once()
        self.assertEqual(mock_gen.end.call_args.kwargs["level"], "ERROR")


class TestModule24ChatEndpoint(unittest.TestCase):
    def setUp(self):
        import app.main as main_mod

        self.main_mod = main_mod
        self.main_mod.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=1, role="admin"
        )
        self.client = TestClient(main_mod.app)

    def tearDown(self):
        self.main_mod.app.dependency_overrides.pop(get_current_user, None)

    def test_post_chat_invokes_agent_and_traces_langfuse(self):
        fake_agent = MagicMock()
        fake_agent.invoke.return_value = {
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "Halo"},
                {"role": "assistant", "content": "Halo juga, saya MathAI!"},
            ],
            "called_tools": [],
        }
        mock_trace = MagicMock()
        mock_lf = MagicMock()
        mock_lf.trace.return_value = mock_trace

        with (
            patch.object(self.main_mod, "langfuse_client", mock_lf),
            patch.object(self.main_mod, "build_agent", return_value=fake_agent) as m_build,
            patch.object(self.main_mod, "log_audit"),
            patch.object(self.main_mod, "get_cached_answer", return_value=None),
            patch.object(self.main_mod, "set_cached_answer"),
        ):
            res = self.client.post("/chat", json={"message": "Halo, kamu siapa?"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"reply": "Halo juga, saya MathAI!", "tool_used": "none"})
        m_build.assert_called_once()
        self.assertEqual(
            fake_agent.invoke.call_args.kwargs.get("config"),
            {"recursion_limit": 8},
        )
        mock_lf.trace.assert_called_once_with(
            name="chat_agent",
            input={"message": "Halo, kamu siapa?"},
        )
        mock_trace.update.assert_called_once()
        mock_lf.flush.assert_called_once()

    def test_post_chat_timeout_and_http_error_log_error_and_flush(self):
        for exc, expected_status in (
            (httpx.ReadTimeout("slow"), 504),
            (httpx.ConnectError("down"), 503),
        ):
            fake_agent = MagicMock()
            fake_agent.invoke.side_effect = exc
            mock_trace = MagicMock()
            mock_lf = MagicMock()
            mock_lf.trace.return_value = mock_trace

            with (
                patch.object(self.main_mod, "langfuse_client", mock_lf),
                patch.object(self.main_mod, "build_agent", return_value=fake_agent),
            ):
                res = self.client.post("/chat", json={"message": "Apa turunan x^2?"})

            self.assertEqual(res.status_code, expected_status)
            self.assertEqual(mock_trace.update.call_args.kwargs["level"], "ERROR")
            mock_lf.flush.assert_called_once()

    def test_post_chat_recursion_error_returns_504_and_flushes(self):
        class GraphRecursionError(Exception):
            pass

        fake_agent = MagicMock()
        fake_agent.invoke.side_effect = GraphRecursionError("limit reached")
        mock_trace = MagicMock()
        mock_lf = MagicMock()
        mock_lf.trace.return_value = mock_trace

        with (
            patch.object(self.main_mod, "langfuse_client", mock_lf),
            patch.object(self.main_mod, "build_agent", return_value=fake_agent),
        ):
            res = self.client.post("/chat", json={"message": "loop terus"})

        self.assertEqual(res.status_code, 504)
        self.assertEqual(mock_trace.update.call_args.kwargs["level"], "ERROR")
        mock_lf.flush.assert_called_once()

    def test_post_chat_rejects_empty_message(self):
        res = self.client.post("/chat", json={"message": "   "})
        self.assertEqual(res.status_code, 400)

    def test_chat_stream_remains_untouched(self):
        with (
            patch.object(self.main_mod, "embed_text", return_value=[0.1] * 768),
            patch.object(self.main_mod.vector_store, "search_hybrid", return_value=[]),
            patch.object(self.main_mod.ollama_client, "chat_stream", return_value=iter(["Halo stream!"])),
        ):
            res = self.client.post(
                "/chat/stream",
                json={"messages": [{"role": "user", "content": "Halo"}], "use_rag": False},
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.text, "Halo stream!")


if __name__ == "__main__":
    unittest.main(verbosity=2)
