"""
Module 22 — Framework Evaluasi RAG (Precision@k, Hit Rate@k, MRR, dan LLM-as-Judge lokal Ollama)
MathAI (Asisten AI Matematika SMA Kelas 10–12)
"""

import json
import os
from typing import Any, Callable, Dict, List
import httpx


def is_relevant(chunk_text: str, must_contain: List[str]) -> bool:
    """Proxy relevansi chunk berbasis kata kunci (minimal setengah kata kunci must_contain muncul)."""
    if not must_contain:
        return False
    text_lower = (chunk_text or "").lower()
    hits = sum(1 for kw in must_contain if kw.lower() in text_lower)
    return hits >= max(1, len(must_contain) // 2)


def precision_at_k(retrieved: List[Dict[str, Any]], must_contain: List[str], k: int = 5) -> float:
    """Proporsi chunk relevan di antara top-k hasil retrieval."""
    top_k = retrieved[:k]
    if not top_k:
        return 0.0
    relevant_count = sum(1 for r in top_k if is_relevant(r.get("text", ""), must_contain))
    return relevant_count / len(top_k)


def hit_rate_at_k(retrieved: List[Dict[str, Any]], must_contain: List[str], k: int = 5) -> float:
    """1.0 jika minimal satu chunk relevan masuk top-k, selain itu 0.0."""
    top_k = retrieved[:k]
    return 1.0 if any(is_relevant(r.get("text", ""), must_contain) for r in top_k) else 0.0


def reciprocal_rank(retrieved: List[Dict[str, Any]], must_contain: List[str]) -> float:
    """1 / posisi (1-based) chunk relevan pertama; 0.0 bila tidak ditemukan."""
    for i, r in enumerate(retrieved):
        if is_relevant(r.get("text", ""), must_contain):
            return 1.0 / (i + 1)
    return 0.0


def evaluate_retriever(
    testset: List[Dict[str, Any]],
    retrieve_fn: Callable[[str], List[Dict[str, Any]]],
    k: int = 5,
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


def judge_answer_local(
    question: str,
    context: str,
    answer: str,
    ollama_base_url: str = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
    model: str = os.environ.get("OLLAMA_MODEL", "llama3.2:3b"),
) -> Dict[str, Any]:
    """[Module 22] Evaluasi Faithfulness & Relevance (skala 1-5) menggunakan Ollama lokal (tanpa API cloud)."""
    prompt = (
        "Nilai jawaban tutor Matematika SMA berikut dalam format JSON valid dengan kunci "
        "`faithfulness` (1-5), `relevance` (1-5), dan `reason` (string singkat).\n\n"
        f"Pertanyaan: {question}\n"
        f"Konteks RAG: {context[:1500]}\n"
        f"Jawaban AI: {answer[:1500]}\n"
        "Jawab HANYA objek JSON."
    )
    with httpx.Client(timeout=60.0) as client:
        res = client.post(
            f"{ollama_base_url.rstrip('/')}/api/chat",
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.0},
            },
        )
        res.raise_for_status()
        content = res.json().get("message", {}).get("content", "{}")
        return json.loads(content)
