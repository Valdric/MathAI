import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")
for _p in (ROOT_DIR, BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.cache import invalidate_answer_cache
from app.ingest import ingest_document
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://ollama:11434")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)


def _sync_file_to_smartai_knowledge(dest_path: str, filename: str) -> None:
    """Sinkronkan file yang diunggah lewat /upload ke index smartai_knowledge agar terbaca di Chat UI React."""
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


def ingest_document_job(file_path: str) -> dict:
    store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX)
    chunks = ingest_document(
        file_path,
        vector_store=store,
        index_name=OPENSEARCH_INDEX,
        ollama_base_url=OLLAMA_BASE_URL,
    )
    try:
        _sync_file_to_smartai_knowledge(file_path, os.path.basename(file_path))
    except Exception:
        pass
    invalidated = invalidate_answer_cache()
    return {"file": file_path, "chunks": chunks, "cache_invalidated": invalidated}
