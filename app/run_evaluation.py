"""
Module 22 — Perbandingan Evaluasi Retrieval Sebelum vs Sesudah Reranking Cross-Encoder
Jalankan dari root repo: python -m app.run_evaluation
"""

import os
from typing import Any, Callable, Dict, List, Optional

from app.embeddings import DEFAULT_OLLAMA_BASE_URL, embed_text
from app.eval_testset import QA_TESTSET
from app.evaluation import hit_rate_at_k, precision_at_k, reciprocal_rank
from app.reranker import Reranker
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL)
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
OPENSEARCH_INDEX = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)
EVAL_TOP_K = 3
CANDIDATE_POOL = 20


def evaluate(
    retrieved_fn: Callable[[str], List[Dict[str, Any]]],
    label: str,
    testset: List[Dict[str, Any]] = QA_TESTSET,
    k: int = EVAL_TOP_K,
) -> Dict[str, float]:
    """Menghitung rata-rata Precision@k, Hit Rate@k, dan MRR pada test set berlabel."""
    if not testset:
        return {f"precision@{k}": 0.0, f"hit_rate@{k}": 0.0, "mrr": 0.0}

    precisions, hits, rrs = [], [], []
    for item in testset:
        retrieved = retrieved_fn(item["question"])
        precisions.append(precision_at_k(retrieved, item["must_contain"], k=k))
        hits.append(hit_rate_at_k(retrieved, item["must_contain"], k=k))
        rrs.append(reciprocal_rank(retrieved, item["must_contain"]))

    n = len(testset)
    scores = {
        f"precision@{k}": sum(precisions) / n,
        f"hit_rate@{k}": sum(hits) / n,
        "mrr": sum(rrs) / n,
    }
    print(f"--- {label} ---")
    print(f"Precision@{k} : {scores[f'precision@{k}']:.3f}")
    print(f"Hit Rate@{k}  : {scores[f'hit_rate@{k}']:.3f}")
    print(f"MRR         : {scores['mrr']:.3f}")
    return scores


def run_before_after_evaluation(
    store: VectorStore,
    reranker: Reranker,
    embed_fn: Optional[Callable[[str], List[float]]] = None,
    testset: List[Dict[str, Any]] = QA_TESTSET,
    k: int = EVAL_TOP_K,
    candidate_pool: int = CANDIDATE_POOL,
) -> Dict[str, Dict[str, float]]:
    """Membandingkan hybrid search sebelum vs sesudah reranking dari candidate_pool identik."""
    _embed = embed_fn or (lambda q: embed_text(q, base_url=OLLAMA_BASE_URL))
    emb_cache: Dict[str, List[float]] = {}

    def _cached_embed(question: str) -> List[float]:
        if question not in emb_cache:
            emb_cache[question] = _embed(question)
        return emb_cache[question]

    def before_rerank(question: str) -> List[Dict[str, Any]]:
        query_embedding = _cached_embed(question)
        return store.search_hybrid(question, query_embedding, top_k=k, candidate_pool=candidate_pool)

    def after_rerank(question: str) -> List[Dict[str, Any]]:
        query_embedding = _cached_embed(question)
        candidates = store.search_hybrid(question, query_embedding, top_k=candidate_pool, candidate_pool=candidate_pool)
        return reranker.rerank(question, candidates, top_k=k)

    before = evaluate(before_rerank, "SEBELUM Reranking (hybrid search saja)", testset=testset, k=k)
    after = evaluate(after_rerank, "SESUDAH Reranking (hybrid + cross-encoder)", testset=testset, k=k)

    metrics = [f"precision@{k}", f"hit_rate@{k}", "mrr"]
    deltas = {metric: after[metric] - before[metric] for metric in metrics}

    print("\n--- Perbandingan ---")
    for metric in metrics:
        print(f"{metric}: {before[metric]:.3f} -> {after[metric]:.3f} ({deltas[metric]:+.3f})")

    return {"before": before, "after": after, "delta": deltas}


def main() -> None:
    store = VectorStore(base_url=OPENSEARCH_BASE_URL, index_name=OPENSEARCH_INDEX, auto_index=True)
    reranker = Reranker()
    run_before_after_evaluation(store, reranker)


if __name__ == "__main__":
    main()
