"""
Module 14, 16, 18, 19, 20 & 21 — Integrasi RAG OpenSearch (Vector, BM25, Hybrid RRF, Reranking)
dan Observability Tracing Langfuse ke Endpoint POST /chat/stream (MathAI).
Mendukung switch use_rag, grounding/fallback prompt (NO_CONTEXT & RAG_OFF), input teks & multimodal gambar (.jpg / .png base64).
"""

import html
import os
import sys
import time
from datetime import datetime, timedelta
from typing import Any, Iterator, List, Literal, Optional
import bcrypt
import httpx
import psycopg2
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor
from fastapi import Depends, Form, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

try:
    from langfuse import Langfuse  # type: ignore
except Exception:  # pragma: no cover - fallback bila SDK belum terpasang di venv lokal
    Langfuse = None  # type: ignore

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from api.index import app  # noqa: E402
from app.agent import MAX_TOOL_ROUNDS, build_agent  # noqa: E402
from app.audit import log_audit  # noqa: E402
from app.db import get_connection, get_write_connection  # noqa: E402
from app.embeddings import embed_text  # noqa: E402
from app.ingest import discover_knowledge_base_files, ingest_document  # noqa: E402
from app.ollama_client import OllamaClient  # noqa: E402
from app.reranker import Reranker  # noqa: E402
from app.system_prompt import (  # noqa: E402
    MATHAI_SYSTEM_PROMPT,
    MATHAI_SYSTEM_PROMPT_AGENT,
    MATHAI_SYSTEM_PROMPT_NO_CONTEXT,
    MATHAI_SYSTEM_PROMPT_RAG_OFF,
)
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore  # noqa: E402
from core.observability import (  # noqa: E402
    _NoOpLangfuse,
    _NoOpObservation,
    _is_configured_langfuse_key,
    build_langfuse_client,
    extract_chunk_preview,
    langfuse_client,
    safe_lf as _safe_lf,
    summarize_chunks,
)
from data_science.feature_engineering import analyze_math_problem_hint  # noqa: E402
from core.database import SessionLocal  # noqa: E402
from models.chat_model import Message  # noqa: E402
from services.chat_service import ChatService  # noqa: E402
from services.user_service import get_current_user  # noqa: E402

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)
KNOWLEDGE_BASE_PATH = os.environ.get("KNOWLEDGE_BASE_PATH") or os.path.join(BACKEND_DIR, "knowledge_base")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")
UPLOAD_TEMPLATE_PATH = os.path.join(ROOT_DIR, "app", "templates", "upload.html")
DATA_OPERASIONAL_TEMPLATE_PATH = os.path.join(ROOT_DIR, "app", "templates", "data_operasional.html")
VALID_KELAS = frozenset({"Kelas 10", "Kelas 11", "Kelas 12"})
RAG_TOP_K = 6
RAG_HYBRID_TOP_K = int(os.environ.get("RAG_HYBRID_TOP_K", "3"))
RERANK_CANDIDATE_POOL = int(os.environ.get("RERANK_CANDIDATE_POOL", "20"))
HISTORY_WINDOW = 6

vector_store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX)
ollama_client = OllamaClient(base_url=OLLAMA_BASE_URL)
RERANK_ENABLED = os.environ.get("RERANK_ENABLED", "true").strip().lower() == "true"
reranker = Reranker() if RERANK_ENABLED else None


def _build_langfuse_client() -> Any:
    """[Module 21] Delegasi ke core.observability sambil mempertahankan monkeypatch main_mod.Langfuse."""
    return build_langfuse_client(langfuse_cls=Langfuse)


def _chunk_preview(hit: dict, limit: int = 100) -> str:
    return extract_chunk_preview(hit, limit=limit)


def traced_chat_stream(trace: Any, ollama_messages: List[dict]) -> Iterator[str]:
    """
    [Module 21] Generator pembungkus ollama_client.chat_stream() yang mencatat span generation
    (model, latency_ms, estimasi output token) lalu menutup trace + flush() di blok finally
    setelah token terakhir benar-benar terkirim (termasuk saat stream terputus / error).
    """
    started = time.perf_counter()
    model_name = os.environ.get("OLLAMA_MODEL", getattr(ollama_client, "model", "llama3.2:3b"))
    generation = _safe_lf(
        trace.generation,
        name="llm_generate_stream",
        model=model_name,
        input=ollama_messages,
    )
    accumulated = ""
    stream_error: Optional[str] = None
    try:
        for token in ollama_client.chat_stream(ollama_messages):
            accumulated += token
            yield token
    except Exception as exc:
        stream_error = str(exc)
        yield f"\n[Error LLM] Layanan AI sedang tidak terjangkau: {stream_error}"
    finally:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        approx_output_tokens = len(accumulated.split())
        end_kwargs: dict = {
            "output": accumulated,
            "metadata": {
                "latency_ms": latency_ms,
                "approx_output_tokens": approx_output_tokens,
            },
        }
        trace_kwargs: dict = {
            "output": {
                "reply": accumulated,
                "latency_ms": latency_ms,
                "approx_output_tokens": approx_output_tokens,
            },
        }
        if stream_error:
            end_kwargs["level"] = "ERROR"
            end_kwargs["status_message"] = stream_error
            trace_kwargs["level"] = "ERROR"
            trace_kwargs["output"]["error"] = stream_error
        _safe_lf(generation.end, **end_kwargs)
        _safe_lf(trace.update, **trace_kwargs)
        _safe_lf(langfuse_client.flush)


def list_knowledge_base_documents(kb_path: Optional[str] = None) -> List[str]:
    """Daftar dokumen di KNOWLEDGE_BASE_PATH (termasuk subfolder kurikulum)."""
    target = kb_path or KNOWLEDGE_BASE_PATH
    if not os.path.isdir(target):
        return []
    return sorted(
        os.path.relpath(path, target).replace("\\", "/")
        for path in discover_knowledge_base_files(target)
    )


def _render_upload_page(
    message: Optional[str] = None,
    documents: Optional[List[str]] = None,
    notice_kind: str = "success",
) -> HTMLResponse:
    docs = list_knowledge_base_documents() if documents is None else documents
    with open(UPLOAD_TEMPLATE_PATH, "r", encoding="utf-8") as f:
        page = f.read()
    css_class = {
        "update": "notice-update",
        "delete": "notice-delete",
    }.get(notice_kind, "success")
    close_svg = (
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>'
    )
    msg_html = (
        f'<div class="{css_class}" role="status">'
        f'<span>{html.escape(message)}</span>'
        f'<button type="button" class="notice-close" aria-label="Tutup notifikasi" title="Tutup" '
        f'onclick="this.parentElement.remove()">{close_svg}</button>'
        "</div>"
        if message
        else ""
    )
    if docs:
        trash_svg = (
            '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<polyline points="3 6 5 6 21 6"/>'
            '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
            '<path d="M10 11v6"/><path d="M14 11v6"/>'
            '<path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg>'
        )
        rows = []
        for doc in docs:
            safe_doc = html.escape(doc)
            is_user_kb = "/" not in doc and "\\" not in doc
            action_html = (
                f'<form class="doc-delete-form" action="/upload/delete" method="post" data-filename="{safe_doc}">'
                f'<input type="hidden" name="filename" value="{safe_doc}">'
                f'<button class="delete-btn" type="submit" title="Hapus {safe_doc}" aria-label="Hapus {safe_doc}">{trash_svg}</button>'
                "</form>"
                if is_user_kb
                else ""
            )
            rows.append(
                f'            <li><span class="doc-item-main"><span class="doc-name">{safe_doc}</span></span>{action_html}</li>'
            )
        docs_html = '<ul class="doc-list">\n' + "\n".join(rows) + "\n        </ul>"
    else:
        docs_html = '<p class="hint">Belum ada dokumen di knowledge base.</p>'
    page = (
        page.replace('href="http://localhost:5173"', f'href="{html.escape(FRONTEND_URL)}"')
        .replace("<!--DOC_COUNT-->", str(len(docs)))
        .replace("<!--MESSAGE_BLOCK-->", msg_html)
        .replace("<!--DOCUMENTS_BLOCK-->", docs_html)
    )
    return HTMLResponse(content=page, headers={"Cache-Control": "no-store"})


@app.get("/upload", response_class=HTMLResponse)
def upload_page() -> HTMLResponse:
    """[Module 16] Halaman Knowledge Base: form upload dokumen dan daftar dokumen yang sudah ada."""
    return _render_upload_page(message=None)


def fetch_akun_siswa() -> List[dict]:
    """[Module 23] Ambil daftar akun_siswa via mathai_readonly (kolom eksplisit tanpa password_hash)."""
    conn = get_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, siswa_id, username, kelas, email "
                "FROM akun_siswa ORDER BY id DESC"
            )
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def fetch_riwayat_chat_siswa() -> List[dict]:
    """[Module 23] Ambil daftar riwayat_chat_siswa via mathai_readonly."""
    conn = get_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, siswa_id, username, kelas, bab, ringkasan_pertanyaan, created_at "
                "FROM riwayat_chat_siswa ORDER BY id DESC"
            )
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _render_data_operasional_page(
    message: Optional[str] = None,
    is_error: bool = False,
    status_code: int = 200,
) -> HTMLResponse:
    akun_rows: List[dict] = []
    riwayat_rows: List[dict] = []
    try:
        akun_rows = fetch_akun_siswa()
        riwayat_rows = fetch_riwayat_chat_siswa()
    except psycopg2.Error:
        if not message:
            message = "Gagal memuat data operasional dari PostgreSQL. Pastikan service postgres sudah aktif."
            is_error = True
            status_code = 503

    with open(DATA_OPERASIONAL_TEMPLATE_PATH, "r", encoding="utf-8") as f:
        page = f.read()

    close_svg = (
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>'
    )
    msg_class = "notice-error" if is_error else "success"
    msg_html = (
        f'<div class="{msg_class}" role="status">'
        f'<span>{html.escape(message)}</span>'
        f'<button type="button" class="notice-close" aria-label="Tutup notifikasi" title="Tutup" '
        f'onclick="this.parentElement.remove()">{close_svg}</button>'
        "</div>"
        if message
        else ""
    )

    if akun_rows:
        akun_trs = "\n".join(
            "                    <tr>"
            f'<td class="mono">{html.escape(str(r["id"]))}</td>'
            f'<td class="mono">{html.escape(str(r["siswa_id"]))}</td>'
            f'<td>{html.escape(str(r["username"]))}</td>'
            f'<td><span class="badge-kelas">{html.escape(str(r["kelas"]))}</span></td>'
            f'<td>{html.escape(str(r["email"]))}</td>'
            "</tr>"
            for r in akun_rows
        )
        akun_html = (
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr><th>ID</th><th>Siswa ID</th><th>Username</th><th>Kelas</th><th>Email</th></tr></thead>"
            f"<tbody>\n{akun_trs}\n                </tbody></table></div>"
        )
    else:
        akun_html = '<p class="hint">Belum ada data akun siswa.</p>'

    if riwayat_rows:
        riwayat_trs = "\n".join(
            "                    <tr>"
            f'<td class="mono">{html.escape(str(r["id"]))}</td>'
            f'<td class="mono">{html.escape(str(r["siswa_id"]))}</td>'
            f'<td>{html.escape(str(r["username"]))}</td>'
            f'<td><span class="badge-kelas">{html.escape(str(r["kelas"]))}</span></td>'
            f'<td>{html.escape(str(r["bab"]))}</td>'
            f'<td>{html.escape(str(r["ringkasan_pertanyaan"]))}</td>'
            f'<td class="mono">{html.escape(str(r["created_at"]))}</td>'
            "</tr>"
            for r in riwayat_rows
        )
        riwayat_html = (
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr><th>ID</th><th>Siswa ID</th><th>Username</th><th>Kelas</th><th>Bab</th><th>Ringkasan Pertanyaan</th><th>Tanggal</th></tr></thead>"
            f"<tbody>\n{riwayat_trs}\n                </tbody></table></div>"
        )
    else:
        riwayat_html = '<p class="hint">Belum ada data riwayat chat siswa.</p>'

    page = (
        page.replace('href="http://localhost:5173"', f'href="{html.escape(FRONTEND_URL)}"')
        .replace("<!--MESSAGE_BLOCK-->", msg_html)
        .replace("<!--AKUN_COUNT-->", str(len(akun_rows)))
        .replace("<!--AKUN_TABLE_BLOCK-->", akun_html)
        .replace("<!--RIWAYAT_COUNT-->", str(len(riwayat_rows)))
        .replace("<!--RIWAYAT_TABLE_BLOCK-->", riwayat_html)
    )
    return HTMLResponse(content=page, status_code=status_code, headers={"Cache-Control": "no-store"})


@app.get("/data-operasional", response_class=HTMLResponse)
def data_operasional_page() -> HTMLResponse:
    """[Module 23] Halaman Data Operasional: form tambah akun_siswa & riwayat_chat_siswa beserta tabel data."""
    return _render_data_operasional_page()


@app.post("/data-operasional/akun-siswa", response_class=HTMLResponse)
def add_akun_siswa(
    siswa_id: str = Form(...),
    username: str = Form(...),
    kelas: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
) -> HTMLResponse:
    """[Module 23] Tambah akun_siswa via mathai_writer dengan password di-hash bcrypt."""
    clean_siswa_id = siswa_id.strip()
    clean_username = username.strip()
    clean_kelas = kelas.strip()
    clean_email = email.strip()

    if not (clean_siswa_id and clean_username and clean_email and password):
        return _render_data_operasional_page(
            message="Semua field akun siswa wajib diisi.",
            is_error=True,
            status_code=400,
        )
    if clean_kelas not in VALID_KELAS:
        return _render_data_operasional_page(
            message="Kelas harus salah satu dari: Kelas 10, Kelas 11, atau Kelas 12.",
            is_error=True,
            status_code=400,
        )
    if len(clean_siswa_id) > 12:
        return _render_data_operasional_page(
            message="Siswa ID maksimal 12 karakter.",
            is_error=True,
            status_code=400,
        )
    if len(clean_username) > 100:
        return _render_data_operasional_page(
            message="Username maksimal 100 karakter.",
            is_error=True,
            status_code=400,
        )
    if len(clean_email) > 150:
        return _render_data_operasional_page(
            message="Email maksimal 150 karakter.",
            is_error=True,
            status_code=400,
        )
    password_bytes = password.encode("utf-8")
    if len(password) < 6 or len(password_bytes) > 72:
        return _render_data_operasional_page(
            message="Password minimal 6 karakter dan maksimal 72 byte.",
            is_error=True,
            status_code=400,
        )

    password_hash = bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode("utf-8")
    conn = None
    try:
        conn = get_write_connection()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO akun_siswa (siswa_id, username, kelas, email, password_hash) "
                "VALUES (%s, %s, %s, %s, %s)",
                (clean_siswa_id, clean_username, clean_kelas, clean_email, password_hash),
            )
        conn.commit()
    except pg_errors.UniqueViolation:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message=f"Gagal menambahkan akun: Siswa ID '{clean_siswa_id}', username '{clean_username}', atau email '{clean_email}' sudah terdaftar.",
            is_error=True,
            status_code=409,
        )
    except pg_errors.CheckViolation:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message="Gagal menambahkan akun: nilai kelas tidak valid (pilih Kelas 10, Kelas 11, atau Kelas 12).",
            is_error=True,
            status_code=400,
        )
    except pg_errors.StringDataRightTruncation:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message="Gagal menambahkan akun: panjang input melebihi batas karakter kolom.",
            is_error=True,
            status_code=400,
        )
    except psycopg2.Error:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message="Terjadi kendala saat menyimpan akun siswa ke PostgreSQL. Coba lagi beberapa saat.",
            is_error=True,
            status_code=503,
        )
    finally:
        if conn is not None:
            conn.close()

    return _render_data_operasional_page(
        message=f"Akun siswa '{clean_siswa_id}' ({clean_username}) berhasil ditambahkan.",
    )


@app.post("/data-operasional/riwayat-chat", response_class=HTMLResponse)
def add_riwayat_chat(
    siswa_id: str = Form(...),
    username: str = Form(...),
    kelas: str = Form(...),
    bab: str = Form(...),
    ringkasan_pertanyaan: str = Form(...),
) -> HTMLResponse:
    """[Module 23] Tambah riwayat_chat_siswa via mathai_writer (created_at otomatis dari PostgreSQL)."""
    clean_siswa_id = siswa_id.strip()
    clean_username = username.strip()
    clean_kelas = kelas.strip()
    clean_bab = bab.strip()
    clean_ringkasan = ringkasan_pertanyaan.strip()

    if not (clean_siswa_id and clean_username and clean_bab and clean_ringkasan):
        return _render_data_operasional_page(
            message="Semua field riwayat chat siswa wajib diisi.",
            is_error=True,
            status_code=400,
        )
    if clean_kelas not in VALID_KELAS:
        return _render_data_operasional_page(
            message="Kelas harus salah satu dari: Kelas 10, Kelas 11, atau Kelas 12.",
            is_error=True,
            status_code=400,
        )
    if len(clean_siswa_id) > 12:
        return _render_data_operasional_page(
            message="Siswa ID maksimal 12 karakter.",
            is_error=True,
            status_code=400,
        )
    if len(clean_username) > 100:
        return _render_data_operasional_page(
            message="Username maksimal 100 karakter.",
            is_error=True,
            status_code=400,
        )
    if len(clean_bab) > 100:
        return _render_data_operasional_page(
            message="Bab maksimal 100 karakter.",
            is_error=True,
            status_code=400,
        )

    conn = None
    try:
        conn = get_write_connection()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO riwayat_chat_siswa (siswa_id, username, kelas, bab, ringkasan_pertanyaan) "
                "VALUES (%s, %s, %s, %s, %s)",
                (clean_siswa_id, clean_username, clean_kelas, clean_bab, clean_ringkasan),
            )
        conn.commit()
    except pg_errors.ForeignKeyViolation:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message=f"Gagal menambahkan riwayat chat: Siswa ID '{clean_siswa_id}' belum terdaftar di akun_siswa. Tambahkan akun siswa terlebih dahulu.",
            is_error=True,
            status_code=400,
        )
    except pg_errors.CheckViolation:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message="Gagal menambahkan riwayat chat: nilai kelas tidak valid (pilih Kelas 10, Kelas 11, atau Kelas 12).",
            is_error=True,
            status_code=400,
        )
    except pg_errors.StringDataRightTruncation:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message="Gagal menambahkan riwayat chat: panjang input melebihi batas karakter kolom.",
            is_error=True,
            status_code=400,
        )
    except psycopg2.Error:
        if conn is not None:
            conn.rollback()
        return _render_data_operasional_page(
            message="Terjadi kendala saat menyimpan riwayat chat ke PostgreSQL. Coba lagi beberapa saat.",
            is_error=True,
            status_code=503,
        )
    finally:
        if conn is not None:
            conn.close()

    return _render_data_operasional_page(
        message=f"Riwayat chat untuk siswa '{clean_siswa_id}' (bab {clean_bab}) berhasil ditambahkan.",
    )


def _delete_file_from_mathai_docs(filename: str) -> None:
    """Hapus seluruh chunk lama milik filename di index OPENSEARCH_INDEX (in-memory mirror maupun OpenSearch)."""
    try:
        from vector_store import _OPENSEARCH_MEM_INDICES

        mem_bucket = _OPENSEARCH_MEM_INDICES.get(OPENSEARCH_INDEX)
        if mem_bucket:
            stale_ids = [
                doc_id
                for doc_id, doc in list(mem_bucket.items())
                if (doc.get("metadata") or {}).get("source") == filename
                or doc_id.startswith(f"{filename}-")
            ]
            for doc_id in stale_ids:
                mem_bucket.pop(doc_id, None)
    except Exception:
        pass

    try:
        with httpx.Client(timeout=3.0) as client:
            client.post(
                f"{OPENSEARCH_BASE_URL}/{OPENSEARCH_INDEX}/_delete_by_query?refresh=true",
                json={"query": {"bool": {"should": [{"term": {"metadata.source.keyword": filename}}, {"term": {"metadata.source": filename}}]}}},
            )
    except Exception:
        pass


def _delete_file_from_indices(filename: str) -> None:
    """Hapus seluruh chunk milik filename dari smartai_knowledge dan mathai-docs (OpenSearch maupun in-memory)."""
    try:
        import rag_store

        client = rag_store.get_opensearch_client()
        col = rag_store.get_knowledge_collection(client)
        existing = col.get(where={"$or": [{"source_file": filename}, {"source": filename}]})
        if existing.get("ids"):
            col.delete(ids=existing["ids"])
            rag_store._COLLECTION_TEXT_CACHE.clear()
        manifest = rag_store._read_manifest(rag_store.OPENSEARCH_CACHE_DIR)
        manifest.pop(rag_store.KNOWLEDGE_COLLECTION_NAME, None)
        rag_store._write_manifest(manifest, rag_store.OPENSEARCH_CACHE_DIR)
    except Exception:
        pass

    _delete_file_from_mathai_docs(filename)


@app.post("/upload/delete", response_class=HTMLResponse)
def delete_uploaded_kb_document(filename: str = Form(...)) -> HTMLResponse:
    """Hapus hanya file unggahan pengguna di root KNOWLEDGE_BASE_PATH (file kurikulum resmi dilindungi)."""
    clean_name = (filename or "").strip()
    if clean_name.replace("\\", "/").startswith(("kelas_10/", "kelas_11/", "kelas_12/", "tambahan/")):
        raise HTTPException(
            status_code=403,
            detail="File kurikulum resmi tidak dapat dihapus lewat endpoint ini tanpa autentikasi",
        )
    if (
        not clean_name
        or clean_name in {".", ".."}
        or "/" in clean_name
        or "\\" in clean_name
        or clean_name.lower() in {"readme.md", "sma_m4thlab_curriculum.md"}
    ):
        raise HTTPException(status_code=400, detail="Nama file tidak valid untuk dihapus")

    kb_dir = os.path.abspath(KNOWLEDGE_BASE_PATH)
    target_path = os.path.abspath(os.path.join(kb_dir, clean_name))
    try:
        inside_kb = os.path.commonpath([kb_dir, target_path]) == kb_dir and target_path != kb_dir
    except ValueError:
        inside_kb = False
    if not inside_kb:
        raise HTTPException(status_code=400, detail="Nama file tidak valid untuk dihapus")

    if not os.path.isfile(target_path):
        return _render_upload_page(
            message=f"Dokumen '{clean_name}' tidak ditemukan di Knowledge Base.",
            notice_kind="delete",
        )

    try:
        os.remove(target_path)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Gagal menghapus file fisik: {exc}")

    _delete_file_from_indices(clean_name)
    return _render_upload_page(
        message=f"Dokumen '{clean_name}' berhasil dihapus dari Knowledge Base dan indeks OpenSearch.",
        notice_kind="delete",
    )


def _sync_file_to_smartai_knowledge(dest_path: str, filename: str) -> None:
    """Sinkronkan file yang diunggah lewat /upload ke index smartai_knowledge agar langsung terbaca di Chat UI React."""
    import rag_store
    from rag import process_document

    chunks = process_document(dest_path, source_name=filename)
    if not chunks:
        return
    client = rag_store.get_opensearch_client()
    col = rag_store.get_knowledge_collection(client)
    try:
        existing = col.get(where={"$or": [{"source_file": filename}, {"source": filename}]})
        if existing.get("ids"):
            col.delete(ids=existing["ids"])
    except Exception:
        pass

    prefix = filename.replace("\\", "/").replace("/", "_").replace(".", "_")
    ids = [f"{prefix}_{i:05d}" for i in range(len(chunks))]
    docs = [c["text"] for c in chunks]
    metas = []
    for i, c in enumerate(chunks):
        m = dict(c["metadata"])
        m.setdefault("source_file", filename)
        m.setdefault("source", filename)
        m.setdefault("chunk_index", i)
        m.setdefault("origin", "curriculum")
        metas.append(m)
    col.upsert(ids=ids, documents=docs, metadatas=metas)
    rag_store._COLLECTION_TEXT_CACHE.clear()


def handle_kb_upload(filename: str, content: bytes) -> HTMLResponse:
    """[Module 16] Simpan 1 file ke KNOWLEDGE_BASE_PATH, index level-chunk via ingest_document(), lalu render upload.html."""
    os.makedirs(KNOWLEDGE_BASE_PATH, exist_ok=True)
    dest_path = os.path.join(KNOWLEDGE_BASE_PATH, filename)
    is_update = os.path.exists(dest_path)
    with open(dest_path, "wb") as f:
        f.write(content)
    try:
        if is_update:
            _delete_file_from_mathai_docs(filename)
        count = ingest_document(
            dest_path,
            vector_store=vector_store,
            index_name=OPENSEARCH_INDEX,
            ollama_base_url=OLLAMA_BASE_URL,
        )
        try:
            _sync_file_to_smartai_knowledge(dest_path, filename)
        except Exception:
            pass
        if is_update:
            message = f"Diperbarui: Dokumen '{filename}' sudah ada di Knowledge Base — file dan indeks diperbarui ({count} chunk, bukan duplikat)."
        else:
            message = f"Dokumen '{filename}' berhasil diunggah dan di-index ({count} chunk)."
    except httpx.HTTPError:
        if is_update:
            message = (
                f"Diperbarui: Dokumen '{filename}' sudah ada di Knowledge Base dan file fisiknya diperbarui, "
                "tapi belum sempat di-index ulang (OpenSearch belum terjangkau) — akan otomatis diproses begitu pipeline-nya berjalan."
            )
        else:
            message = (
                f"Dokumen '{filename}' berhasil disimpan, tapi belum sempat di-index "
                "(OpenSearch belum terjangkau) — akan otomatis diproses begitu pipeline-nya berjalan."
            )
    except ValueError as exc:
        if not is_update and os.path.exists(dest_path):
            os.remove(dest_path)
        raise HTTPException(status_code=400, detail=str(exc))
    return _render_upload_page(message=message, notice_kind="update" if is_update else "success")


class ChatMessageItem(BaseModel):
    role: str
    content: str
    images: Optional[List[str]] = None


class ChatStreamRequest(BaseModel):
    messages: List[ChatMessageItem] = []
    use_rag: bool = True
    search_method: Literal["hybrid", "vector", "bm25"] = "hybrid"
    use_reranking: bool = True


class ChatRequest(BaseModel):
    message: str
    history: List[ChatMessageItem] = Field(default_factory=list)
    chat_id: Optional[str] = Field(default=None, max_length=36)


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat/stream")
def chat_stream(request: ChatStreamRequest) -> StreamingResponse:
    """
    [Module 14, 16, 18, 19] Endpoint streaming RAG MathAI (OpenSearch BM25 + k-NN RRF Hybrid):
    - Mengembalikan HTTP 400 jika messages kosong atau elemen terakhir bukan role 'user'.
    - Mendukung switch use_rag (default True); saat False, melewati embed_text() & vector_store sepenuhnya.
    - 3 jalur prompt: MATHAI_SYSTEM_PROMPT (grounded), NO_CONTEXT (index kosong/OpenSearch gagal), RAG_OFF (dimatikan user).
    - Mendukung switch search_method: 'hybrid' (default RRF), 'vector' (k-NN), atau 'bm25'.
    - Menggunakan RAG_TOP_K = 6 (Module 15) dan mendukung payload multimodal (images base64).
    """
    if not request.messages or request.messages[-1].role != "user":
        raise HTTPException(
            status_code=400,
            detail="messages harus non-kosong dan elemen terakhir harus role 'user'",
        )

    recent = request.messages[-HISTORY_WINDOW:]
    user_query = recent[-1].content.strip()
    if not user_query and not recent[-1].images:
        raise HTTPException(
            status_code=400,
            detail="content atau images pesan user terakhir tidak boleh kosong",
        )

    effective_query = user_query or "Tolong baca gambar soal matematika ini dan selesaikan langkah demi langkah."
    math_hint = analyze_math_problem_hint(effective_query)
    expanded_query = (
        f"{effective_query} {math_hint['query_expansion']}"
        if math_hint.get("query_expansion")
        else effective_query
    )

    trace = _safe_lf(
        langfuse_client.trace,
        name="chat_stream",
        input={
            "message": effective_query,
            "use_rag": request.use_rag,
            "search_method": request.search_method,
            "use_reranking": request.use_reranking,
        },
    )

    if request.use_rag:
        retrieval_span: Any = None
        try:
            do_rerank = request.use_reranking and reranker is not None
            pool_size = (
                RERANK_CANDIDATE_POOL
                if do_rerank
                else (RAG_HYBRID_TOP_K if request.search_method == "hybrid" else RAG_TOP_K)
            )
            retrieval_span = _safe_lf(
                trace.span,
                name="retrieval",
                input={
                    "query": expanded_query,
                    "method": request.search_method,
                    "pool_size": pool_size,
                },
            )
            if request.search_method == "bm25":
                candidates = vector_store.search_bm25(
                    expanded_query, top_k=pool_size, index_name=OPENSEARCH_INDEX
                )
            elif request.search_method == "vector":
                query_embedding = embed_text(expanded_query, base_url=OLLAMA_BASE_URL)
                candidates = vector_store.search(OPENSEARCH_INDEX, query_embedding, k=pool_size)
            else:
                query_embedding = embed_text(expanded_query, base_url=OLLAMA_BASE_URL)
                candidates = vector_store.search_hybrid(
                    expanded_query,
                    query_embedding=query_embedding,
                    top_k=pool_size,
                    index_name=OPENSEARCH_INDEX,
                )
            _safe_lf(
                retrieval_span.end,
                output={
                    "candidate_count": len(candidates),
                    "chunks": summarize_chunks(candidates, max_items=5),
                },
            )

            if do_rerank and candidates:
                rerank_span = _safe_lf(
                    trace.span,
                    name="rerank",
                    input={"candidate_count": len(candidates), "top_k": RAG_HYBRID_TOP_K},
                )
                try:
                    hits = reranker.rerank(expanded_query, candidates, top_k=RAG_HYBRID_TOP_K)
                    _safe_lf(
                        rerank_span.end,
                        output={
                            "top_chunks": [_chunk_preview(h) for h in hits],
                            "chunks": summarize_chunks(hits, max_items=len(hits)),
                        },
                    )
                except Exception as rerank_exc:
                    hits = candidates[:RAG_HYBRID_TOP_K]
                    _safe_lf(
                        rerank_span.end,
                        output={
                            "top_chunks": [_chunk_preview(h) for h in hits],
                            "chunks": summarize_chunks(hits, max_items=len(hits)),
                            "fallback": True,
                        },
                        level="ERROR",
                        status_message=str(rerank_exc),
                    )
            else:
                hits = candidates
        except httpx.HTTPError as exc:
            hits = []
            if retrieval_span is not None:
                _safe_lf(
                    retrieval_span.end,
                    output={"candidate_count": 0, "error": str(exc)},
                    level="ERROR",
                    status_message=str(exc),
                )
            _safe_lf(
                trace.update,
                output={"error": f"retrieval_failed: {exc}"},
                level="ERROR",
            )
    else:
        hits = []

    if request.use_rag and hits:
        context = "\n\n".join(
            f"[{(hit.get('_source', {}).get('metadata') or hit.get('metadata') or {}).get('source', hit.get('_id', 'dokumen'))}]\n"
            f"{hit.get('_source', {}).get('text', hit.get('text', ''))}"
            for hit in hits
        )
        system_prompt = MATHAI_SYSTEM_PROMPT
        grounded_content = f"Konteks:\n{context}\n\nPertanyaan: {effective_query}"
    elif request.use_rag:
        system_prompt = MATHAI_SYSTEM_PROMPT_NO_CONTEXT
        grounded_content = effective_query
    else:
        system_prompt = MATHAI_SYSTEM_PROMPT_RAG_OFF
        grounded_content = effective_query

    if math_hint.get("verification_hint"):
        system_prompt += (
            "\n\nVerifikasi Perhitungan Matematika:\n"
            + math_hint["verification_hint"]
        )

    ollama_messages = [{"role": "system", "content": system_prompt}]
    for m in recent[:-1]:
        msg_dict = {"role": m.role, "content": m.content}
        if m.images:
            msg_dict["images"] = m.images
        ollama_messages.append(msg_dict)

    last_msg_dict = {"role": "user", "content": grounded_content}
    if recent[-1].images:
        last_msg_dict["images"] = recent[-1].images
    ollama_messages.append(last_msg_dict)

    return StreamingResponse(
        traced_chat_stream(trace, ollama_messages), media_type="text/plain"
    )


def _check_chat_owner(chat_id: str, user_id: int) -> None:
    db = SessionLocal()
    try:
        ChatService(db).get_chat_session(chat_id, user_id)
    finally:
        db.close()


def _persist_agent_pair(chat_id: str, user_id: int, question: str, reply: str) -> None:
    db = SessionLocal()
    try:
        session = ChatService(db).get_chat_session(chat_id, user_id)
        now = datetime.utcnow()
        db.add(Message(chat_id=session.id, sender="user", text=question, timestamp=now))
        # +1ms agar urutan user -> ai selalu deterministik saat dibaca oleh ORDER BY timestamp ASC
        db.add(
            Message(
                chat_id=session.id,
                sender="ai",
                text=reply,
                timestamp=now + timedelta(milliseconds=1),
            )
        )
        session.updated_at = now
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, current_user: Any = Depends(get_current_user)) -> ChatResponse:
    """
    [Module 24, 25, 26 & 27] Endpoint non-streaming berbasis LangGraph Agent (tool-calling):
    - Identitas user & role wajib berasal dari token JWT (get_current_user), bukan body request.
    - Membangun graph agent per-request agar trace Langfuse (chat_agent) mencatat setiap node.
    - Mencatat seluruh percobaan akses tool (diizinkan/ditolak) maupun pertanyaan tanpa tool ke audit_log.
    - Jika chat_id disertakan, pasangan pesan user & balasan disimpan ke SQLite milik user tersebut.
    - Endpoint /chat/stream sengaja tidak diubah di luar kesepakatan auth.
    """
    user_message = (request.message or "").strip()
    if not user_message:
        raise HTTPException(status_code=400, detail="message tidak boleh kosong")

    user_id = str(getattr(current_user, "id", ""))
    user_role = str(getattr(current_user, "role", ""))
    chat_id = (request.chat_id or "").strip() or None
    if chat_id:
        _check_chat_owner(chat_id, int(user_id))

    trace = _safe_lf(
        langfuse_client.trace,
        name="chat_agent",
        input={"message": user_message},
    )

    agent = build_agent(
        ollama_client=ollama_client,
        vector_store=vector_store,
        ollama_base_url=OLLAMA_BASE_URL,
        reranker=reranker,
        trace=trace,
        model_name=os.environ.get("OLLAMA_MODEL", "llama3.2:3b"),
    )

    history_messages = [
        {"role": m.role, "content": m.content}
        for m in request.history
        if m.role in ("user", "assistant") and (m.content or "").strip()
    ]
    recent_history = (
        history_messages + [{"role": "user", "content": user_message}]
    )[-HISTORY_WINDOW:]

    initial_state = {
        "messages": [
            {"role": "system", "content": MATHAI_SYSTEM_PROMPT_AGENT},
            *recent_history,
        ],
        "role": user_role,
        "called_tools": [],
    }
    recursion_limit = max(8, MAX_TOOL_ROUNDS * 2 + 2)
    try:
        final_state = agent.invoke(initial_state, config={"recursion_limit": recursion_limit})
        reply = str(final_state["messages"][-1].get("content", ""))

        called_tools = final_state.get("called_tools", [])
        if called_tools:
            for entry in called_tools:
                log_audit(
                    user_id=user_id,
                    role=user_role,
                    pertanyaan=user_message,
                    tool_dipanggil=entry["tool"],
                    akses_diizinkan=entry["diizinkan"],
                )
        else:
            log_audit(
                user_id=user_id,
                role=user_role,
                pertanyaan=user_message,
                tool_dipanggil=None,
                akses_diizinkan=True,
            )

        if chat_id:
            _persist_agent_pair(chat_id, int(user_id), user_message, reply)

        _safe_lf(
            trace.update,
            output={"reply": reply, "message_count": len(final_state["messages"])},
        )
        return ChatResponse(reply=reply)
    except httpx.TimeoutException as exc:
        _safe_lf(
            trace.update,
            output={"error": f"ollama_timeout: {exc}"},
            level="ERROR",
            status_message=str(exc),
        )
        raise HTTPException(
            status_code=504,
            detail="Layanan AI Ollama melebihi batas waktu saat memproses agent.",
        ) from exc
    except httpx.HTTPError as exc:
        _safe_lf(
            trace.update,
            output={"error": f"ollama_http_error: {exc}"},
            level="ERROR",
            status_message=str(exc),
        )
        raise HTTPException(
            status_code=503,
            detail="Layanan AI Ollama sedang tidak dapat dijangkau.",
        ) from exc
    except Exception as exc:
        is_recursion = type(exc).__name__ == "GraphRecursionError"
        _safe_lf(
            trace.update,
            output={"error": f"{type(exc).__name__}: {exc}"},
            level="ERROR",
            status_message=str(exc),
        )
        if is_recursion:
            raise HTTPException(
                status_code=504,
                detail=f"Agent melebihi batas maksimum iterasi tool-calling (recursion_limit={recursion_limit}).",
            ) from exc
        raise HTTPException(
            status_code=503,
            detail="Terjadi kendala saat menjalankan LangGraph agent.",
        ) from exc
    finally:
        _safe_lf(langfuse_client.flush)
