"""
Module 27 (Tugas 1 MLE) — Fungsi pencatatan audit log (append-only via role mathai_app).
Memakai ulang get_app_connection() dari app/db.py (driver psycopg2) dengan query berparameter %s.
"""

import logging
from datetime import datetime, timezone
from typing import Optional
import psycopg2

from app.db import get_app_connection

logger = logging.getLogger("mathai.audit")


def log_audit(
    user_id: str,
    role: str,
    pertanyaan: str,
    tool_dipanggil: Optional[str],
    akses_diizinkan: bool,
    ringkasan_data_diakses: Optional[str] = None,
) -> None:
    conn = None
    try:
        conn = get_app_connection()
        with conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO audit_log
                    (user_id, role, pertanyaan, tool_dipanggil, akses_diizinkan, ringkasan_data_diakses)
                VALUES (%s, %s, %s, %s, %s, %s)""",
                (user_id, role, pertanyaan, tool_dipanggil, akses_diizinkan, ringkasan_data_diakses),
            )
    except psycopg2.Error as exc:
        # Gagal audit TIDAK boleh menggagalkan chat (500), tapi wajib tercatat di log server.
        logger.error(
            "Gagal mencatat audit_log (user_id=%s, tool=%s, waktu=%s): %s",
            user_id,
            tool_dipanggil,
            datetime.now(timezone.utc).isoformat(),
            exc,
        )
    finally:
        if conn is not None:
            conn.close()
