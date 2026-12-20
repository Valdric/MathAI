"""
Module 20 — Cross-Encoder Reranking untuk MathAI (offline-first via sentence-transformers).
Menyortir ulang kandidat top-20 hasil retrieval (BM25 / Vector / Hybrid RRF) menjadi top-K terbaik.
"""

import os
from typing import Any, Dict, List, Optional

DEFAULT_RERANKER_MODEL = os.environ.get("RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")


def is_rerank_enabled() -> bool:
    """Kill-switch server-wide melalui env RERANK_ENABLED (default: true)."""
    return os.environ.get("RERANK_ENABLED", "true").strip().lower() == "true"


class Reranker:
    """Cross-encoder reranker berbasis sentence-transformers (lazy-loaded sekali per instance)."""

    def __init__(self, model_name: str = DEFAULT_RERANKER_MODEL, model: Any = None):
        self.model_name = model_name
        self._model = model

    @property
    def model(self) -> Any:
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.model_name)
        return self._model

    @model.setter
    def model(self, value: Any) -> None:
        self._model = value

    @staticmethod
    def _extract_text(candidate: Dict[str, Any]) -> str:
        if "text" in candidate and candidate["text"] is not None:
            return str(candidate["text"])
        source = candidate.get("_source")
        if isinstance(source, dict) and source.get("text") is not None:
            return str(source["text"])
        return ""

    def rerank(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        top_k: int = 3,
    ) -> List[Dict[str, Any]]:
        """Menyortir ulang daftar kandidat berdasarkan skor cross-encoder tanpa menghapus key lama."""
        if not candidates or top_k <= 0:
            return []

        pairs = [(query, self._extract_text(c)) for c in candidates]
        scores = self.model.predict(pairs)

        scored = [
            {**candidate, "rerank_score": float(score)}
            for candidate, score in zip(candidates, scores)
        ]
        scored.sort(key=lambda c: c["rerank_score"], reverse=True)
        return scored[:top_k]


_DEFAULT_RERANKER: Optional[Reranker] = None


def get_reranker() -> Optional[Reranker]:
    """Mengembalikan singleton Reranker bila RERANK_ENABLED=true, atau None jika dimatikan."""
    global _DEFAULT_RERANKER
    if not is_rerank_enabled():
        return None
    if _DEFAULT_RERANKER is None:
        _DEFAULT_RERANKER = Reranker()
    return _DEFAULT_RERANKER
