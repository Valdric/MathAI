import os

from app.cache import invalidate_answer_cache
from app.ingest import ingest_document
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://ollama:11434")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)


def ingest_document_job(file_path: str) -> dict:
    store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX)
    chunks = ingest_document(
        file_path,
        vector_store=store,
        index_name=OPENSEARCH_INDEX,
        ollama_base_url=OLLAMA_BASE_URL,
    )
    invalidated = invalidate_answer_cache()
    return {"file": file_path, "chunks": chunks, "cache_invalidated": invalidated}