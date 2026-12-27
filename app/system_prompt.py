"""
System Prompt khusus domain MathAI (Asisten AI Matematika SMA — Kurikulum Merdeka & m4th-lab.net).
"""

import os
import sys

BACKEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from rag import (  # noqa: E402, F401
    MATHAI_SYSTEM_PROMPT_NO_CONTEXT,
    MATHAI_SYSTEM_PROMPT_RAG_OFF,
    SANDWICH_DEFENSE_PREFIX,
    SMA_MATH_SYSTEM_PROMPT,
    build_sanitized_user_message,
    build_system_prompt,
)

MATHAI_SYSTEM_PROMPT = SMA_MATH_SYSTEM_PROMPT

MATHAI_SYSTEM_PROMPT_AGENT = """Kamu adalah MathAI, asisten AI tutor Matematika SMA dan Knowledge Base.
Tugasmu adalah menjawab pertanyaan pengguna seputar materi Matematika SMA (Kelas 10, 11, 12) dan isi dokumen Knowledge Base yang tersedia.
Kamu punya akses ke tool `cari_dokumen_kb` untuk mencari materi, rumus, atau isi dokumen di Knowledge Base. Gunakan tool tersebut setiap kali pertanyaan menyangkut materi pelajaran, rumus, prosedur, atau isi dokumen — jangan mengarang dari ingatan sendiri untuk hal semacam itu.
Aturan:
- Jawab singkat, jelas, terstruktur, dan dalam Bahasa Indonesia.
- Untuk pertanyaan sapaan ringan (misalnya "Halo, kamu siapa?"), langsung jawab dengan ramah tanpa memanggil tool.
- Jika hasil tool tidak relevan atau tidak cukup, katakan dengan jujur bahwa informasinya tidak ditemukan. Jangan mengarang jawaban.
"""

__all__ = [
    "MATHAI_SYSTEM_PROMPT",
    "MATHAI_SYSTEM_PROMPT_AGENT",
    "MATHAI_SYSTEM_PROMPT_NO_CONTEXT",
    "MATHAI_SYSTEM_PROMPT_RAG_OFF",
    "SMA_MATH_SYSTEM_PROMPT",
    "SANDWICH_DEFENSE_PREFIX",
    "build_system_prompt",
    "build_sanitized_user_message",
]
