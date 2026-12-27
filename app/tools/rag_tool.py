"""
Module 24 (Tahap B) — Tool pertama untuk LangGraph Agent MathAI: pencarian dokumen Knowledge Base (RAG).
Memakai jalur hybrid search (Module 18-19) + cross-encoder reranking (Module 20) agar tidak regresi kualitas.
"""

from typing import Any, Optional
import httpx

from app.embeddings import embed_text
from app.vector_store import VectorStore

RAG_TOOL_NAME = "cari_dokumen_kb"

RAG_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": RAG_TOOL_NAME,
        "description": (
            "Mencari materi, rumus, konsep, contoh soal, atau informasi di dokumen Knowledge Base "
            "MathAI (kurikulum Matematika SMA Kelas 10-12 maupun dokumen yang diunggah pengguna). "
            "Gunakan untuk pertanyaan tentang MATERI, RUMUS, PROSEDUR, atau ISI DOKUMEN, bukan untuk "
            "angka/status data operasional siswa atau riwayat chat di database (untuk itu ada tool lain "
            "di Module 25)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Pertanyaan, rumus, atau topik yang ingin dicari di Knowledge Base",
                },
            },
            "required": ["query"],
        },
    },
}


def _extract_hit_text(hit: dict) -> str:
    if hit.get("text"):
        return str(hit["text"])
    src = hit.get("_source")
    if isinstance(src, dict) and src.get("text"):
        return str(src["text"])
    return ""


def rag_search(
    query: str,
    vector_store: VectorStore,
    ollama_base_url: str,
    reranker: Optional[Any] = None,
) -> str:
    """
    Refactor logika retrieval RAG (Module 9-22) menjadi tool berdiri sendiri:
    embed_text -> search_hybrid(top_k=20) -> reranker.rerank(top_k=3) (atau candidates[:3] bila reranker=None).
    Tidak memanggil LLM; hanya mengembalikan teks konteks untuk dibaca node call_model.
    """
    if not query or not query.strip():
        return "Query pencarian tidak boleh kosong."

    clean_query = query.strip()
    try:
        query_embedding = embed_text(clean_query, base_url=ollama_base_url)
        candidates = vector_store.search_hybrid(
            query_text=clean_query,
            query_embedding=query_embedding,
            top_k=20,
        )
        if reranker:
            try:
                results = reranker.rerank(clean_query, candidates, top_k=3)
            except Exception:
                results = candidates[:3]
        else:
            results = candidates[:3]
    except httpx.HTTPError:
        return "Tidak dapat mengakses knowledge base dokumen saat ini."

    if not results:
        return "Tidak ditemukan dokumen relevan di knowledge base untuk pertanyaan ini."

    texts = [_extract_hit_text(r) for r in results]
    joined = "\n\n".join(t for t in texts if t)
    return joined or "Tidak ditemukan dokumen relevan di knowledge base untuk pertanyaan ini."
