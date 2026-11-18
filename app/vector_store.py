"""
Module 13 — Class VectorStore berbasis httpx untuk OpenSearch (cosinesimil, nmslib, hnsw, 768-D)
MathAI (Platform AI Tutor & Problem Solver Matematika SMA Kelas 10–12)
"""

import os
import sys

BACKEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from vector_store import (  # noqa: E402, F401
    COLLECTION_NAME,
    DEFAULT_CHROMA_PATH,
    DEFAULT_INDEX_NAME,
    DEFAULT_KB_PATH,
    DEFAULT_OPENSEARCH_URL,
    VectorStore,
)

__all__ = [
    "COLLECTION_NAME",
    "DEFAULT_CHROMA_PATH",
    "DEFAULT_INDEX_NAME",
    "DEFAULT_KB_PATH",
    "DEFAULT_OPENSEARCH_URL",
    "VectorStore",
]
