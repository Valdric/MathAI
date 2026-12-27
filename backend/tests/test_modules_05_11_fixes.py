"""
Unit tests untuk perbaikan kesesuaian Module 05, 06, 08, 10, dan 11:
- Module 05: GET /health -> {"status": "ok"}
- Module 06: Default OLLAMA_MODEL seragam ("llama3.2:3b")
- Module 08: POST /api/chats/{chat_id}/ask/stream (JWT, streaming token, windowing 6 pesan, simpan DB)
- Module 10: Pembacaan env var KNOWLEDGE_BASE_PATH di rag_store, vector_store, rag, app.main
- Module 11: MathAIEmbeddingFunction memanggil embed_texts() (Ollama nomic-embed-text + fallback 768-D)
"""

import os
import subprocess
import sys
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_DIR)
for p in (BACKEND_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from api.index import app  # noqa: E402
from core.database import Base, get_db  # noqa: E402
from core.security import create_access_token, get_password_hash  # noqa: E402
from models.chat_model import ChatSession, Message  # noqa: E402
from models.user_model import User  # noqa: E402


class TestModule05HealthAndModule06Model(unittest.TestCase):
    def test_health_endpoint_returns_ok(self):
        client = TestClient(app)
        res = client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "ok"})

    def test_ollama_client_default_model_aligned(self):
        env = os.environ.copy()
        env.pop("OLLAMA_MODEL", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, '.'); from app.ollama_client import DEFAULT_CHAT_MODEL; print(DEFAULT_CHAT_MODEL)",
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "llama3.2:3b")


class TestModule10KnowledgeBasePathEnv(unittest.TestCase):
    def test_knowledge_base_path_env_is_respected(self):
        custom_path = "/tmp/custom_mathai_kb"
        env = os.environ.copy()
        env["KNOWLEDGE_BASE_PATH"] = custom_path
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; sys.path.insert(0, 'backend'); "
                    "import rag_store, vector_store, rag; "
                    "print(rag_store.KNOWLEDGE_BASE_DIR); "
                    "print(vector_store.DEFAULT_KB_PATH); "
                    "print(rag.KNOWLEDGE_BASE_PATH)"
                ),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [line.strip() for line in proc.stdout.strip().splitlines()]
        self.assertEqual(lines, [custom_path, custom_path, custom_path])

    def test_extract_text_reads_full_markdown_from_knowledge_base(self):
        from app.ingest import extract_text
        from app.main import KNOWLEDGE_BASE_PATH

        sample_md = os.path.join(KNOWLEDGE_BASE_PATH, "kelas_10", "bab_01_eksponen_dan_logaritma.md")
        self.assertTrue(os.path.isfile(sample_md))
        text = extract_text(sample_md)
        self.assertGreater(len(text), 1000)
        self.assertIn("Eksponen dan Logaritma", text)


class TestModule11EmbeddingFunction(unittest.TestCase):
    def test_mathai_embedding_function_delegates_to_embed_texts(self):
        import embeddings
        from rag_store import MathAIEmbeddingFunction

        fake_vec = [0.0] * 768
        fake_vec[0] = 1.0
        fn = MathAIEmbeddingFunction(base_url="http://mock-ollama:11434", model="nomic-embed-text")
        with patch.object(embeddings, "embed_texts", return_value=[fake_vec]) as mock_embed:
            res = fn(["Turunan fungsi aljabar"])
            mock_embed.assert_called_once_with(
                ["Turunan fungsi aljabar"],
                base_url="http://mock-ollama:11434",
                model="nomic-embed-text",
            )
            self.assertEqual(len(res), 1)
            self.assertEqual(len(res[0]), 768)
            self.assertEqual(fn.name(), "ollama_nomic_embed_text_768d")

    def test_compute_kb_fingerprint_changes_when_embedding_name_changes(self):
        from rag_store import compute_kb_fingerprint

        fp_default = compute_kb_fingerprint()
        fp_legacy = compute_kb_fingerprint(embedding_name="mathai_deterministic_768d")
        fp_nomic = compute_kb_fingerprint(embedding_name="ollama_nomic_embed_text_768d")
        self.assertEqual(fp_default, fp_nomic)
        self.assertNotEqual(fp_legacy, fp_nomic)


class TestModule08ChatAskStream(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

        def override_get_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        self._prev_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = override_get_db

        db = self.SessionLocal()
        self.user = User(
            email="streamtest@mathai.com",
            name="Tester Stream",
            password_hash=get_password_hash("secret123"),
        )
        db.add(self.user)
        db.commit()
        db.refresh(self.user)

        self.chat = ChatSession(
            user_id=self.user.id,
            title="Turunan Fungsi - Kelas 11",
            grade="Kelas 11",
            subject="Turunan Fungsi",
        )
        db.add(self.chat)
        db.commit()
        db.refresh(self.chat)

        # Seed 8 pesan historis untuk memastikan windowing 6 pesan terakhir bekerja
        for i in range(8):
            db.add(
                Message(
                    chat_id=self.chat.id,
                    sender="user" if i % 2 == 0 else "ai",
                    text=f"pesan historis ke-{i + 1}",
                )
            )
        db.commit()
        self.chat_id = self.chat.id
        self.token = create_access_token({"sub": str(self.user.id)})
        db.close()

        self.client = TestClient(app)

    def tearDown(self):
        if self._prev_override is not None:
            app.dependency_overrides[get_db] = self._prev_override
        else:
            app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=self.engine)

    def test_ask_stream_requires_auth(self):
        res = self.client.post(
            f"/api/chats/{self.chat_id}/ask/stream",
            json={"question": "Apa turunan x^2?"},
        )
        self.assertEqual(res.status_code, 401)

    # Catatan Module 24: test_legacy_non_streaming_root_chat_is_absent (Module 08) dihapus
    # karena endpoint POST /chat sengaja dihidupkan kembali di app/main.py sebagai endpoint LangGraph Agent.

    def test_ask_stream_streams_tokens_windows_history_and_persists_db(self):
        captured = {}

        def fake_stream(**kwargs):
            captured["history_messages"] = kwargs.get("history_messages")
            captured["use_rag"] = kwargs.get("use_rag")
            for tok in ["Turunan ", "$x^2$ ", "adalah ", "$2x$."]:
                yield tok

        with patch("rag.generate_answer_stream", side_effect=fake_stream):
            res = self.client.post(
                f"/api/chats/{self.chat_id}/ask/stream",
                headers={"Authorization": f"Bearer {self.token}"},
                json={"question": "Apa turunan x^2?", "use_rag": False},
            )

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.headers["content-type"].startswith("text/plain"))
        self.assertEqual(res.text, "Turunan $x^2$ adalah $2x$.")

        # Pastikan windowing membatasi maksimal 6 pesan terakhir
        self.assertEqual(len(captured["history_messages"]), 6)
        self.assertEqual(captured["history_messages"][0]["content"], "pesan historis ke-3")
        self.assertFalse(captured["use_rag"])

        # Pastikan pesan user dan balasan AI tersimpan ke DB
        db = self.SessionLocal()
        msgs = (
            db.query(Message)
            .filter(Message.chat_id == self.chat_id)
            .order_by(Message.id.asc())
            .all()
        )
        db.close()
        self.assertEqual(len(msgs), 10)  # 8 historis + 1 user + 1 ai
        self.assertEqual(msgs[-2].sender, "user")
        self.assertEqual(msgs[-2].text, "Apa turunan x^2?")
        self.assertEqual(msgs[-1].sender, "ai")
        self.assertEqual(msgs[-1].text, "Turunan $x^2$ adalah $2x$.")

    def test_ask_stream_error_fallback_is_not_persisted_to_db(self):
        def failing_stream(**kwargs):
            raise RuntimeError("ollama down")
            yield ""  # pragma: no cover

        with patch("rag.generate_answer_stream", side_effect=failing_stream):
            res = self.client.post(
                f"/api/chats/{self.chat_id}/ask/stream",
                headers={"Authorization": f"Bearer {self.token}"},
                json={"question": "Tes gagal stream", "use_rag": False},
            )

        self.assertEqual(res.status_code, 200)
        self.assertIn("Maaf, terjadi kesalahan", res.text)

        # Hanya pesan user yang tersimpan; teks fallback error tidak boleh mencemari DB
        db = self.SessionLocal()
        msgs = (
            db.query(Message)
            .filter(Message.chat_id == self.chat_id)
            .order_by(Message.id.asc())
            .all()
        )
        db.close()
        self.assertEqual(len(msgs), 9)  # 8 historis + 1 user (tanpa pesan error AI)
        self.assertEqual(msgs[-1].sender, "user")
        self.assertEqual(msgs[-1].text, "Tes gagal stream")

    def test_stream_ollama_chat_does_not_retry_fallback_after_yielding_chunk(self):
        import json as _json
        import rag

        calls = []

        class _BrokenMidStreamResp:
            status_code = 200

            def raise_for_status(self):
                return None

            def iter_lines(self):
                yield _json.dumps({"message": {"content": "Potongan awal "}, "done": False})
                raise ConnectionResetError("connection lost mid-stream")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def stream(self, method, url, json=None):
                calls.append(json["model"])
                return _BrokenMidStreamResp()

        with (
            patch.object(rag, "OLLAMA_MODEL", "model-utama"),
            patch.object(rag, "OLLAMA_FALLBACK_MODEL", "model-fallback"),
            patch.object(rag.httpx, "Client", _FakeClient),
        ):
            gen = rag._stream_ollama_chat([{"role": "user", "content": "halo"}])
            first = next(gen)
            self.assertEqual(first, "Potongan awal ")
            with self.assertRaises(RuntimeError):
                next(gen)

        # Wajib hanya memanggil model pertama — tidak boleh retry model fallback
        self.assertEqual(calls, ["model-utama"])


if __name__ == "__main__":
    unittest.main()

