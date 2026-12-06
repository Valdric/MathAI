"""
Module 22 — Benchmark Evaluasi RAG MathAI (Vector k-NN vs BM25 vs Hybrid RRF)
Jalankan dari root repo: python -m app.run_evaluation
"""

import os
from app.embeddings import embed_text
from app.eval_testset import MATHAI_EVAL_TESTSET
from app.evaluation import evaluate_retriever
from app.vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore


def main() -> None:
    os_url = os.environ.get("OPENSEARCH_BASE_URL", DEFAULT_OPENSEARCH_URL)
    index_name = os.environ.get("OPENSEARCH_INDEX", DEFAULT_INDEX_NAME)
    k = 5

    vs = VectorStore(base_url=os_url, index_name=index_name, auto_index=True)

    methods = {
        "Vector k-NN (Module 13)": lambda q: vs.search(index_name, embed_text(q), k=k),
        "BM25 (Module 18)": lambda q: vs.search_bm25(q, top_k=k, index_name=index_name),
        "Hybrid RRF (Module 19)": lambda q: vs.search_hybrid(q, embed_text(q), top_k=k, index_name=index_name),
    }

    print(f"Evaluasi RAG MathAI (OpenSearch: {os_url} | Index: {index_name} | N={len(MATHAI_EVAL_TESTSET)}, k={k})")
    print("-" * 72)
    print(f"{'Metode':<28} {'Precision@5':>12} {'Hit Rate@5':>12} {'MRR':>12}")
    print("-" * 72)
    for label, fn in methods.items():
        scores = evaluate_retriever(MATHAI_EVAL_TESTSET, fn, k=k)
        print(
            f"{label:<28} {scores[f'precision@{k}']:>12.4f} "
            f"{scores[f'hit_rate@{k}']:>12.4f} {scores['mrr']:>12.4f}"
        )


if __name__ == "__main__":
    main()
