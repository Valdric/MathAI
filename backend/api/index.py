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

from api.routers import auth_router, user_router, chat_router, document_router, knowledge_router
from core.database import engine, Base, SessionLocal
from core.security import get_password_hash
from models.user_model import User
from rag import ensure_opensearch_indexed

# Buat tabel database secara otomatis jika belum ada
Base.metadata.create_all(bind=engine)


def ensure_default_user() -> None:
    """Pastikan akun default siswa@mathai.com (password: 123456) tersedia."""
    db = SessionLocal()
    try:
        default_email = "siswa@mathai.com"
        user = db.query(User).filter(User.email == default_email).first()
        if not user:
            db.add(
                User(
                    email=default_email,
                    name="Siswa MathAI",
                    password_hash=get_password_hash("123456"),
                )
            )
            db.commit()
        elif not user.name:
            user.name = "Siswa MathAI"
            db.commit()
    finally:
        db.close()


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
