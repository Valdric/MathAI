"""
MathAI FastAPI Application Entry Point
Author / Maintainer: Valdric
Repository: https://github.com/Valdric/MathAI
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import os
import sys

# Tambahkan path root backend & root repo agar import module bekerja
BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_ROOT)
for _p in (BACKEND_ROOT, REPO_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sqlalchemy import inspect, text
from api.routers import auth_router, user_router, chat_router, document_router, knowledge_router
from core.database import engine, Base, SessionLocal
from core.security import get_password_hash
from models.user_model import User
from rag import ensure_opensearch_indexed

# Buat tabel database secara otomatis jika belum ada
Base.metadata.create_all(bind=engine)


DEFAULT_TEST_USERS = (
    ("siswa@mathai.com", "Siswa MathAI", "user", "123456"),
    ("user@mathai.com", "User MathAI", "user", "123456"),
    ("admin@mathai.com", "Admin MathAI", "admin", "123456"),
)


def ensure_user_role_column(target_engine=engine) -> None:
    """Migrasi ringan agar DB SQLite/Postgres lama otomatis memiliki kolom user.role."""
    columns = {col["name"] for col in inspect(target_engine).get_columns("user")}
    if "role" not in columns:
        with target_engine.begin() as conn:
            conn.execute(
                text("ALTER TABLE \"user\" ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'user'")
            )


def ensure_default_user(session_factory=SessionLocal) -> None:
    """Pastikan 2 akun uji beda role (user, admin) tersedia dengan password ter-hash."""
    db = session_factory()
    try:
        changed = False
        for email, default_name, role, password in DEFAULT_TEST_USERS:
            user = db.query(User).filter(User.email == email).first()
            if not user:
                db.add(
                    User(
                        email=email,
                        name=default_name,
                        role=role,
                        password_hash=get_password_hash(password),
                    )
                )
                changed = True
            else:
                if not user.name:
                    user.name = default_name
                    changed = True
                if user.role != role:
                    user.role = role
                    changed = True
        if changed:
            db.commit()
    finally:
        db.close()


ensure_user_role_column()
ensure_default_user()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Index OpenSearch dibangun di thread latar bila belum mutakhir (server tidak tertahan);
    # selama itu retrieval memakai fallback keyword.
    ensure_opensearch_indexed(background=True)
    yield


app = FastAPI(title="MathAI API - Asisten AI Matematika SMA", version="2.0", lifespan=lifespan)

# Konfigurasi CORS agar frontend (React / Vite) dapat mengakses API ini
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registrasi semua routers
app.include_router(auth_router.router)
app.include_router(user_router.router)
app.include_router(chat_router.router)
app.include_router(document_router.router)
app.include_router(knowledge_router.router)

@app.get("/")
def home():
    return "Backend MathAI berjalan!"


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok"}


# Registrasi endpoint POST /chat/stream (Module 16)
import app.main as _stream_module  # noqa: E402, F401
