"""
Unit test untuk Module 28: Redis — Cache, Job Queue, dan Rate Limiting.
Memverifikasi:
1. app/cache.py: pemisahan SHA-256 key per role & setelan retrieval, setex TTL,
   invalidate via scan_iter, serta graceful fallback saat redis.RedisError.
2. POST /chat: cache hit single-turn melewati agent & mencatat log_audit(tool_dipanggil="cache"),
   sedangkan multi-turn (history non-kosong) melewati cache sepenuhnya.
3. app/jobs.py: ingest_document_job() menjalankan ingest_document() sebelum invalidate_answer_cache().
4. handle_kb_upload(): menyimpan file ke disk lalu enqueue job ke RQ tanpa memanggil ingest_document() sinkron.
5. app/rate_limit.py: INCR atomik, EXPIRE hanya saat count == 1, HTTP 429 saat melebihi batas,
   serta fail-open saat Redis tidak terjangkau.
"""

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import redis
from fastapi import HTTPException
from fastapi.testclient import TestClient

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import app.cache as cache_mod  # noqa: E402
import app.jobs as jobs_mod  # noqa: E402
import app.rate_limit as rate_mod  # noqa: E402
from services.user_service import get_current_user  # noqa: E402


class TestModule28RedisCache(unittest.TestCase):
    def test_answer_key_isolates_role_and_retrieval_settings(self):
        k_admin = cache_mod._answer_key("berapa siswa?", "admin", "hybrid", True)
        k_user = cache_mod._answer_key("berapa siswa?", "user", "hybrid", True)
        k_bm25 = cache_mod._answer_key("berapa siswa?", "admin", "bm25", True)
        k_no_rerank = cache_mod._answer_key("berapa siswa?", "admin", "hybrid", False)

        self.assertTrue(k_admin.startswith("mathai:answer:"))
        self.assertEqual(len({k_admin, k_user, k_bm25, k_no_rerank}), 4)

    def test_set_get_and_invalidate_answer_cache(self):
        store = {}
        fake_redis = MagicMock()
        fake_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, (ttl, v))
        fake_redis.get.side_effect = lambda k: store[k][1] if k in store else None
        fake_redis.scan_iter.side_effect = lambda match, count=100: iter(list(store.keys()))
        fake_redis.delete.side_effect = lambda *keys: sum(store.pop(k, None) is not None for k in keys)

        with patch.object(cache_mod, "redis_client", fake_redis):
            cache_mod.set_cached_answer("halo", "admin", "hybrid", True, "jawaban admin")
            self.assertEqual(cache_mod.get_cached_answer("halo", "admin", "hybrid", True), "jawaban admin")
            self.assertIsNone(cache_mod.get_cached_answer("halo", "user", "hybrid", True))
            self.assertIsNone(cache_mod.get_cached_answer("halo", "admin", "bm25", True))
            self.assertEqual(cache_mod.invalidate_answer_cache(), 1)
            self.assertIsNone(cache_mod.get_cached_answer("halo", "admin", "hybrid", True))

        ttl, _ = fake_redis.setex.call_args[0][1], fake_redis.setex.call_args[0][2]
        self.assertEqual(ttl, cache_mod.CACHE_TTL_SECONDS)

    def test_cache_graceful_fallback_on_redis_error(self):
        broken_redis = MagicMock()
        broken_redis.get.side_effect = redis.RedisError("down")
        broken_redis.setex.side_effect = redis.RedisError("down")
        broken_redis.scan_iter.side_effect = redis.RedisError("down")

        with patch.object(cache_mod, "redis_client", broken_redis):
            self.assertIsNone(cache_mod.get_cached_answer("q", "user", "hybrid", True))
            cache_mod.set_cached_answer("q", "user", "hybrid", True, "a")
            self.assertEqual(cache_mod.invalidate_answer_cache(), 0)


class TestModule28ChatCacheIntegration(unittest.TestCase):
    def setUp(self):
        import app.main as main_mod

        self.main_mod = main_mod
        self.main_mod.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=3, role="admin"
        )
        self.client = TestClient(main_mod.app)

    def tearDown(self):
        self.main_mod.app.dependency_overrides.pop(get_current_user, None)

    def test_cache_hit_skips_agent_and_logs_audit(self):
        with (
            patch.object(self.main_mod, "check_rate_limit"),
            patch.object(self.main_mod, "get_cached_answer", return_value="Jawaban dari cache"),
            patch.object(self.main_mod, "build_agent") as mock_build,
            patch.object(self.main_mod, "log_audit") as mock_audit,
        ):
            res = self.client.post("/chat", json={"message": "Berapa akun siswa?"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"reply": "Jawaban dari cache", "tool_used": "cache"})
        mock_build.assert_not_called()
        mock_audit.assert_called_once_with(
            user_id="3",
            role="admin",
            pertanyaan="Berapa akun siswa?",
            tool_dipanggil="cache",
            akses_diizinkan=True,
        )

    def test_multiturn_bypasses_cache(self):
        fake_agent = MagicMock()
        fake_agent.invoke.return_value = {
            "messages": [{"role": "assistant", "content": "Jawaban multi-turn"}],
            "called_tools": [],
        }
        with (
            patch.object(self.main_mod, "check_rate_limit"),
            patch.object(self.main_mod, "get_cached_answer") as mock_get,
            patch.object(self.main_mod, "set_cached_answer") as mock_set,
            patch.object(self.main_mod, "build_agent", return_value=fake_agent),
            patch.object(self.main_mod, "log_audit"),
            patch.object(self.main_mod, "langfuse_client", MagicMock()),
        ):
            res = self.client.post(
                "/chat",
                json={
                    "message": "Kalau Kelas 11?",
                    "history": [{"role": "user", "content": "Berapa Kelas 10?"}],
                },
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"reply": "Jawaban multi-turn", "tool_used": "none"})
        mock_get.assert_not_called()
        mock_set.assert_not_called()

    def test_skips_cache_for_sql_tool_and_rbac_denial_but_caches_rag(self):
        cases = [
            ([{"tool": "query_data_operasional", "diizinkan": True}], False),
            ([{"tool": "query_data_operasional", "diizinkan": False}], False),
            ([{"tool": "cari_dokumen_kb", "diizinkan": True}], True),
        ]
        for called_tools, expect_cached in cases:
            fake_agent = MagicMock()
            fake_agent.invoke.return_value = {
                "messages": [{"role": "assistant", "content": "Hasil agent"}],
                "called_tools": called_tools,
            }
            with (
                patch.object(self.main_mod, "check_rate_limit"),
                patch.object(self.main_mod, "get_cached_answer", return_value=None),
                patch.object(self.main_mod, "set_cached_answer") as mock_set,
                patch.object(self.main_mod, "build_agent", return_value=fake_agent),
                patch.object(self.main_mod, "log_audit"),
                patch.object(self.main_mod, "langfuse_client", MagicMock()),
            ):
                res = self.client.post("/chat", json={"message": "Pertanyaan uji"})
            self.assertEqual(res.status_code, 200)
            if expect_cached:
                mock_set.assert_called_once()
            else:
                mock_set.assert_not_called()


class TestModule28QueueAndRateLimit(unittest.TestCase):
    def test_ingest_document_job_syncs_smartai_and_invalidates_cache_after_ingest(self):
        events = []

        def fake_ingest(*args, **kwargs):
            events.append("ingest")
            return 4

        def fake_sync(path, filename):
            events.append(("sync", path, filename))

        def fake_invalidate():
            events.append("invalidate")
            return 2

        with (
            patch.object(jobs_mod, "VectorStore"),
            patch.object(jobs_mod, "ingest_document", side_effect=fake_ingest),
            patch.object(jobs_mod, "_sync_file_to_smartai_knowledge", side_effect=fake_sync),
            patch.object(jobs_mod, "invalidate_answer_cache", side_effect=fake_invalidate),
        ):
            result = jobs_mod.ingest_document_job("/tmp/sample.md")

        self.assertEqual(events, ["ingest", ("sync", "/tmp/sample.md", "sample.md"), "invalidate"])
        self.assertEqual(result, {"file": "/tmp/sample.md", "chunks": 4, "cache_invalidated": 2})

        # Kegagalan sinkronisasi smartai_knowledge tidak boleh membatalkan invalidate_answer_cache()
        with (
            patch.object(jobs_mod, "VectorStore"),
            patch.object(jobs_mod, "ingest_document", return_value=3),
            patch.object(jobs_mod, "_sync_file_to_smartai_knowledge", side_effect=RuntimeError("sync fail")),
            patch.object(jobs_mod, "invalidate_answer_cache", return_value=1) as mock_inv,
        ):
            res2 = jobs_mod.ingest_document_job("/tmp/sample.md")
        mock_inv.assert_called_once()
        self.assertEqual(res2, {"file": "/tmp/sample.md", "chunks": 3, "cache_invalidated": 1})

    def test_handle_kb_upload_rejects_invalid_extension_and_empty_content_before_enqueue(self):
        import app.main as main_mod

        with tempfile.TemporaryDirectory() as tmp_dir:
            with (
                patch.object(main_mod, "KNOWLEDGE_BASE_PATH", tmp_dir),
                patch.object(main_mod.ingest_queue, "enqueue") as mock_enqueue,
            ):
                for bad_name, bad_content in (
                    ("malware.exe", b"binary"),
                    ("tanpa_ekstensi", b"isi"),
                    ("kosong.md", b""),
                    ("spasi.txt", b"   \n\t "),
                ):
                    with self.assertRaises(HTTPException) as ctx:
                        main_mod.handle_kb_upload(bad_name, bad_content)
                    self.assertEqual(ctx.exception.status_code, 400)
                    self.assertFalse(os.path.exists(os.path.join(tmp_dir, bad_name)))
                mock_enqueue.assert_not_called()

    def test_data_operasional_writes_invalidate_answer_cache(self):
        import app.main as main_mod

        fake_conn = MagicMock()
        fake_cur = MagicMock()
        fake_cur.__enter__.return_value = fake_cur
        fake_conn.cursor.return_value = fake_cur
        client = TestClient(main_mod.app)

        with (
            patch.object(main_mod, "check_rate_limit"),
            patch.object(main_mod, "get_write_connection", return_value=fake_conn),
            patch.object(main_mod, "fetch_akun_siswa", return_value=[]),
            patch.object(main_mod, "fetch_riwayat_chat_siswa", return_value=[]),
            patch.object(main_mod, "invalidate_answer_cache") as mock_inv,
        ):
            r1 = client.post(
                "/data-operasional/akun-siswa",
                data={
                    "siswa_id": "S-00999",
                    "username": "uji_cache",
                    "kelas": "Kelas 10",
                    "email": "uji@mathai.local",
                    "password": "password123",
                },
            )
            r2 = client.post(
                "/data-operasional/riwayat-chat",
                data={
                    "siswa_id": "S-00999",
                    "username": "uji_cache",
                    "kelas": "Kelas 10",
                    "bab": "Matriks",
                    "ringkasan_pertanyaan": "Determinan 2x2",
                },
            )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(mock_inv.call_count, 2)

    def test_handle_kb_upload_enqueues_job_without_sync_ingest(self):
        import app.main as main_mod

        fake_job = SimpleNamespace(id="job-123")
        with tempfile.TemporaryDirectory() as tmp_dir:
            with (
                patch.object(main_mod, "KNOWLEDGE_BASE_PATH", tmp_dir),
                patch.object(main_mod.ingest_queue, "enqueue", return_value=fake_job) as mock_enqueue,
                patch.object(main_mod, "ingest_document") as mock_sync_ingest,
            ):
                res = main_mod.handle_kb_upload("catatan.md", b"isi dokumen")

            self.assertEqual(res.status_code, 200)
            self.assertTrue(os.path.exists(os.path.join(tmp_dir, "catatan.md")))
            mock_sync_ingest.assert_not_called()
            mock_enqueue.assert_called_once_with(
                "app.jobs.ingest_document_job",
                os.path.join(tmp_dir, "catatan.md"),
            )
            self.assertIn("job-123", res.body.decode("utf-8"))

    def test_check_rate_limit_expire_on_first_blocks_429_and_fails_open(self):
        fake_req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
        fake_redis = MagicMock()
        fake_redis.incr.side_effect = [1, 2, 3]

        with patch.object(rate_mod, "redis_client", fake_redis):
            rate_mod.check_rate_limit(fake_req, bucket="chat", max_requests=2)
            rate_mod.check_rate_limit(fake_req, bucket="chat", max_requests=2)
            with self.assertRaises(HTTPException) as ctx:
                rate_mod.check_rate_limit(fake_req, bucket="chat", max_requests=2)

        self.assertEqual(ctx.exception.status_code, 429)
        fake_redis.expire.assert_called_once()

        broken_redis = MagicMock()
        broken_redis.incr.side_effect = redis.RedisError("redis down")
        with patch.object(rate_mod, "redis_client", broken_redis):
            rate_mod.check_rate_limit(fake_req, bucket="chat", max_requests=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
