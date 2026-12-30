"""
Unit test wajib untuk Module 25 (MLE): SQL Tool Data Operasional, Integrasi Agent, & Multi-Turn POST /chat.
Memverifikasi:
1. Validasi whitelist tabel, mode, dan kelas ditolak tanpa menyentuh database.
2. Query akun_siswa tidak pernah memakai SELECT * atau password_hash, selalu pakai placeholder %s & LIMIT 20.
3. mode="detail_siswa" dengan siswa_id kosong/spasi mengembalikan "siswa_id wajib diisi untuk mode detail_siswa." tanpa menyentuh DB.
4. _format_value() memformat datetime.date / datetime.datetime ke YYYY-MM-DD dan None ke "-".
5. psycopg2.OperationalError ditangkap dan mengembalikan pesan ramah.
6. Dispatch argumen tool tidak lengkap (TypeError) / argumen asing di app/agent.py mengembalikan string terstruktur (bukan HTTP 500), serta multi-hop 2 tool dalam 1 giliran bekerja.
7. POST /chat tanpa history maupun dengan history (multi-turn + windowing HISTORY_WINDOW) berjalan tanpa HTTP 500.
"""

import datetime
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import psycopg2

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402
from app.agent import _format_tool_content, build_agent  # noqa: E402
from app.tools.rag_tool import RAG_TOOL_NAME  # noqa: E402
from services.user_service import get_current_user  # noqa: E402
from app.tools.sql_tool import (  # noqa: E402
    SQL_TOOL_NAME,
    SQL_TOOL_SCHEMA,
    _ALLOWED_KELAS,
    _ALLOWED_MODES,
    _ALLOWED_TABLES,
    _MAX_ROWS,
    _SAFE_COLUMNS,
    _format_value,
    query_data_operasional,
)


def _make_mock_conn(rows):
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = rows
    mock_conn = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    return mock_conn, mock_cursor


class TestModule25SqlToolValidationAndFormatting(unittest.TestCase):
    @patch("app.tools.sql_tool.get_connection")
    def test_rejects_disallowed_table_mode_and_kelas_without_touching_db(self, mock_get_conn):
        self.assertEqual(
            query_data_operasional(tabel="users_secret", mode="hitung_per_kelas"),
            "Tabel atau mode tidak dikenal atau tidak diizinkan.",
        )
        self.assertEqual(
            query_data_operasional(tabel="akun_siswa", mode="drop_table"),
            "Tabel atau mode tidak dikenal atau tidak diizinkan.",
        )
        self.assertEqual(
            query_data_operasional(tabel="akun_siswa", mode="hitung_per_kelas", kelas="Kelas 99"),
            "Kelas tidak dikenal atau tidak diizinkan.",
        )
        mock_get_conn.assert_not_called()

    @patch("app.tools.sql_tool.get_connection")
    def test_detail_siswa_requires_non_empty_siswa_id_without_touching_db(self, mock_get_conn):
        for bad_id in (None, "", "   "):
            self.assertEqual(
                query_data_operasional(tabel="akun_siswa", mode="detail_siswa", siswa_id=bad_id),
                "siswa_id wajib diisi untuk mode detail_siswa.",
            )
        mock_get_conn.assert_not_called()

    def test_format_value_handles_date_datetime_none_and_scalar(self):
        self.assertEqual(_format_value(None), "-")
        self.assertEqual(_format_value(datetime.date(2026, 12, 27)), "2026-12-27")
        self.assertEqual(_format_value(datetime.datetime(2026, 12, 27, 14, 30, 5)), "2026-12-27")
        self.assertEqual(_format_value(42), "42")
        self.assertEqual(_format_value("Matriks"), "Matriks")

    def test_whitelist_and_schema_enums_are_synced(self):
        props = SQL_TOOL_SCHEMA["function"]["parameters"]["properties"]
        self.assertEqual(set(props["tabel"]["enum"]), _ALLOWED_TABLES)
        self.assertEqual(set(props["mode"]["enum"]), _ALLOWED_MODES)
        self.assertEqual(set(props["kelas"]["enum"]), _ALLOWED_KELAS)
        self.assertNotIn("password_hash", _SAFE_COLUMNS["akun_siswa"])

    @patch("app.tools.sql_tool.get_connection")
    def test_akun_siswa_query_never_uses_select_star_or_password_hash(self, mock_get_conn):
        mock_conn, mock_cursor = _make_mock_conn(
            [(1, "S-00101", "budi_s", "Kelas 10", "budi@mathai.local")]
        )
        mock_get_conn.return_value = mock_conn

        out = query_data_operasional(tabel="akun_siswa", mode="detail_siswa", siswa_id=" S-00101 ")

        executed_sql, executed_params = mock_cursor.execute.call_args[0]
        self.assertNotIn("SELECT *", executed_sql.upper())
        self.assertNotIn("password_hash", executed_sql.lower())
        self.assertIn("%s", executed_sql)
        self.assertEqual(executed_params, ("S-00101", _MAX_ROWS))
        self.assertIn("siswa_id=S-00101", out)
        self.assertIn("username=budi_s", out)
        self.assertNotIn("password_hash", out)
        mock_conn.close.assert_called_once()

    @patch("app.tools.sql_tool.get_connection")
    def test_riwayat_chat_detail_formats_date_and_null_and_empty_result(self, mock_get_conn):
        mock_conn, _ = _make_mock_conn(
            [
                (
                    1,
                    "S-00102",
                    "siti_r",
                    "Kelas 11",
                    "Matriks",
                    None,
                    datetime.date(2026, 12, 25),
                )
            ]
        )
        mock_get_conn.return_value = mock_conn

        out = query_data_operasional(
            tabel="riwayat_chat_siswa", mode="detail_siswa", siswa_id="S-00102"
        )
        self.assertIn("ringkasan_pertanyaan=-", out)
        self.assertIn("created_at=2026-12-25", out)

        empty_conn, _ = _make_mock_conn([])
        mock_get_conn.return_value = empty_conn
        self.assertEqual(
            query_data_operasional(
                tabel="riwayat_chat_siswa", mode="detail_siswa", siswa_id="S-99999"
            ),
            "Tidak ada data yang cocok.",
        )

    @patch("app.tools.sql_tool.get_connection")
    def test_hitung_per_kelas_with_and_without_filter(self, mock_get_conn):
        mock_conn, mock_cursor = _make_mock_conn([("Kelas 10", 3), ("Kelas 11", 2)])
        mock_get_conn.return_value = mock_conn

        out_all = query_data_operasional(tabel="akun_siswa", mode="hitung_per_kelas")
        self.assertEqual(out_all, "Kelas 10: 3 data\nKelas 11: 2 data")
        self.assertEqual(mock_cursor.execute.call_args[0][1], (_MAX_ROWS,))

        mock_conn_f, mock_cursor_f = _make_mock_conn([("Kelas 10", 3)])
        mock_get_conn.return_value = mock_conn_f

        out_filtered = query_data_operasional(
            tabel="akun_siswa", mode="hitung_per_kelas", kelas="Kelas 10"
        )
        self.assertEqual(out_filtered, "Kelas 10: 3 data")
        self.assertEqual(mock_cursor_f.execute.call_args[0][1], ("Kelas 10", _MAX_ROWS))

        empty_conn, _ = _make_mock_conn([])
        mock_get_conn.return_value = empty_conn
        self.assertEqual(
            query_data_operasional(
                tabel="akun_siswa", mode="hitung_per_kelas", kelas="Kelas 12"
            ),
            "Kelas 12: 0 data",
        )
        self.assertEqual(
            query_data_operasional(tabel="akun_siswa", mode="hitung_per_kelas"),
            "Tidak ada data yang cocok.",
        )

    def test_format_tool_content_converts_counts_to_json_and_preserves_other_results(self):
        args = {"tabel": "akun_siswa", "mode": "hitung_per_kelas", "kelas": "Kelas 10"}
        self.assertEqual(
            _format_tool_content(SQL_TOOL_NAME, args, "Kelas 10: 1 data"),
            '{"tabel": "akun_siswa", "kelas": "Kelas 10", "jumlah": 1}',
        )
        self.assertEqual(
            _format_tool_content(SQL_TOOL_NAME, {"tabel": "akun_siswa", "mode": "hitung_per_kelas"}, "Kelas 10: 1 data\nKelas 11: 2 data"),
            '{"tabel": "akun_siswa", "hasil": [{"kelas": "Kelas 10", "jumlah": 1}, {"kelas": "Kelas 11", "jumlah": 2}]}',
        )
        self.assertEqual(
            _format_tool_content(SQL_TOOL_NAME, args, "Akses ditolak: role Anda tidak berwenang."),
            "Akses ditolak: role Anda tidak berwenang.",
        )
        self.assertEqual(
            _format_tool_content(RAG_TOOL_NAME, {"query": "limit"}, "Kelas 10: 1 data"),
            "Kelas 10: 1 data",
        )

    @patch("app.tools.sql_tool.get_connection", side_effect=psycopg2.OperationalError("connection refused"))
    def test_operational_error_returns_friendly_message(self, _mock_get_conn):
        out = query_data_operasional(tabel="akun_siswa", mode="hitung_per_kelas")
        self.assertEqual(out, "Layanan database operasional sedang tidak dapat dihubungi.")


class TestModule25AgentDispatchAndMultiTurnChat(unittest.TestCase):
    def test_agent_incomplete_or_invalid_sql_args_return_string_instead_of_crashing(self):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": SQL_TOOL_NAME, "arguments": {"tabel": "akun_siswa"}}},
                    {
                        "function": {
                            "name": SQL_TOOL_NAME,
                            "arguments": {"tabel": "akun_siswa", "mode": "hitung_per_kelas", "bad_param": "x"},
                        }
                    },
                ],
            },
            {"role": "assistant", "content": "Argumen sudah diperbaiki."},
        ]

        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434")
        final_state = agent.invoke(
            {
                "messages": [{"role": "user", "content": "cek siswa"}],
                "role": "admin",
                "called_tools": [],
            }
        )

        tool_msgs = [m for m in final_state["messages"] if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs), 2)
        self.assertIn("tidak lengkap", tool_msgs[0]["content"])
        self.assertIn("Argumen tidak dikenal", tool_msgs[1]["content"])
        self.assertEqual(final_state["messages"][-1]["content"], "Argumen sudah diperbaiki.")

    @patch("app.agent.rag_search", return_value="Determinan matriks 2x2: det(A) = ad - bc.")
    @patch("app.agent.query_data_operasional", return_value="id=1, siswa_id=S-00102, bab=Matriks")
    def test_agent_multi_hop_calls_sql_then_rag_in_single_turn(self, mock_sql, mock_rag):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": SQL_TOOL_NAME,
                            "arguments": {
                                "tabel": "riwayat_chat_siswa",
                                "mode": "detail_siswa",
                                "siswa_id": "S-00102",
                            },
                        }
                    }
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": RAG_TOOL_NAME, "arguments": {"query": "rumus determinan matriks 2x2"}}}
                ],
            },
            {
                "role": "assistant",
                "content": "Siswa S-00102 menanyakan bab Matriks. Rumus determinan 2x2 adalah ad - bc.",
            },
        ]

        spans = []
        mock_trace = MagicMock()
        mock_trace.generation.return_value = MagicMock()
        mock_trace.span.side_effect = lambda **kw: (spans.append(kw["name"]), MagicMock())[1]

        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434", trace=mock_trace)
        final_state = agent.invoke(
            {
                "messages": [{"role": "user", "content": "Cek bab siswa S-00102 lalu jelaskan rumusnya!"}],
                "role": "admin",
                "called_tools": [],
            }
        )

        mock_sql.assert_called_once()
        mock_rag.assert_called_once()
        self.assertEqual(spans, [f"agent_tool:{SQL_TOOL_NAME}", f"agent_tool:{RAG_TOOL_NAME}"])
        self.assertIn("S-00102", final_state["messages"][-1]["content"])

    def test_post_chat_works_without_history_and_with_windowed_history(self):
        import app.main as main_mod

        main_mod.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=1, role="admin"
        )
        client = TestClient(main_mod.app)
        captured_states = []

        fake_agent = MagicMock()

        def _fake_invoke(state, config=None):
            captured_states.append(state)
            return {
                "messages": [*state["messages"], {"role": "assistant", "content": "OK"}],
                "called_tools": [],
            }

        fake_agent.invoke.side_effect = _fake_invoke
        mock_lf = MagicMock()
        mock_lf.trace.return_value = MagicMock()

        try:
            with (
                patch.object(main_mod, "langfuse_client", mock_lf),
                patch.object(main_mod, "build_agent", return_value=fake_agent),
                patch.object(main_mod, "log_audit"),
            ):
                # 1. Tanpa history (kompatibel dengan pemanggil Module 24)
                r1 = client.post("/chat", json={"message": "Berapa jumlah akun siswa di Kelas 10?"})
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.json(), {"reply": "OK"})
                self.assertEqual(len(captured_states[0]["messages"]), 2)  # system + user

                # 2. Dengan history panjang (melebihi HISTORY_WINDOW) -> terpotong rapi
                long_history = [
                    {"role": "user" if i % 2 == 0 else "assistant", "content": f"pesan-{i}"}
                    for i in range(12)
                ]
                r2 = client.post(
                    "/chat",
                    json={"message": "Kalau yang Kelas 11, ada berapa?", "history": long_history},
                )
                self.assertEqual(r2.status_code, 200)
                sent_msgs = captured_states[1]["messages"]
                self.assertEqual(sent_msgs[0]["role"], "system")
                self.assertEqual(len(sent_msgs) - 1, main_mod.HISTORY_WINDOW)
                self.assertEqual(sent_msgs[-1]["content"], "Kalau yang Kelas 11, ada berapa?")
        finally:
            main_mod.app.dependency_overrides.pop(get_current_user, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
