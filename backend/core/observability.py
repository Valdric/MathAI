"""
Module 21 — Utilitas Observability & Tracing Langfuse bersama untuk app/main.py dan backend/rag.py.
Menyediakan fallback no-op aman agar kegagalan Langfuse atau konfigurasi kosong tidak memutus layanan chat.
"""

import os
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))
load_dotenv()

try:
    from langfuse import Langfuse  # type: ignore
except Exception:  # pragma: no cover - fallback bila SDK belum terpasang di venv lokal
    Langfuse = None  # type: ignore

_PLACEHOLDER_KEYS = frozenset(
    {
        "pk-lf-xxxxxxxx",
        "sk-lf-xxxxxxxx",
        "pk-lf-salin-di-sini",
        "sk-lf-salin-di-sini",
    }
)


class _NoOpObservation:
    """Fallback aman ketika Langfuse belum dikonfigurasi atau sedang offline."""

    def span(self, *args: Any, **kwargs: Any) -> "_NoOpObservation":
        return _NoOpObservation()

    def generation(self, *args: Any, **kwargs: Any) -> "_NoOpObservation":
        return _NoOpObservation()

    def end(self, *args: Any, **kwargs: Any) -> None:
        return None

    def update(self, *args: Any, **kwargs: Any) -> None:
        return None


class _NoOpLangfuse:
    def trace(self, *args: Any, **kwargs: Any) -> _NoOpObservation:
        return _NoOpObservation()

    def flush(self) -> None:
        return None


def _is_configured_langfuse_key(value: Optional[str]) -> bool:
    cleaned = (value or "").strip()
    return bool(cleaned) and cleaned not in _PLACEHOLDER_KEYS


_UNSET = object()


def build_langfuse_client(langfuse_cls: Any = _UNSET) -> Any:
    """Inisialisasi Langfuse SDK dari env; fallback no-op bila key kosong/placeholder atau SDK absen."""
    cls = Langfuse if langfuse_cls is _UNSET else langfuse_cls
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    host = os.environ.get("LANGFUSE_HOST", "http://localhost:3000")
    if cls is None or not (_is_configured_langfuse_key(public_key) and _is_configured_langfuse_key(secret_key)):
        return _NoOpLangfuse()
    try:
        return cls(public_key=public_key, secret_key=secret_key, host=host)
    except Exception:
        return _NoOpLangfuse()


langfuse_client: Any = build_langfuse_client()


def safe_lf(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Eksekusi panggilan Langfuse secara aman agar gangguan observability tidak pernah memutus chat."""
    try:
        return fn(*args, **kwargs)
    except Exception:
        return _NoOpObservation()


def extract_chunk_source(hit: Dict[str, Any]) -> str:
    src_obj = hit.get("_source") if isinstance(hit.get("_source"), dict) else {}
    meta = src_obj.get("metadata") or hit.get("metadata") or {}
    return str(
        meta.get("source_file")
        or meta.get("source")
        or hit.get("_id")
        or hit.get("id")
        or "dokumen"
    )


def extract_chunk_preview(hit: Dict[str, Any], limit: int = 160) -> str:
    src_obj = hit.get("_source") if isinstance(hit.get("_source"), dict) else {}
    text = src_obj.get("text", hit.get("text", "")) or ""
    return str(text).strip()[:limit]


def summarize_chunks(
    hits: List[Dict[str, Any]],
    max_items: int = 5,
    limit: int = 160,
) -> List[Dict[str, Any]]:
    """Ringkasan chunk retrieval/rerank (source, preview, dan skor jika ada) untuk output span Langfuse."""
    summary: List[Dict[str, Any]] = []
    for hit in hits[:max_items]:
        if not isinstance(hit, dict):
            continue
        item: Dict[str, Any] = {
            "source": extract_chunk_source(hit),
            "preview": extract_chunk_preview(hit, limit=limit),
        }
        for key in ("rerank_score", "rrf_score", "bm25_score", "score", "distance"):
            val = hit.get(key)
            if isinstance(val, (int, float)):
                item[key] = round(float(val), 4)
                break
        summary.append(item)
    return summary
