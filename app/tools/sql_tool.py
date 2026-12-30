"""
Module 25 (Tugas 1 MLE) — Tool SQL Data Operasional MathAI (PostgreSQL mathai_operasional).
Memakai pendekatan whitelisted query-builder + parameterized query (%s) melalui get_connection()
(driver psycopg2, role mathai_readonly). Tidak ada SQL bebas, SELECT *, maupun kolom password_hash.
"""

import datetime
from typing import Any, Optional
import psycopg2

from app.db import get_connection

SQL_TOOL_NAME = "query_data_operasional"

_ALLOWED_TABLES = {"akun_siswa", "riwayat_chat_siswa"}
_ALLOWED_MODES = {"hitung_per_kelas", "detail_siswa"}
_ALLOWED_KELAS = {"Kelas 10", "Kelas 11", "Kelas 12"}
_MAX_ROWS = 20

_SAFE_COLUMNS = {
    "akun_siswa": ("id", "siswa_id", "username", "kelas", "email"),
    "riwayat_chat_siswa": (
        "id",
        "siswa_id",
        "username",
        "kelas",
        "bab",
        "ringkasan_pertanyaan",
        "created_at",
    ),
}

SQL_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": SQL_TOOL_NAME,
        "description": (
            "Mengambil data operasional MathAI dari PostgreSQL — jumlah akun siswa atau "
            "riwayat chat siswa per kelas, atau detail data milik satu siswa berdasarkan siswa_id. "
            "WAJIB dipakai untuk pertanyaan yang menyebut kata seperti 'jumlah', 'berapa banyak', "
            "'berapa orang', 'akun siswa', 'detail siswa', 'riwayat chat', atau menyebut ID siswa "
            "(misalnya S-00101, S-00102). JANGAN dipakai untuk pertanyaan tentang materi, rumus, "
            "konsep, prosedur, atau contoh soal Matematika SMA — itu tugas tool cari_dokumen_kb."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tabel": {
                    "type": "string",
                    "enum": ["akun_siswa", "riwayat_chat_siswa"],
                    "description": "Tabel data operasional yang ingin diquery",
                },
                "mode": {
                    "type": "string",
                    "enum": ["hitung_per_kelas", "detail_siswa"],
                    "description": (
                        "hitung_per_kelas: hitung jumlah data per kelas (opsional difilter kelas tertentu). "
                        "detail_siswa: ambil detail baris untuk satu siswa_id tertentu."
                    ),
                },
                "kelas": {
                    "type": "string",
                    "enum": ["Kelas 10", "Kelas 11", "Kelas 12"],
                    "description": "Filter kelas opsional (hanya untuk mode hitung_per_kelas)",
                },
                "siswa_id": {
                    "type": "string",
                    "description": "ID siswa (wajib untuk mode detail_siswa), contoh: S-00101 atau S-00102",
                },
            },
            "required": ["tabel", "mode"],
        },
    },
}


def _format_value(val: Any) -> str:
    """Format nilai kolom PostgreSQL: None -> '-', date/datetime -> YYYY-MM-DD, lainnya -> str."""
    if val is None:
        return "-"
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.strftime("%Y-%m-%d")
    return str(val)


def query_data_operasional(
    tabel: str,
    mode: str,
    kelas: Optional[str] = None,
    siswa_id: Optional[str] = None,
) -> str:
    """Menjalankan query read-only tervalidasi (whitelist + parameterized %s + LIMIT 20) ke PostgreSQL."""
    if tabel not in _ALLOWED_TABLES or mode not in _ALLOWED_MODES:
        return "Tabel atau mode tidak dikenal atau tidak diizinkan."
    if kelas is not None and kelas != "" and kelas not in _ALLOWED_KELAS:
        return "Kelas tidak dikenal atau tidak diizinkan."
    if mode == "detail_siswa" and not (isinstance(siswa_id, str) and siswa_id.strip()):
        return "siswa_id wajib diisi untuk mode detail_siswa."

    cols = ", ".join(_SAFE_COLUMNS[tabel])
    conn = None
    try:
        conn = get_connection()
        with conn, conn.cursor() as cur:
            if mode == "hitung_per_kelas":
                if kelas:
                    cur.execute(
                        f"SELECT kelas, COUNT(*) FROM {tabel} WHERE kelas = %s GROUP BY kelas ORDER BY kelas LIMIT %s",
                        (kelas, _MAX_ROWS),
                    )
                else:
                    cur.execute(
                        f"SELECT kelas, COUNT(*) FROM {tabel} GROUP BY kelas ORDER BY kelas LIMIT %s",
                        (_MAX_ROWS,),
                    )
                rows = cur.fetchall()
                empty_msg = f"{kelas}: 0 data" if kelas else "Tidak ada data yang cocok."
                return "\n".join(f"{k}: {n} data" for k, n in rows) or empty_msg

            cur.execute(
                f"SELECT {cols} FROM {tabel} WHERE siswa_id = %s ORDER BY id DESC LIMIT %s",
                (siswa_id.strip(), _MAX_ROWS),
            )
            rows = cur.fetchall()
            if not rows:
                return "Tidak ada data yang cocok."
            col_names = _SAFE_COLUMNS[tabel]
            return "\n".join(
                ", ".join(f"{c}={_format_value(v)}" for c, v in zip(col_names, row))
                for row in rows
            )
    except psycopg2.OperationalError:
        return "Layanan database operasional sedang tidak dapat dihubungi."
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
