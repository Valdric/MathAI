"""
Module 14, 16, 18 & 19 — Integrasi RAG OpenSearch (Vector, BM25, Hybrid RRF) ke Endpoint POST /chat/stream (MathAI).
Mendukung switch use_rag, grounding/fallback prompt (NO_CONTEXT & RAG_OFF), input teks & multimodal gambar (.jpg / .png base64).
"""

import os
import sys
from typing import List, Literal, Optional
import httpx
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from api.index import app  # noqa: E402
from app.embeddings import embed_text  # noqa: E402
from app.ollama_client import OllamaClient  # noqa: E402
from app.system_prompt import (  # noqa: E402
    MATHAI_SYSTEM_PROMPT,
    MATHAI_SYSTEM_PROMPT_NO_CONTEXT,
    MATHAI_SYSTEM_PROMPT_RAG_OFF,
)
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore  # noqa: E402
from data_science.feature_engineering import analyze_math_problem_hint  # noqa: E402

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)
KNOWLEDGE_BASE_PATH = os.environ.get("KNOWLEDGE_BASE_PATH") or os.path.join(BACKEND_DIR, "knowledge_base")
RAG_TOP_K = 6
HISTORY_WINDOW = 6

vector_store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX)
ollama_client = OllamaClient(base_url=OLLAMA_BASE_URL)


class ChatMessageItem(BaseModel):
    role: str
    content: str
    images: Optional[List[str]] = None


class ChatStreamRequest(BaseModel):
    messages: List[ChatMessageItem] = []
    use_rag: bool = True
    search_method: Literal["hybrid", "vector", "bm25"] = "hybrid"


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

    if request.use_rag:
        try:
            if request.search_method == "bm25":
                hits = vector_store.search_bm25(expanded_query, top_k=RAG_TOP_K, index_name=OPENSEARCH_INDEX)
            elif request.search_method == "vector":
                query_embedding = embed_text(expanded_query, base_url=OLLAMA_BASE_URL)
                hits = vector_store.search(OPENSEARCH_INDEX, query_embedding, k=RAG_TOP_K)
            else:
                query_embedding = embed_text(expanded_query, base_url=OLLAMA_BASE_URL)
                hits = vector_store.search_hybrid(
                    expanded_query,
                    query_embedding=query_embedding,
                    top_k=RAG_TOP_K,
                    index_name=OPENSEARCH_INDEX,
                )
        except httpx.HTTPError:
            hits = []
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
        ollama_client.chat_stream(ollama_messages), media_type="text/plain"
    )
