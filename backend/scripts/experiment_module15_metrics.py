"""
Module 14, 15, & 16 — Verifikasi & Eksperimen Konsep Semantic Search (ChromaDB)
Mengadaptasi seluruh tahapan pada 'panduan PDS 2.md' untuk proyek MathAI:
  1. Module 13 & 14 : Uji idempotensi ensure_collection() & upsert dokumen tanpa duplikasi.
  2. Module 15 (a)  : Perhitungan 2D Cosine Similarity, L2 Distance, dan Dot Product.
  3. Module 15 (b)  : Pembuktian Norma Vektor (Unit Vector = 1.0) pada nomic-embed-text.
  4. Module 15 (c)  : Eksperimen 3 Collection ChromaDB ('cosine', 'l2', 'ip') dengan materi MathAI
                      untuk membuktikan urutan ranking identik di ketiga metrik.
  5. Module 16      : Verifikasi RAG_TOP_K = 5 dan integrasi ke prompt chatbot MathAI.
"""

import math
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from embeddings import embed_text, embed_texts
from rag import RAG_TOP_K, retrieve_relevant_curriculum_context
from vector_store import VectorStore


def cosine_2d(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    return dot / (norm_a * norm_b)


def l2_2d(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def dot_2d(a, b):
    return sum(x * y for x, y in zip(a, b))


def normalize_vec(v):
    norm = math.sqrt(sum(x * x for x in v))
    if norm == 0:
        return v
    return [x / norm for x in v]


def main():
    print("=" * 75)
    print("TAHAP 1 — MODULE 15.2: SIMULASI 2 DIMENSI (COSINE vs L2 vs DOT PRODUCT)")
    print("=" * 75)
    A = [3, 4]
    B = [6, 8]
    C = [4, -3]
    print(f"Vektor A = {A}, B = {B} (searah, B = 2A), C = {C} (tegak lurus)")
    print(
        f"Pasangan (A, B) -> Cosine: {cosine_2d(A, B):.2f} | "
        f"L2 Distance: {l2_2d(A, B):.2f} | Dot Product: {dot_2d(A, B):.2f}"
    )
    print(
        f"Pasangan (A, C) -> Cosine: {cosine_2d(A, C):.2f} | "
        f"L2 Distance: {l2_2d(A, C):.2f} | Dot Product: {dot_2d(A, C):.2f}"
    )

    print("\n" + "=" * 75)
    print("TAHAP 2 — MODULE 15.4: CEK NORMA VEKTOR EMBEDDING (UNIT VECTOR = 1.0)")
    print("=" * 75)
    sample_emb = embed_text("Rumus suku ke-n barisan aritmetika dan deret geometri SMA")
    raw_norm = math.sqrt(sum(x * x for x in sample_emb))
    unit_emb = normalize_vec(sample_emb)
    unit_norm = math.sqrt(sum(x * x for x in unit_emb))
    print(f"Dimensi Vektor nomic-embed-text : {len(sample_emb)}")
    print(f"Norma Vektor Asli               : {raw_norm:.6f}")
    print(f"Norma Vektor Ternormalisasi     : {unit_norm:.6f} (Unit Vector ||v|| = 1.0)")

    print("\n" + "=" * 75)
    print("TAHAP 3 — MODULE 15.3: EKSPERIMEN 3 METRIK DI OPENSEARCH (cosinesimil, l2, innerproduct)")
    print("=" * 75)
    sample_docs = [
        ("bab_01_eksponen", "Kelas 10 Bab 1 Eksponen dan Logaritma: Sifat bilangan berpangkat dan logaritma."),
        ("bab_02_barisan", "Kelas 10 Bab 2 Barisan dan Deret: Barisan aritmetika Un = a + (n-1)b dan deret geometri."),
        ("bab_04_trigonometri", "Kelas 10 Bab 4 Trigonometri: Perbandingan sinus, cosinus, tangen pada segitiga siku-siku."),
        ("bab_06_matriks", "Kelas 11 Bab 6 Matriks: Determinan dan invers matriks ordo 2x2 serta operasi baris."),
        ("bab_02_investasi", "Kelas 12 Bab 2 Investasi dan Pinjaman: Perhitungan bunga tunggal, bunga majemuk, dan anuitas."),
        ("tl_bab_04_integral", "Kelas 12 Bab 4 Integral: Integral tak tentu, integral tentu, dan luas daerah di bawah kurva."),
    ]
    doc_ids = [d[0] for d in sample_docs]
    doc_texts = [d[1] for d in sample_docs]
    doc_embs = [normalize_vec(e) for e in embed_texts(doc_texts)]

    query_text = "bagaimana cara menghitung tabungan dengan bunga majemuk dan anuitas"
    query_emb = normalize_vec(embed_text(query_text))
    print(f"Query Uji: '{query_text}'\n")

    vs = VectorStore()
    rankings_by_metric = {}
    for space in ("cosinesimil", "l2", "innerproduct"):
        idx_name = f"mathai_test_{space}"
        vs.ensure_index(idx_name, space_type=space)
        vs.ensure_index(idx_name, space_type=space)  # idempotent check
        for did, dtxt, demb in zip(doc_ids, doc_texts, doc_embs):
            vs.index_document(idx_name, did, dtxt, demb, {"source": did})
            vs.index_document(idx_name, did, dtxt, demb, {"source": did})  # overwrite check
        assert vs.count(idx_name) == len(doc_ids), "Duplikasi terdeteksi!"

        hits = vs.search(idx_name, query_emb, k=len(doc_ids))
        hit_ids = [h["_id"] for h in hits]
        rankings_by_metric[space] = hit_ids
        print(f"Metrik '{space:<12}' (count={vs.count(idx_name)}) -> Urutan Top-6:")
        for rank_idx, h in enumerate(hits, start=1):
            print(f"  #{rank_idx}: {h['_id']:<20} (score={h['_score']:.4f})")
        print()
        vs.delete_index(idx_name)

    same_ranking = (
        rankings_by_metric["cosinesimil"]
        == rankings_by_metric["l2"]
        == rankings_by_metric["innerproduct"]
    )
    print(
        f"Apakah urutan ranking IDENTIK di ketiga metrik (cosinesimil == l2 == innerproduct)? -> {same_ranking}"
    )

    print("\n" + "=" * 75)
    print("TAHAP 4 — MODULE 16: VERIFIKASI RAG_TOP_K = 5 & INTEGRASI KONTEKS CHAT")
    print("=" * 75)
    from rag import ensure_chromadb_indexed
    ensure_chromadb_indexed(background=False)
    print(f"Konfigurasi RAG_TOP_K di backend/rag.py saat ini: {RAG_TOP_K}")
    ctx = retrieve_relevant_curriculum_context(
        "Jelaskan Masalah 5.1 tentang Susunan Kelereng pada materi Barisan dan Deret Kelas 10!"
    )
    chunks_returned = ctx.count("> **Sumber:**")
    print(f"Jumlah potongan referensi yang dikirim ke prompt AI: {chunks_returned} chunks")
    print(f"Apakah 'Masalah 5.1: Susunan Kelereng' masuk di posisi #1? -> {'Masalah 5.1: Susunan Kelereng' in ctx.splitlines()[2]}")
    print("=" * 75)


if __name__ == "__main__":
    main()
