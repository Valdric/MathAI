"""
Module 16, 18 & 19 — Integrasi RAG OpenSearch (Vector, BM25, Hybrid RRF) ke Endpoint POST /chat/stream (MathAI).
Mendukung input teks dan multimodal gambar (.jpg / .png base64) dengan RAG_TOP_K = 5.
"""

import os
import sys
from typing import List, Literal, Optional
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
from app.system_prompt import MATHAI_SYSTEM_PROMPT  # noqa: E402
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore  # noqa: E402
from data_science.feature_engineering import analyze_math_problem_hint  # noqa: E402
from rag import retrieve_relevant_curriculum_context  # noqa: E402

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)
RAG_TOP_K = 5
HISTORY_WINDOW = 6

vector_store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX)
ollama_client = OllamaClient(base_url=OLLAMA_BASE_URL)


class ChatMessageItem(BaseModel):
    role: str
    content: str
    images: Optional[List[str]] = None


class ChatStreamRequest(BaseModel):
    messages: List[ChatMessageItem] = []
    search_method: Literal["hybrid", "vector", "bm25"] = "hybrid"


@app.post("/chat/stream")
def chat_stream(request: ChatStreamRequest) -> StreamingResponse:
    """
    [Module 16, 18, 19] Endpoint streaming RAG MathAI (OpenSearch BM25 + k-NN RRF Hybrid):
    - Mengembalikan HTTP 400 jika messages kosong atau elemen terakhir bukan role 'user'.
    - Mendukung switch search_method: 'hybrid' (default RRF), 'vector' (k-NN), atau 'bm25'.
    - Menggunakan RAG_TOP_K = 5 dan mendukung payload multimodal (images base64).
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

    system_prompt = MATHAI_SYSTEM_PROMPT
    if hits:
        context = "\n\n".join(f"- {hit['_source']['text']}" for hit in hits)
        system_prompt += f"\n\nKonteks dari knowledge base:\n{context}"
    else:
        kb_ctx = retrieve_relevant_curriculum_context(query=expanded_query, n_results=RAG_TOP_K)
        if kb_ctx:
            system_prompt += f"\n\nKonteks dari knowledge base:\n{kb_ctx}"

    if math_hint.get("verification_hint"):
        system_prompt += (
            "\n\nVerifikasi Perhitungan Matematika:\n"
            + math_hint["verification_hint"]
        )

    ollama_messages = [{"role": "system", "content": system_prompt}]
    for m in recent:
        msg_dict = {"role": m.role, "content": m.content or effective_query}
        if m.images:
            msg_dict["images"] = m.images
        ollama_messages.append(msg_dict)

    return StreamingResponse(
        ollama_client.chat_stream(ollama_messages), media_type="text/plain"
    )
