"""
Module 22 — Fungsi Metrik Evaluasi Retrieval Murni (Precision@k, Hit Rate@k, MRR)
MathAI (Asisten AI Matematika SMA Kelas 10–12)
"""

from typing import Any, Callable, Dict, List


def _extract_text(item: Dict[str, Any]) -> str:
    if item.get("text") is not None:
        return str(item["text"])
    source = item.get("_source")
    if isinstance(source, dict) and source.get("text") is not None:
        return str(source["text"])
    return ""


def is_relevant(chunk_text: str, must_contain: List[str]) -> bool:
    """Proxy relevansi chunk berbasis kata kunci (minimal setengah kata kunci must_contain muncul)."""
    if not must_contain:
        return False
    text_lower = (chunk_text or "").lower()
    hits = sum(1 for kw in must_contain if kw.lower() in text_lower)
    return hits >= max(1, len(must_contain) // 2)


def precision_at_k(retrieved: List[Dict[str, Any]], must_contain: List[str], k: int = 3) -> float:
    """Proporsi chunk relevan di antara top-k hasil retrieval."""
    if k <= 0:
        return 0.0
    top_k = retrieved[:k]
    if not top_k:
        return 0.0
    relevant_count = sum(1 for r in top_k if is_relevant(_extract_text(r), must_contain))
    return relevant_count / len(top_k)


def hit_rate_at_k(retrieved: List[Dict[str, Any]], must_contain: List[str], k: int = 3) -> float:
    """1.0 jika minimal satu chunk relevan masuk top-k, selain itu 0.0."""
    if k <= 0:
        return 0.0
    top_k = retrieved[:k]
    return 1.0 if any(is_relevant(_extract_text(r), must_contain) for r in top_k) else 0.0


def reciprocal_rank(retrieved: List[Dict[str, Any]], must_contain: List[str]) -> float:
    """1 / posisi (1-based) chunk relevan pertama; 0.0 bila tidak ditemukan."""
    for i, r in enumerate(retrieved):
        if is_relevant(_extract_text(r), must_contain):
            return 1.0 / (i + 1)
    return 0.0


def evaluate_retriever(
    testset: List[Dict[str, Any]],
    retrieve_fn: Callable[[str], List[Dict[str, Any]]],
    k: int = 3,
) -> Dict[str, float]:
    """Menjalankan evaluasi Precision@k, Hit Rate@k, dan MRR pada golden testset MathAI."""
    if not testset:
        return {f"precision@{k}": 0.0, f"hit_rate@{k}": 0.0, "mrr": 0.0}

    p_sum = 0.0
    h_sum = 0.0
    rr_sum = 0.0
    for item in testset:
        retrieved = retrieve_fn(item["question"])
        must = item["must_contain"]
        p_sum += precision_at_k(retrieved, must, k=k)
        h_sum += hit_rate_at_k(retrieved, must, k=k)
        rr_sum += reciprocal_rank(retrieved, must)

    n = len(testset)
    return {
        f"precision@{k}": round(p_sum / n, 4),
        f"hit_rate@{k}": round(h_sum / n, 4),
        "mrr": round(rr_sum / n, 4),
    }
