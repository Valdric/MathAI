"""
Unit test wajib untuk Module 27 (MLE): RBAC & Audit Logging (skema role final: user / admin).
Memverifikasi 6 kasus wajib:
1. Request POST /chat tanpa token JWT valid mengembalikan 401 Unauthorized.
2. Role "user" yang memicu query_data_operasional diblokir di call_tool (SQL tool tidak dipanggil)
   dan menghasilkan diizinkan=False pada called_tools.
3. Role "admin" diizinkan memanggil query_data_operasional dengan diizinkan=True.
4. Tool RAG (cari_dokumen_kb) tetap bisa diakses oleh semua role, termasuk "user".
5. log_audit() memakai query berparameter %s, menutup koneksi di finally:, dan tidak melempar
   exception saat terjadi psycopg2.OperationalError.
6. Pertanyaan tanpa tool (misal sapaan) tetap memanggil log_audit() 1 kali dengan
   tool_dipanggil=None, akses_diizinkan=True.
"""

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
from app.agent import ALL_TOOLS, SQL_ALLOWED_ROLES, build_agent  # noqa: E402
from app.audit import log_audit  # noqa: E402
from app.tools.rag_tool import RAG_TOOL_NAME  # noqa: E402
from app.tools.sql_tool import SQL_TOOL_NAME  # noqa: E402
from services.user_service import get_current_user  # noqa: E402


class TestModule27RbacAndAudit(unittest.TestCase):
    def setUp(self):
        import app.main as main_mod

        self.main_mod = main_mod
        self.client = TestClient(main_mod.app)

    def tearDown(self):
        self.main_mod.app.dependency_overrides.pop(get_current_user, None)

    def test_1_post_chat_without_jwt_returns_401(self):
        self.main_mod.app.dependency_overrides.pop(get_current_user, None)
        res = self.client.post("/chat", json={"message": "Halo"})
        self.assertEqual(res.status_code, 401)

        res_bad = self.client.post(
            "/chat",
            json={"message": "Halo"},
            headers={"Authorization": "Bearer token-palsu-tidak-valid"},
        )
        self.assertEqual(res_bad.status_code, 401)

    @patch("app.agent.query_data_operasional")
    def test_2_role_user_blocked_from_sql_tool_at_call_tool(self, mock_sql):
        self.assertEqual(SQL_ALLOWED_ROLES, {"admin"})
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-sql-1",
                        "function": {
                            "name": SQL_TOOL_NAME,
                            "arguments": {"tabel": "akun_siswa", "mode": "hitung_per_kelas"},
                        },
                    }
                ],
            },
            {
                "role": "assistant",
                "content": "Akses ditolak: role Anda tidak berwenang mengakses data operasional.",
            },
        ]

        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434")
        final_state = agent.invoke(
            {
                "messages": [{"role": "user", "content": "Berapa jumlah akun siswa?"}],
                "role": "user",
                "called_tools": [],
            }
        )

        # ALL_TOOLS tetap ditawarkan ke call_model (tidak disembunyikan)
        self.assertEqual(mock_ollama.chat.call_args_list[0].kwargs["tools"], ALL_TOOLS)
        # SQL tool dipastikan TIDAK pernah dieksekusi untuk role "user"
        mock_sql.assert_not_called()
        tool_msg = [m for m in final_state["messages"] if m.get("role") == "tool"][0]
        self.assertIn("Akses ditolak", tool_msg["content"])
        self.assertEqual(tool_msg["tool_call_id"], "call-sql-1")
        self.assertEqual(final_state["called_tools"], [{"tool": SQL_TOOL_NAME, "diizinkan": False}])

    @patch("app.agent.query_data_operasional", return_value="Kelas 10: 1 data")
    def test_3_role_admin_allowed_to_call_sql_tool(self, mock_sql):
        mock_ollama = MagicMock()
        mock_ollama.chat.side_effect = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-sql-admin",
                        "function": {
                            "name": SQL_TOOL_NAME,
                            "arguments": {
                                "tabel": "akun_siswa",
                                "mode": "hitung_per_kelas",
                                "kelas": "Kelas 10",
                            },
                        },
                    }
                ],
            },
            {"role": "assistant", "content": "Ada 1 akun siswa di Kelas 10."},
        ]

        agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434")
        final_state = agent.invoke(
            {
                "messages": [{"role": "user", "content": "Berapa jumlah akun siswa di Kelas 10?"}],
                "role": "admin",
                "called_tools": [],
            }
        )

        mock_sql.assert_called_once_with(
            tabel="akun_siswa", mode="hitung_per_kelas", kelas="Kelas 10"
        )
        self.assertEqual(final_state["called_tools"], [{"tool": SQL_TOOL_NAME, "diizinkan": True}])
        self.assertEqual(final_state["messages"][-1]["content"], "Ada 1 akun siswa di Kelas 10.")

    @patch("app.agent.rag_search", return_value="Rumus suku ke-n: Un = a + (n-1)b")
    def test_4_rag_tool_allowed_for_all_roles_including_user(self, mock_rag):
        for role in ("user", "admin"):
            mock_rag.reset_mock()
            mock_ollama = MagicMock()
            mock_ollama.chat.side_effect = [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call-rag-{role}",
                            "function": {
                                "name": RAG_TOOL_NAME,
                                "arguments": {"query": "barisan aritmetika"},
                            },
                        }
                    ],
                },
                {"role": "assistant", "content": "Rumusnya Un = a + (n-1)b."},
            ]

            agent = build_agent(mock_ollama, MagicMock(), "http://ollama:11434")
            final_state = agent.invoke(
                {
                    "messages": [{"role": "user", "content": "Apa rumus barisan aritmetika?"}],
                    "role": role,
                    "called_tools": [],
                }
            )

            mock_rag.assert_called_once()
            self.assertEqual(final_state["called_tools"], [{"tool": RAG_TOOL_NAME, "diizinkan": True}])

    @patch("app.audit.get_app_connection")
    def test_5_log_audit_parameterized_closes_conn_and_swallows_operational_error(self, mock_get_conn):
        mock_cursor = MagicMock()
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
        mock_get_conn.return_value = mock_conn

        log_audit(
            user_id="1",
            role="user",
            pertanyaan="Berapa jumlah siswa?",
            tool_dipanggil=SQL_TOOL_NAME,
            akses_diizinkan=False,
        )

        executed_sql, executed_params = mock_cursor.execute.call_args[0]
        self.assertIn("%s", executed_sql)
        self.assertNotIn("Berapa jumlah siswa?", executed_sql)
        self.assertEqual(
            executed_params,
            ("1", "user", "Berapa jumlah siswa?", SQL_TOOL_NAME, False, None),
        )
        mock_conn.close.assert_called_once()

        # Saat psycopg2.OperationalError / ProgrammingError (psycopg2.Error) -> tidak melempar exception & tetap aman
        for db_err in (
            psycopg2.OperationalError("postgres down"),
            psycopg2.ProgrammingError('relation "audit_log" does not exist'),
        ):
            mock_get_conn.side_effect = db_err
            with self.assertLogs("mathai.audit", level="ERROR") as cm:
                log_audit(
                    user_id="2",
                    role="admin",
                    pertanyaan="tes db error",
                    tool_dipanggil=None,
                    akses_diizinkan=True,
                )
            self.assertTrue(any("Gagal mencatat audit_log" in msg and str(db_err) in msg for msg in cm.output))

    def test_6_question_without_tool_logs_audit_once_with_none_and_true(self):
        self.main_mod.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=7, role="user"
        )
        fake_agent = MagicMock()
        fake_agent.invoke.return_value = {
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "Halo, kamu siapa?"},
                {"role": "assistant", "content": "Halo! Saya MathAI."},
            ],
            "called_tools": [],
        }

        with (
            patch.object(self.main_mod, "build_agent", return_value=fake_agent),
            patch.object(self.main_mod, "log_audit") as mock_log_audit,
            patch.object(self.main_mod, "get_cached_answer", return_value=None),
            patch.object(self.main_mod, "set_cached_answer"),
        ):
            res = self.client.post("/chat", json={"message": "Halo, kamu siapa?"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"reply": "Halo! Saya MathAI.", "tool_used": "none"})
        # Pastikan role berasal dari JWT (user), bukan body
        invoked_state = fake_agent.invoke.call_args[0][0]
        self.assertEqual(invoked_state["role"], "user")
        self.assertEqual(invoked_state["called_tools"], [])
        mock_log_audit.assert_called_once_with(
            user_id="7",
            role="user",
            pertanyaan="Halo, kamu siapa?",
            tool_dipanggil=None,
            akses_diizinkan=True,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
