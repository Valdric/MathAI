"""
Unit test untuk Module 26: Routing — Menggabungkan RAG + SQL Tool dalam Satu Agent.
Memverifikasi:
1. Langkah 3: SQL_TOOL_SCHEMA["function"]["description"] memuat sinyal eksplisit WAJIB/JANGAN tanpa mengubah parameter/enum.
2. Langkah 4: MAX_TOOL_ROUNDS dibaca dari environment variable (default 3, dapat di-override via MAX_TOOL_ROUNDS=1).
3. Langkah 4 & Bagian 6.b: _count_tool_rounds() menghitung pesan role="tool", dan saat batas tercapai
   sementara model masih meminta tool_calls, graph mengarah ke node force_answer yang memanggil
   ollama_client.chat() TANPA parameter tools lalu berakhir di END.
4. Tidak ada regresi pada skenario 1 putaran tool (< MAX_TOOL_ROUNDS).
"""

import importlib
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import app.agent as agent_mod  # noqa: E402
from app.tools.rag_tool import RAG_TOOL_NAME  # noqa: E402
from app.tools.sql_tool import SQL_TOOL_NAME, SQL_TOOL_SCHEMA  # noqa: E402


class TestModule26RoutingAndForceAnswer(unittest.TestCase):
    def test_sql_tool_description_has_explicit_routing_signals(self):
        desc = SQL_TOOL_SCHEMA["function"]["description"]
        self.assertIn("WAJIB", desc)
        self.assertIn("JANGAN", desc)
        self.assertIn(RAG_TOOL_NAME, desc)
        self.assertEqual(SQL_TOOL_SCHEMA["function"]["name"], SQL_TOOL_NAME)
        self.assertEqual(
            SQL_TOOL_SCHEMA["function"]["parameters"]["required"],
            ["tabel", "mode"],
        )

    def test_max_tool_rounds_is_env_aware(self):
        try:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MAX_TOOL_ROUNDS", None)
                reloaded = importlib.reload(agent_mod)
                self.assertEqual(reloaded.MAX_TOOL_ROUNDS, 3)

            with patch.dict(os.environ, {"MAX_TOOL_ROUNDS": "1"}, clear=False):
                reloaded = importlib.reload(agent_mod)
                self.assertEqual(reloaded.MAX_TOOL_ROUNDS, 1)
        finally:
            # Kembalikan ke default agar tidak memengaruhi test lain meski assertion di atas gagal
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MAX_TOOL_ROUNDS", None)
                importlib.reload(agent_mod)

    def test_count_tool_rounds_counts_tool_role_messages(self):
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "tanya"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": SQL_TOOL_NAME, "arguments": {}}}],
            },
            {"role": "tool", "content": "Kelas 10: 1 data"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": RAG_TOOL_NAME, "arguments": {}}}],
            },
        ]
        self.assertEqual(agent_mod._count_tool_rounds(messages[:2]), 0)
        self.assertEqual(agent_mod._count_tool_rounds(messages), 1)

    @patch("app.agent.query_data_operasional", return_value="Kelas 10: 1 data")
    def test_force_answer_triggers_when_tool_rounds_reach_limit_and_omits_tools(self, mock_sql):
        mock_ollama = MagicMock()
        # Putaran 1: minta tool SQL -> dieksekusi (tool_rounds menjadi 1)
        # Putaran 2: masih minta tool lagi -> mencapai MAX_TOOL_ROUNDS=1 -> masuk force_answer
        # force_answer: dipanggil TANPA tools -> jawaban final lalu END
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": SQL_TOOL_NAME,
                            "arguments": {"tabel": "akun_siswa", "mode": "hitung_per_kelas", "kelas": "Kelas 10"},
                        }
                    }
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": RAG_TOOL_NAME,
                            "arguments": {"query": "barisan aritmetika"},
                        }
                    }
                ],
            },
            {
                "role": "assistant",
                "content": "Jumlah akun siswa di Kelas 10 adalah 1 data.",
            },
        ]

        observations = []
        mock_trace = MagicMock()
        mock_trace.generation.side_effect = lambda **kw: (observations.append(("generation", kw["name"])), MagicMock())[1]
        mock_trace.span.side_effect = lambda **kw: (observations.append(("span", kw["name"])), MagicMock())[1]

        with patch.object(agent_mod, "MAX_TOOL_ROUNDS", 1):
            agent = agent_mod.build_agent(
                ollama_client=mock_ollama,
                vector_store=MagicMock(),
                ollama_base_url="http://ollama:11434",
                trace=mock_trace,
                model_name="llama3.2:3b",
            )
            final_state = agent.invoke(
                {
                    "messages": [
                        {"role": "system", "content": "sys"},
                        {"role": "user", "content": "Berapa akun siswa Kelas 10 dan apa rumusnya?"},
                    ],
                    "role": "admin",
                    "called_tools": [],
                }
            )

        self.assertEqual(
            final_state["messages"][-1]["content"],
            "Jumlah akun siswa di Kelas 10 adalah 1 data.",
        )
        mock_sql.assert_called_once()
        self.assertEqual(mock_ollama.chat.call_count, 3)

        # Panggilan ke-1 & ke-2 (call_model) mengirim tools; panggilan ke-3 (force_answer) TIDAK mengirim tools
        self.assertIn("tools", mock_ollama.chat.call_args_list[0].kwargs)
        self.assertIn("tools", mock_ollama.chat.call_args_list[1].kwargs)
        self.assertNotIn("tools", mock_ollama.chat.call_args_list[2].kwargs)

        self.assertEqual(
            observations,
            [
                ("generation", "agent_call_model"),
                ("span", f"agent_tool:{SQL_TOOL_NAME}"),
                ("generation", "agent_call_model"),
                ("generation", "agent_force_answer"),
            ],
        )

    @patch("app.agent.query_data_operasional", return_value="Kelas 10: 1 data")
    def test_normal_single_tool_does_not_trigger_force_answer(self, mock_sql):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": SQL_TOOL_NAME,
                            "arguments": {"tabel": "akun_siswa", "mode": "hitung_per_kelas", "kelas": "Kelas 10"},
                        }
                    }
                ],
            },
            {"role": "assistant", "content": "Ada 1 akun siswa di Kelas 10."},
        ]

        observations = []
        mock_trace = MagicMock()
        mock_trace.generation.side_effect = lambda **kw: (observations.append(kw["name"]), MagicMock())[1]
        mock_trace.span.return_value = MagicMock()

        agent = agent_mod.build_agent(
            ollama_client=mock_ollama,
            vector_store=MagicMock(),
            ollama_base_url="http://ollama:11434",
            trace=mock_trace,
        )
        final_state = agent.invoke(
            {
                "messages": [{"role": "user", "content": "Berapa jumlah akun siswa di Kelas 10?"}],
                "role": "admin",
                "called_tools": [],
            }
        )

        self.assertEqual(final_state["messages"][-1]["content"], "Ada 1 akun siswa di Kelas 10.")
        mock_sql.assert_called_once()
        self.assertNotIn("agent_force_answer", observations)


if __name__ == "__main__":
    unittest.main(verbosity=2)
