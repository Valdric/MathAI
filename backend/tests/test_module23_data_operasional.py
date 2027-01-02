"""Unit tests untuk Module 23 Tahap B — halaman & endpoint /data-operasional."""

import os
import sys
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import bcrypt
import psycopg2
from psycopg2 import errors as pg_errors
from fastapi.testclient import TestClient

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(TESTS_DIR)
REPO_ROOT = os.path.dirname(BACKEND_DIR)
for _p in (REPO_ROOT, BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import app.main as main_module  # noqa: E402
from api.index import app  # noqa: E402


def _make_fake_conn(fetchall_side_effect=None, execute_side_effect=None):
    cur = MagicMock()
    if fetchall_side_effect is not None:
        cur.fetchall.side_effect = fetchall_side_effect
    if execute_side_effect is not None:
        cur.execute.side_effect = execute_side_effect
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False

    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


class TestModule23DataOperasional(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        rl_patcher = patch.object(main_module, "check_rate_limit")
        rl_patcher.start()
        self.addCleanup(rl_patcher.stop)
        inv_patcher = patch.object(main_module, "invalidate_answer_cache")
        inv_patcher.start()
        self.addCleanup(inv_patcher.stop)

    def test_get_data_operasional_renders_tables_with_explicit_columns(self) -> None:
        akun_rows = [
            {
                "id": 1,
                "siswa_id": "S-00101",
                "username": "budi_s",
                "kelas": "Kelas 10",
                "email": "budi@mathai.local",
            }
        ]
        riwayat_rows = [
            {
                "id": 1,
                "siswa_id": "S-00101",
                "username": "budi_s",
                "kelas": "Kelas 10",
                "bab": "Matriks",
                "ringkasan_pertanyaan": "<script>alert(1)</script> Determinan 2x2",
                "created_at": date(2026, 12, 25),
            }
        ]
        read_conn_1, read_cur_1 = _make_fake_conn(fetchall_side_effect=[akun_rows])
        read_conn_2, read_cur_2 = _make_fake_conn(fetchall_side_effect=[riwayat_rows])

        with (
            patch.object(main_module, "get_connection", side_effect=[read_conn_1, read_conn_2]) as mock_read,
            patch.object(main_module, "get_write_connection") as mock_write,
        ):
            res = self.client.get("/data-operasional")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(mock_read.call_count, 2)
        mock_write.assert_not_called()

        akun_sql = read_cur_1.execute.call_args[0][0]
        self.assertIn("SELECT id, siswa_id, username, kelas, email FROM akun_siswa", akun_sql)
        self.assertNotIn("SELECT *", akun_sql)
        self.assertNotIn("password_hash", akun_sql)

        self.assertIn("S-00101", res.text)
        self.assertIn("budi@mathai.local", res.text)
        self.assertIn("Matriks", res.text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", res.text)
        self.assertNotIn("<script>alert(1)</script>", res.text)
        read_conn_1.close.assert_called_once()
        read_conn_2.close.assert_called_once()

    def test_get_data_operasional_handles_postgres_offline(self) -> None:
        with patch.object(
            main_module,
            "get_connection",
            side_effect=psycopg2.OperationalError("connection refused"),
        ):
            res = self.client.get("/data-operasional")

        self.assertEqual(res.status_code, 503)
        self.assertIn("Gagal memuat data operasional dari PostgreSQL", res.text)

    def test_post_akun_siswa_hashes_password_with_bcrypt(self) -> None:
        write_conn, write_cur = _make_fake_conn()
        read_conn_1, _ = _make_fake_conn(fetchall_side_effect=[[]])
        read_conn_2, _ = _make_fake_conn(fetchall_side_effect=[[]])

        with (
            patch.object(main_module, "get_write_connection", return_value=write_conn) as mock_write,
            patch.object(main_module, "get_connection", side_effect=[read_conn_1, read_conn_2]),
        ):
            res = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00103",
                    "username": "andi_p",
                    "kelas": "Kelas 12",
                    "email": "andi@mathai.local",
                    "password": "rahasia123",
                },
            )

        self.assertEqual(res.status_code, 200)
        mock_write.assert_called_once()
        write_conn.commit.assert_called_once()
        write_conn.close.assert_called_once()

        sql, params = write_cur.execute.call_args[0]
        self.assertIn("INSERT INTO akun_siswa", sql)
        self.assertEqual(params[:4], ("S-00103", "andi_p", "Kelas 12", "andi@mathai.local"))
        stored_hash = params[4]
        self.assertNotEqual(stored_hash, "rahasia123")
        self.assertTrue(stored_hash.startswith("$2"))
        self.assertTrue(bcrypt.checkpw(b"rahasia123", stored_hash.encode("utf-8")))
        self.assertIn("berhasil ditambahkan", res.text)

    def test_post_akun_siswa_unique_violation_returns_friendly_409(self) -> None:
        write_conn, _ = _make_fake_conn(execute_side_effect=pg_errors.UniqueViolation("duplicate key"))
        read_conn_1, _ = _make_fake_conn(fetchall_side_effect=[[]])
        read_conn_2, _ = _make_fake_conn(fetchall_side_effect=[[]])

        with (
            patch.object(main_module, "get_write_connection", return_value=write_conn),
            patch.object(main_module, "get_connection", side_effect=[read_conn_1, read_conn_2]),
        ):
            res = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00101",
                    "username": "budi_s",
                    "kelas": "Kelas 10",
                    "email": "budi@mathai.local",
                    "password": "rahasia123",
                },
            )

        self.assertEqual(res.status_code, 409)
        write_conn.rollback.assert_called_once()
        write_conn.close.assert_called_once()
        self.assertIn("sudah terdaftar", res.text)

    def test_post_akun_siswa_rejects_invalid_kelas_and_short_password(self) -> None:
        read_conns = [_make_fake_conn(fetchall_side_effect=[[]])[0] for _ in range(4)]

        with (
            patch.object(main_module, "get_write_connection") as mock_write,
            patch.object(main_module, "get_connection", side_effect=read_conns),
        ):
            res_kelas = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00104",
                    "username": "citra",
                    "kelas": "Kelas 9",
                    "email": "citra@mathai.local",
                    "password": "rahasia123",
                },
            )
            res_pw = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00104",
                    "username": "citra",
                    "kelas": "Kelas 10",
                    "email": "citra@mathai.local",
                    "password": "123",
                },
            )

        self.assertEqual(res_kelas.status_code, 400)
        self.assertEqual(res_pw.status_code, 400)
        mock_write.assert_not_called()

    def test_post_riwayat_chat_inserts_via_writer(self) -> None:
        write_conn, write_cur = _make_fake_conn()
        read_conn_1, _ = _make_fake_conn(fetchall_side_effect=[[]])
        read_conn_2, _ = _make_fake_conn(fetchall_side_effect=[[]])

        with (
            patch.object(main_module, "get_write_connection", return_value=write_conn) as mock_write,
            patch.object(main_module, "get_connection", side_effect=[read_conn_1, read_conn_2]),
        ):
            res = self.client.post(
                "/data-operasional/riwayat-chat",
                data={
                    "siswa_id": "S-00101",
                    "username": "budi_s",
                    "kelas": "Kelas 10",
                    "bab": "Trigonometri",
                    "ringkasan_pertanyaan": "Cara mencari nilai sin 75 derajat",
                },
            )

        self.assertEqual(res.status_code, 200)
        mock_write.assert_called_once()
        write_conn.commit.assert_called_once()
        sql, params = write_cur.execute.call_args[0]
        self.assertIn("INSERT INTO riwayat_chat_siswa", sql)
        self.assertNotIn("created_at", sql)
        self.assertEqual(
            params,
            ("S-00101", "budi_s", "Kelas 10", "Trigonometri", "Cara mencari nilai sin 75 derajat"),
        )
        self.assertIn("berhasil ditambahkan", res.text)

    def test_post_riwayat_chat_fk_violation_returns_friendly_400(self) -> None:
        write_conn, _ = _make_fake_conn(
            execute_side_effect=pg_errors.ForeignKeyViolation("fk siswa_id violation")
        )
        read_conn_1, _ = _make_fake_conn(fetchall_side_effect=[[]])
        read_conn_2, _ = _make_fake_conn(fetchall_side_effect=[[]])

        with (
            patch.object(main_module, "get_write_connection", return_value=write_conn),
            patch.object(main_module, "get_connection", side_effect=[read_conn_1, read_conn_2]),
        ):
            res = self.client.post(
                "/data-operasional/riwayat-chat",
                data={
                    "siswa_id": "S-99999",
                    "username": "anon",
                    "kelas": "Kelas 10",
                    "bab": "Limit",
                    "ringkasan_pertanyaan": "Apa itu limit tak hingga?",
                },
            )

        self.assertEqual(res.status_code, 400)
        write_conn.rollback.assert_called_once()
        write_conn.close.assert_called_once()
        self.assertIn("belum terdaftar di akun_siswa", res.text)

    def test_post_endpoints_reject_varchar_overflow_with_400(self) -> None:
        read_conns = [_make_fake_conn(fetchall_side_effect=[[]])[0] for _ in range(8)]

        with (
            patch.object(main_module, "get_write_connection") as mock_write,
            patch.object(main_module, "get_connection", side_effect=read_conns),
        ):
            res_akun_user = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00105",
                    "username": "u" * 101,
                    "kelas": "Kelas 10",
                    "email": "ok@mathai.local",
                    "password": "rahasia123",
                },
            )
            res_akun_email = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00105",
                    "username": "valid_user",
                    "kelas": "Kelas 10",
                    "email": ("a" * 140) + "@mathai.local",
                    "password": "rahasia123",
                },
            )
            res_riwayat_user = self.client.post(
                "/data-operasional/riwayat-chat",
                data={
                    "siswa_id": "S-00101",
                    "username": "u" * 101,
                    "kelas": "Kelas 10",
                    "bab": "Matriks",
                    "ringkasan_pertanyaan": "Test panjang username",
                },
            )
            res_riwayat_bab = self.client.post(
                "/data-operasional/riwayat-chat",
                data={
                    "siswa_id": "S-00101",
                    "username": "budi_s",
                    "kelas": "Kelas 10",
                    "bab": "b" * 101,
                    "ringkasan_pertanyaan": "Test panjang bab",
                },
            )

        self.assertEqual(res_akun_user.status_code, 400)
        self.assertIn("Username maksimal 100 karakter", res_akun_user.text)
        self.assertEqual(res_akun_email.status_code, 400)
        self.assertIn("Email maksimal 150 karakter", res_akun_email.text)
        self.assertEqual(res_riwayat_user.status_code, 400)
        self.assertIn("Username maksimal 100 karakter", res_riwayat_user.text)
        self.assertEqual(res_riwayat_bab.status_code, 400)
        self.assertIn("Bab maksimal 100 karakter", res_riwayat_bab.text)
        mock_write.assert_not_called()

    def test_post_akun_siswa_string_truncation_returns_400(self) -> None:
        write_conn, _ = _make_fake_conn(
            execute_side_effect=pg_errors.StringDataRightTruncation("value too long")
        )
        read_conn_1, _ = _make_fake_conn(fetchall_side_effect=[[]])
        read_conn_2, _ = _make_fake_conn(fetchall_side_effect=[[]])

        with (
            patch.object(main_module, "get_write_connection", return_value=write_conn),
            patch.object(main_module, "get_connection", side_effect=[read_conn_1, read_conn_2]),
        ):
            res = self.client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00106",
                    "username": "valid_user",
                    "kelas": "Kelas 10",
                    "email": "ok@mathai.local",
                    "password": "rahasia123",
                },
            )

        self.assertEqual(res.status_code, 400)
        write_conn.rollback.assert_called_once()
        write_conn.close.assert_called_once()
        self.assertIn("melebihi batas karakter", res.text)

    def test_upload_page_has_data_operasional_nav_link(self) -> None:
        res = self.client.get("/upload")
        self.assertEqual(res.status_code, 200)
        self.assertIn('href="/data-operasional"', res.text)


if __name__ == "__main__":
    unittest.main()

