"""
Unit test untuk persistensi pesan Mode Agent (POST /chat + chat_id) ke SQLite.
Memverifikasi:
1. Request dengan chat_id valid menyimpan pasangan pesan user -> ai secara berurutan (+1ms).
2. chat_id milik user lain atau tidak ditemukan ditolak 404 sebelum agent/audit (anti-IDOR).
3. Request POST /chat tanpa chat_id tetap kompatibel tanpa menyentuh database SQLite.
"""

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from core.database import Base  # noqa: E402
from models.chat_model import ChatSession, Message  # noqa: E402
from models.user_model import User  # noqa: E402
from services.user_service import get_current_user  # noqa: E402


class TestPersistAgentChat(unittest.TestCase):
    def setUp(self):
        import app.main as main_mod

        self.main_mod = main_mod
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmpdir.name, "test_chat.db")
        self.engine = create_engine(
            f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
        )
        self.TestingSession = sessionmaker(
            autocommit=False, autoflush=False, bind=self.engine
        )
        Base.metadata.create_all(bind=self.engine)

        db = self.TestingSession()
        owner = User(id=3, name="Admin", email="admin@test.local", password_hash="x", role="admin")
        other = User(id=4, name="User", email="user@test.local", password_hash="x", role="user")
        self.owner_chat = ChatSession(id="chat-admin-1", user_id=3, title="Tes Agent")
        self.other_chat = ChatSession(id="chat-other-1", user_id=4, title="Milik Lain")
        db.add_all([owner, other, self.owner_chat, self.other_chat])
        db.commit()
        db.close()

        self.main_mod.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=3, role="admin"
        )
        self.client = TestClient(main_mod.app)

    def tearDown(self):
        self.main_mod.app.dependency_overrides.pop(get_current_user, None)
        self.engine.dispose()
        self.tmpdir.cleanup()

    def _read_messages(self, chat_id: str):
        db = self.TestingSession()
        try:
            return (
                db.query(Message)
                .filter(Message.chat_id == chat_id)
                .order_by(Message.timestamp.asc())
                .all()
            )
        finally:
            db.close()

    def test_valid_chat_id_persists_user_and_ai_in_order(self):
        fake_agent = MagicMock()
        fake_agent.invoke.return_value = {
            "messages": [{"role": "assistant", "content": "Ada 5 siswa Kelas 10."}],
            "called_tools": [{"tool": "query_data_operasional", "diizinkan": True}],
        }
        with (
            patch.object(self.main_mod, "SessionLocal", self.TestingSession),
            patch.object(self.main_mod, "build_agent", return_value=fake_agent),
            patch.object(self.main_mod, "log_audit"),
            patch.object(self.main_mod, "langfuse_client", MagicMock()),
        ):
            res = self.client.post(
                "/chat",
                json={"message": "Berapa siswa Kelas 10?", "chat_id": "chat-admin-1"},
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"reply": "Ada 5 siswa Kelas 10."})
        msgs = self._read_messages("chat-admin-1")
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0].sender, "user")
        self.assertEqual(msgs[0].text, "Berapa siswa Kelas 10?")
        self.assertEqual(msgs[1].sender, "ai")
        self.assertEqual(msgs[1].text, "Ada 5 siswa Kelas 10.")
        self.assertGreater(msgs[1].timestamp, msgs[0].timestamp)

    def test_rejects_other_users_or_missing_chat_id_with_404(self):
        for target_chat in ("chat-other-1", "tidak-ada"):
            with (
                patch.object(self.main_mod, "SessionLocal", self.TestingSession),
                patch.object(self.main_mod, "build_agent") as mock_build,
                patch.object(self.main_mod, "log_audit") as mock_audit,
            ):
                res = self.client.post(
                    "/chat",
                    json={"message": "Halo", "chat_id": target_chat},
                )
            self.assertEqual(res.status_code, 404)
            mock_build.assert_not_called()
            mock_audit.assert_not_called()

    def test_without_chat_id_skips_database(self):
        fake_agent = MagicMock()
        fake_agent.invoke.return_value = {
            "messages": [{"role": "assistant", "content": "OK"}],
            "called_tools": [],
        }
        with (
            patch.object(self.main_mod, "SessionLocal", side_effect=AssertionError("DB touched")),
            patch.object(self.main_mod, "build_agent", return_value=fake_agent),
            patch.object(self.main_mod, "log_audit"),
            patch.object(self.main_mod, "langfuse_client", MagicMock()),
        ):
            res = self.client.post("/chat", json={"message": "Halo"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"reply": "OK"})


if __name__ == "__main__":
    unittest.main(verbosity=2)

