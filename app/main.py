"""
Module 14, 16, 18 & 19 — Integrasi RAG OpenSearch (Vector, BM25, Hybrid RRF) ke Endpoint POST /chat/stream (MathAI).
Mendukung switch use_rag, grounding/fallback prompt (NO_CONTEXT & RAG_OFF), input teks & multimodal gambar (.jpg / .png base64).
"""

import html
import os
import sys
from typing import List, Literal, Optional
import httpx
from fastapi import HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")
for p in (ROOT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from api.index import app  # noqa: E402
from app.embeddings import embed_text  # noqa: E402
from app.ingest import discover_knowledge_base_files, ingest_document  # noqa: E402
from app.ollama_client import OllamaClient  # noqa: E402
from app.system_prompt import (  # noqa: E402
    MATHAI_SYSTEM_PROMPT,
    MATHAI_SYSTEM_PROMPT_NO_CONTEXT,
    MATHAI_SYSTEM_PROMPT_RAG_OFF,
    SANDWICH_DEFENSE_PREFIX,
)
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore  # noqa: E402
from data_science.feature_engineering import analyze_math_problem_hint  # noqa: E402

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)
KNOWLEDGE_BASE_PATH = os.environ.get("KNOWLEDGE_BASE_PATH", os.path.join(BACKEND_DIR, "knowledge_base"))
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")
UPLOAD_TEMPLATE_PATH = os.path.join(ROOT_DIR, "app", "templates", "upload.html")
RAG_TOP_K = 6
HISTORY_WINDOW = 6

vector_store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX)
ollama_client = OllamaClient(base_url=OLLAMA_BASE_URL)


def list_knowledge_base_documents(kb_path: Optional[str] = None) -> List[str]:
    """Daftar dokumen di KNOWLEDGE_BASE_PATH (termasuk subfolder kurikulum)."""
    target = kb_path or KNOWLEDGE_BASE_PATH
    if not os.path.isdir(target):
        return []
    return sorted(
        os.path.relpath(path, target).replace("\\", "/")
        for path in discover_knowledge_base_files(target)
    )


def _render_upload_page(message: Optional[str] = None, documents: Optional[List[str]] = None) -> HTMLResponse:
    docs = list_knowledge_base_documents() if documents is None else documents
    with open(UPLOAD_TEMPLATE_PATH, "r", encoding="utf-8") as f:
        page = f.read()
    msg_html = f'<p class="success">{html.escape(message)}</p>' if message else ""
    if docs:
        items = "\n".join(f"            <li>{html.escape(doc)}</li>" for doc in docs)
        docs_html = f'<ul class="doc-list">\n{items}\n        </ul>'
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
    with open(dest_path, "wb") as f:
        f.write(content)
    try:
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
        message = f"Dokumen '{filename}' berhasil diunggah dan di-index ({count} chunk)."
    except httpx.HTTPError:
        message = (
            f"Dokumen '{filename}' berhasil disimpan, tapi belum sempat di-index "
            "(OpenSearch belum terjangkau) — akan otomatis diproses begitu pipeline-nya berjalan."
        )
    except ValueError as exc:
        if os.path.exists(dest_path):
            os.remove(dest_path)
        raise HTTPException(status_code=400, detail=str(exc))
    return _render_upload_page(message=message)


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

        if not hits:
            try:
                from rag_store import query_knowledge_opensearch

                hits = query_knowledge_opensearch(expanded_query, n_results=RAG_TOP_K)
            except Exception:
                hits = []
    else:
        hits = []

    if request.use_rag and hits:
        def _hit_source(hit: dict) -> str:
            meta = hit.get("_source", {}).get("metadata") or hit.get("metadata") or {}
            return str(meta.get("source") or meta.get("source_file") or hit.get("_id", "dokumen"))

        context = "\n\n".join(
            f"[{_hit_source(hit)}]\n"
            f"{hit.get('_source', {}).get('text', hit.get('text', ''))}"
            for hit in hits
        )
        top_src = _hit_source(hits[0]).replace("\\", "/")
        is_custom_kb_doc = not top_src.startswith(("kelas_10/", "kelas_11/", "kelas_12/", "tambahan/"))
        if is_custom_kb_doc:
            system_prompt = (
                "Kamu adalah asisten AI MathAI berbasis Knowledge Base (RAG). "
                "Jawab pertanyaan pengguna secara langsung, ringkas, dan akurat HANYA berdasarkan fakta di dalam Konteks. "
                "Jangan mengarang fakta di luar Konteks. "
                'Jika jawaban pertanyaan TIDAK tercantum di dalam Konteks dan berada di luar topik Matematika SMA, '
                'balas persis: "Tolak. Karena pertanyaan di luar topik."'
            )
            grounded_content = f"Konteks:\n{context}\n\nPertanyaan: {effective_query}"
        else:
            system_prompt = MATHAI_SYSTEM_PROMPT
            grounded_content = f"{SANDWICH_DEFENSE_PREFIX}\n\nKonteks:\n{context}\n\nPertanyaan: {effective_query}"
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
