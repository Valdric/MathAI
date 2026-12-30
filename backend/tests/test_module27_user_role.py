"""
Unit test untuk Module 27 (Tugas 2 DA): kolom role pada User (user/admin), schema,
JWT payload, migrasi ringan DB lama, dan sinkronisasi 2 akun uji beda role.
"""

import os
import sys
import unittest
from jose import jwt
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_ROOT)
for _p in (BACKEND_ROOT, REPO_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.config import settings
from core.database import Base
from core.security import verify_password
from models.user_model import User
from schemas.user_schema import UserCreate, UserResponse, UserUpdate
from services.auth_service import AuthService
from services.user_service import UserService
from api.index import DEFAULT_TEST_USERS, ensure_default_user, ensure_user_role_column
from api.routers.user_router import update_account


class TestModule27UserRole(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_signup_forces_default_user_role(self):
        db = self.Session()
        try:
            auth = AuthService(db)
            payload = UserCreate(
                email="baru@mathai.com",
                name="User Baru",
                password="password123",
                role="admin",  # ekstra field tidak boleh menaikkan privilege
            )
            self.assertNotIn("role", payload.model_dump())
            auth.register(payload)
            saved = db.query(User).filter(User.email == "baru@mathai.com").first()
            self.assertIsNotNone(saved)
            self.assertEqual(saved.role, "user")
            self.assertNotEqual(saved.password_hash, "password123")
            self.assertTrue(verify_password("password123", saved.password_hash))
        finally:
            db.close()

    def test_default_test_users_seeded_and_synced_with_hashed_passwords(self):
        # Simulasikan akun admin lama yang role-nya tertinggal bernilai 'user'
        db = self.Session()
        try:
            db.add(
                User(
                    email="admin@mathai.com",
                    name="",
                    role="user",
                    password_hash="legacy-hash",
                )
            )
            db.commit()
        finally:
            db.close()

        ensure_default_user(session_factory=self.Session)
        ensure_default_user(session_factory=self.Session)  # idempotent
        db = self.Session()
        try:
            users = db.query(User).all()
            self.assertEqual(len(users), 3)
            roles = {u.email: u.role for u in users}
            self.assertEqual(
                roles,
                {
                    "siswa@mathai.com": "user",
                    "user@mathai.com": "user",
                    "admin@mathai.com": "admin",
                },
            )
            admin_user = db.query(User).filter(User.email == "admin@mathai.com").first()
            self.assertEqual(admin_user.name, "Admin MathAI")
            self.assertEqual(admin_user.role, "admin")

            auth = AuthService(db)
            for email, _name, expected_role, raw_pw in DEFAULT_TEST_USERS:
                u = db.query(User).filter(User.email == email).first()
                self.assertNotEqual(u.password_hash, raw_pw)
                if email == "user@mathai.com":
                    self.assertTrue(verify_password(raw_pw, u.password_hash))
                    res = auth.login(email, raw_pw)
                    self.assertEqual(res.user.role, expected_role)
                    decoded = jwt.decode(
                        res.token, settings.JWT_SECRET, algorithms=[settings.ALGORITHM]
                    )
                    self.assertEqual(decoded["sub"], str(u.id))
                    self.assertEqual(decoded["role"], expected_role)
        finally:
            db.close()

    def test_update_account_preserves_role_and_returns_it(self):
        ensure_default_user(session_factory=self.Session)
        db = self.Session()
        try:
            admin = db.query(User).filter(User.email == "admin@mathai.com").first()
            update_payload = UserUpdate(name="Admin Updated", role="user")
            self.assertNotIn("role", update_payload.model_dump(exclude_none=True))
            resp = update_account(update_payload, current_user=admin, db=db)
            self.assertEqual(resp["user"]["name"], "Admin Updated")
            self.assertEqual(resp["user"]["role"], "admin")

            refreshed = UserService(db).update_profile(admin.id, UserUpdate(name="Admin Final"))
            self.assertEqual(refreshed.role, "admin")
            self.assertEqual(UserResponse.model_validate(refreshed).role, "admin")
        finally:
            db.close()

    def test_ensure_user_role_column_migrates_legacy_table_idempotently(self):
        legacy_engine = create_engine("sqlite:///:memory:")
        try:
            with legacy_engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        CREATE TABLE "user" (
                            id INTEGER PRIMARY KEY,
                            email VARCHAR(120) UNIQUE NOT NULL,
                            name VARCHAR(100),
                            password_hash VARCHAR(255) NOT NULL
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO "user" (id, email, name, password_hash)
                        VALUES (1, 'lama@mathai.com', 'User Lama', 'hashed-value')
                        """
                    )
                )
            ensure_user_role_column(target_engine=legacy_engine)
            ensure_user_role_column(target_engine=legacy_engine)  # idempotent
            cols = {c["name"] for c in inspect(legacy_engine).get_columns("user")}
            self.assertIn("role", cols)
            with legacy_engine.connect() as conn:
                role_val = conn.execute(
                    text('SELECT role FROM "user" WHERE email = \'lama@mathai.com\'')
                ).scalar()
            self.assertEqual(role_val, "user")
        finally:
            legacy_engine.dispose()


if __name__ == "__main__":
    unittest.main()
