"""
Unit & Integration Tests untuk RAG MathAI (Module 10–22 — OpenSearch + Ollama + Hybrid RRF + ZIP/OCR + Evaluasi)
"""

import os
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from ingest import extract_text, split_markdown_into_chunks, discover_knowledge_base_files
from embeddings import embed_text
from vector_store import VectorStore, DEFAULT_KB_PATH, DEFAULT_OPENSEARCH_URL
from rag import retrieve_relevant_curriculum_context


class TestMathAIRAG(unittest.TestCase):
    def test_module10_knowledge_base_and_latex_atomic_chunking(self):
        """Module 10: Pastikan 29 dokumen ditemukan dan LaTeX $$...$$ tidak terpotong di tengah rumus."""
        files = discover_knowledge_base_files(DEFAULT_KB_PATH)
        self.assertGreaterEqual(len(files), 28)

        sample_path = os.path.join(DEFAULT_KB_PATH, "kelas_10", "bab_02_barisan_dan_deret.md")
        raw = extract_text(sample_path)
        self.assertIn("Barisan dan Deret", raw)

        # Uji chunking LaTeX atomik pada teks dengan blok persamaan panjang
        long_math_md = (
            '---\njudul: "Uji LaTeX"\nkelas: "12"\n---\n\n'
            + ("Penjelasan materi integral fungsi trigonometri. " * 20)
            + "\n\n$$\\int_{0}^{\\pi} \\left(\\sin^2(x) + \\cos^2(x) + \\frac{\\sqrt{x^2 + 1}}{x + 2}\\right) dx = \\pi$$\n\n"
            + ("Langkah lanjutan substitusi aljabar pada integral tentu. " * 20)
        )
        chunks = split_markdown_into_chunks(long_math_md, rel_path="kelas_12/uji.md", chunk_size=350, chunk_overlap=50)
        self.assertGreater(len(chunks), 1)
        # Pastikan tidak ada chunk yang memiliki jumlah delimiter $$ ganjil (terpotong di tengah)
        for ch in chunks:
            self.assertEqual(ch["text"].count("$$") % 2, 0, f"LaTeX $$ terpotong pada chunk: {ch['text']}")

    def test_module11_embedding_dimension_and_determinism(self):
        """Module 11: Pastikan nomic-embed-text menghasilkan vektor 768 dimensi & deterministik."""
        v1 = embed_text("Turunan fungsi trigonometri dan aturan rantai kelas 12")
        v2 = embed_text("Turunan fungsi trigonometri dan aturan rantai kelas 12")
        self.assertEqual(len(v1), 768)
        self.assertEqual(v1, v2)

    def test_module12_chromadb_semantic_search_and_scoping(self):
        """Module 12–13: Pastikan VectorStore OpenSearch berisi ribuan chunk materi dan pencarian semantik akurat."""
        from rag import ensure_opensearch_indexed

        ensure_opensearch_indexed(background=False)
        vs = VectorStore(auto_index=True)
        self.assertGreater(vs.count(), 2000)

        hits = vs.search("bagaimana cara menghitung bunga majemuk investasi dan pinjaman anuitas", k=3)
        self.assertGreaterEqual(len(hits), 1)
        sources = [h["metadata"].get("source", "") for h in hits]
        self.assertTrue(
            any("investasi_dan_pinjaman" in s or "barisan_dan_deret" in s for s in sources),
            f"Sumber tidak sesuai: {sources}",
        )

        # Uji integrasi dengan fungsi retrieve_relevant_curriculum_context di rag.py
        ctx = retrieve_relevant_curriculum_context(
            query="Tentukan determinan dan invers matriks ordo 2x2",
            grade="11",
            subject="Matriks",
        )
        self.assertIn("Referensi RAG #1", ctx)
        self.assertIn("bab_06_matriks.md", ctx)

    def test_module13_to_16_app_package_and_chat_stream(self):
        """Module 13–16: Verifikasi paket app/ OpenSearch (ensure_index idempotent, ingest_documents, .jpg/.png OCR, /chat/stream)."""
        import shutil
        import struct
        import tempfile
        import zlib
        from fastapi.testclient import TestClient

        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)

        from app.vector_store import VectorStore as AppVectorStore
        from app.ingest import extract_text, ingest_documents
        from app.system_prompt import MATHAI_SYSTEM_PROMPT
        from app.main import app, RAG_TOP_K

        self.assertEqual(RAG_TOP_K, 5)
        self.assertIn("Beyond Knowledge Base", MATHAI_SYSTEM_PROMPT)
        self.assertIn("Word Problems", MATHAI_SYSTEM_PROMPT)
        self.assertIn(r"\begin{aligned}", MATHAI_SYSTEM_PROMPT)
        self.assertIn(r"\text{", MATHAI_SYSTEM_PROMPT)
        self.assertIn("Identifikasi Fungsi Awal", MATHAI_SYSTEM_PROMPT)
        self.assertIn("Pencarian Titik Kritis", MATHAI_SYSTEM_PROMPT)
        self.assertIn("Substitusi Nilai Akhir", MATHAI_SYSTEM_PROMPT)
        self.assertIn("Aturan Verifikasi", MATHAI_SYSTEM_PROMPT)

        tmp_kb = tempfile.mkdtemp(prefix="mathai_kb_")
        try:
            vs = AppVectorStore(index_name="mathai-m13", auto_index=False)
            vs.delete_index("mathai-m13")
            vs.ensure_index("mathai-m13")
            vs.ensure_index("mathai-m13")

            doc_text = "Barisan aritmetika memiliki selisih dua suku berurutan tetap Un = a + (n-1)b"
            emb = embed_text(doc_text)
            vs.index_document("mathai-m13", "doc-1", doc_text, emb, {"source": "manual-test"})
            hits = vs.search("mathai-m13", embed_text("rumus suku ke-n deret aritmatika"), k=3)
            self.assertGreaterEqual(len(hits), 1)
            self.assertIn("aritmetika", hits[0]["_source"]["text"].lower())

            with open(os.path.join(tmp_kb, "eksponen.md"), "w", encoding="utf-8") as f:
                f.write("# Eksponen\nSifat pangkat a^m * a^n = a^(m+n)")
            with open(os.path.join(tmp_kb, "matriks.md"), "w", encoding="utf-8") as f:
                f.write("# Matriks\nDeterminan matriks 2x2 adalah ad - bc")

            # Uji ekstraksi gambar .png dengan metadata teks soal matematika
            png_text = b"description\x00Soal Trigonometri: Hitung nilai sin(30) + cos(60) = 1"
            text_chunk = struct.pack(">I", len(png_text)) + b"tEXt" + png_text + struct.pack(">I", zlib.crc32(b"tEXt" + png_text) & 0xFFFFFFFF)
            iend_chunk = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
            png_path = os.path.join(tmp_kb, "soal_trigonometri.png")
            with open(png_path, "wb") as pf:
                pf.write(b"\x89PNG\r\n\x1a\n" + text_chunk + iend_chunk)

            extracted_img = extract_text(png_path)
            self.assertIn("Soal Trigonometri", extracted_img)

            vs.delete_index("mathai-kb-m14")
            c1 = ingest_documents(tmp_kb, vs, "mathai-kb-m14")
            cnt1 = vs.count("mathai-kb-m14")
            c2 = ingest_documents(tmp_kb, vs, "mathai-kb-m14")
            cnt2 = vs.count("mathai-kb-m14")
            self.assertEqual((c1, c2, cnt1, cnt2), (3, 3, 3, 3))

            client = TestClient(app)
            r_empty = client.post("/chat/stream", json={"messages": []})
            self.assertEqual(r_empty.status_code, 400)
            r_role = client.post("/chat/stream", json={"messages": [{"role": "assistant", "content": "halo"}]})
            self.assertEqual(r_role.status_code, 400)
        finally:
            vs.delete_index("mathai-m13")
            vs.delete_index("mathai-kb-m14")
            shutil.rmtree(tmp_kb, ignore_errors=True)

    def test_random_math_screenshot_and_scanned_pdf_ocr(self):
        """Pastikan screenshot acak (.png/.jpg) dan PDF scan (gambar tertanam) dapat dideteksi OCR."""
        import tempfile
        import shutil
        from types import SimpleNamespace
        from unittest import mock
        from pypdf import PdfWriter
        import ingest

        tmp_dir = tempfile.mkdtemp(prefix="mathai_ocr_")
        try:
            # 1. Screenshot acak tanpa metadata tEXt -> dibaca via fallback Windows OCR
            img_path = os.path.join(tmp_dir, "Screenshot_2026.png")
            with open(img_path, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nfake-image-bytes")

            with mock.patch.object(
                ingest, "_extract_text_windows_ocr", return_value="Tentukan nilai x dari 2x + 5 = 17"
            ):
                extracted = ingest.extract_text_from_image(img_path)
            self.assertIn("Hasil Deteksi Teks OCR", extracted)
            self.assertIn("2x + 5 = 17", extracted)

            # 2. PDF berisi gambar scan (tanpa teks native) -> OCR gambar tertanam
            fake_img = SimpleNamespace(name="scan_page1.png", data=b"\x89PNG\r\n\x1a\nfake")
            fake_page = SimpleNamespace(extract_text=lambda: "", images=[fake_img])
            fake_reader = SimpleNamespace(pages=[fake_page])
            with mock.patch.object(ingest, "PdfReader", return_value=fake_reader), mock.patch.object(
                ingest, "_extract_text_windows_ocr", return_value="Hitung integral dari 3x^2 dx"
            ):
                pdf_text = ingest.extract_text_from_pdf(os.path.join(tmp_dir, "soal_scan.pdf"))
            self.assertIn("3x^2 dx", pdf_text)

            # 3. PDF kosong tanpa teks dan tanpa gambar tetap mengembalikan string kosong
            blank_pdf = os.path.join(tmp_dir, "blank.pdf")
            writer = PdfWriter()
            writer.add_blank_page(612, 792)
            with open(blank_pdf, "wb") as bf:
                writer.write(bf)
            self.assertEqual(ingest.extract_text_from_pdf(blank_pdf), "")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_zip_archive_extraction_and_zip_slip_protection(self):
        """Pastikan arsip .zip (.md, .docx, .png) dapat diekstrak aman, Zip Slip diabaikan, dan ZIP kosong ditolak."""
        import shutil
        import tempfile
        import zipfile
        from docx import Document as DocxDocument
        import ingest

        tmp_dir = tempfile.mkdtemp(prefix="mathai_zip_test_")
        try:
            # Buat file docx contoh
            docx_path = os.path.join(tmp_dir, "soal_limit.docx")
            doc = DocxDocument()
            doc.add_paragraph("Tentukan nilai lim x->0 (sin 3x) / x = 3")
            doc.save(docx_path)

            zip_path = os.path.join(tmp_dir, "paket_soal_sma.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("soal_turunan.md", "# Turunan\nTentukan turunan pertama dari $f(x) = x^3 + 2x$.")
                zf.write(docx_path, arcname="folder/soal_limit.docx")
                zf.writestr("../escape_evil.txt", "JANGAN BOLEH DIEKSTRAK")
                zf.writestr("__MACOSX/._soal_turunan.md", "metadata macos")

            text = ingest.extract_text(zip_path)
            self.assertIn("Arsip ZIP", text)
            self.assertIn("f(x) = x^3 + 2x", text)
            self.assertIn("sin 3x", text)
            self.assertNotIn("JANGAN BOLEH DIEKSTRAK", text)

            # ZIP tanpa file didukung harus melempar ValueError
            empty_zip = os.path.join(tmp_dir, "kosong.zip")
            with zipfile.ZipFile(empty_zip, "w") as zf:
                zf.writestr("script.exe", b"MZ")
            with self.assertRaises(ValueError):
                ingest.extract_text(empty_zip)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_module18_19_bm25_hybrid_rrf_and_module22_evaluation(self):
        """Module 18, 19 & 22: Verifikasi BM25, Hybrid Search RRF (OpenSearch), dan metrik Evaluasi RAG."""
        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)

        from app.evaluation import evaluate_retriever, hit_rate_at_k, is_relevant, precision_at_k, reciprocal_rank
        from app.eval_testset import MATHAI_EVAL_TESTSET

        vs = VectorStore(base_url=DEFAULT_OPENSEARCH_URL, index_name="mathai-hybrid-test", auto_index=False)
        vs.delete_index("mathai-hybrid-test")
        try:
            docs = [
                ("doc-matriks", "Determinan matriks 2x2 adalah ad - bc dan invers matriks menggunakan 1/det(A)."),
                ("doc-turunan", "Turunan fungsi f(x) = x^n adalah f'(x) = n x^(n-1) untuk nilai stasioner maksimum minimum."),
                ("doc-integral", "Integral tentu digunakan untuk menghitung luas daerah di bawah kurva fungsi."),
            ]
            for doc_id, body in docs:
                vs.index_document("mathai-hybrid-test", doc_id, body, embed_text(body), {"source": doc_id})

            bm25_hits = vs.search_bm25("determinan invers matriks", top_k=3, index_name="mathai-hybrid-test")
            self.assertGreaterEqual(len(bm25_hits), 1)
            self.assertEqual(bm25_hits[0]["_id"], "doc-matriks")

            hybrid_hits = vs.search_hybrid(
                "determinan invers matriks",
                embed_text("determinan invers matriks"),
                top_k=3,
                index_name="mathai-hybrid-test",
            )
            self.assertGreaterEqual(len(hybrid_hits), 1)
            self.assertEqual(hybrid_hits[0]["_id"], "doc-matriks")
            self.assertIn("rrf_score", hybrid_hits[0])

            # Verifikasi metrik Module 22
            self.assertTrue(is_relevant(docs[0][1], ["determinan", "invers", "matriks"]))
            self.assertAlmostEqual(hit_rate_at_k(hybrid_hits, ["determinan", "invers"], k=3), 1.0)
            self.assertAlmostEqual(reciprocal_rank(hybrid_hits, ["determinan", "invers"]), 1.0)
            self.assertGreater(precision_at_k(hybrid_hits, ["determinan", "invers"], k=3), 0.0)
            self.assertGreaterEqual(len(MATHAI_EVAL_TESTSET), 10)

            summary = evaluate_retriever(
                [{"question": "determinan invers matriks", "must_contain": ["determinan", "invers"]}],
                lambda q: vs.search_hybrid(q, embed_text(q), top_k=3, index_name="mathai-hybrid-test"),
                k=3,
            )
            self.assertEqual(summary["hit_rate@3"], 1.0)
            self.assertEqual(summary["mrr"], 1.0)
        finally:
            vs.delete_index("mathai-hybrid-test")

    def test_pr_review_security_persistence_and_cpu_guardrails(self):
        """Verifikasi seluruh blocker & suggestion review PR: user scoping, persistensi OpenSearch, no kb_snippet dup, image cleanup, ZIP stream cap."""
        import shutil
        import tempfile
        import zipfile
        from unittest import mock
        import ingest
        import rag
        import rag_store

        # 1. Blocker User Scoping saat user_id=None (dokumen privat tidak boleh bocor!)
        vs = VectorStore(base_url=DEFAULT_OPENSEARCH_URL, index_name="mathai-scope-test", auto_index=False)
        vs.delete_index("mathai-scope-test")
        try:
            pub_text = "Rumus publik Pythagoras a^2 + b^2 = c^2 untuk segitiga siku-siku."
            priv_text = "Catatan rahasia siswa 42 tentang integral parsial khusus ujian."
            vs.index_document("mathai-scope-test", "pub-1", pub_text, embed_text(pub_text), {"uploaded_by": "system"})
            vs.index_document("mathai-scope-test", "priv-42", priv_text, embed_text(priv_text), {"uploaded_by": "42"})

            anon_vec = vs.search("mathai-scope-test", embed_text("rahasia siswa 42 integral parsial"), k=5, user_id=None)
            anon_bm25 = vs.search_bm25("rahasia siswa 42 integral parsial", top_k=5, index_name="mathai-scope-test", user_id=None)
            anon_hyb = vs.search_hybrid("rahasia siswa 42 integral parsial", top_k=5, index_name="mathai-scope-test", user_id=None)
            for hits in (anon_vec, anon_bm25, anon_hyb):
                self.assertNotIn("priv-42", [h["_id"] for h in hits])

            other_hits = vs.search_bm25("rahasia siswa 42 integral parsial", top_k=5, index_name="mathai-scope-test", user_id="99")
            self.assertNotIn("priv-42", [h["_id"] for h in other_hits])

            owner_hits = vs.search_bm25("rahasia siswa 42 integral parsial", top_k=5, index_name="mathai-scope-test", user_id="42")
            self.assertIn("priv-42", [h["_id"] for h in owner_hits])
        finally:
            vs.delete_index("mathai-scope-test")

        # 2. Blocker Persistensi OpenSearchCollectionAdapter lintas restart (jika OpenSearch aktif)
        from vector_store import _is_opensearch_reachable
        if _is_opensearch_reachable(rag_store.OPENSEARCH_BASE_URL):
            test_idx = "mathai_persist_test"
            col = rag_store.OpenSearchCollectionAdapter(name=test_idx, sync_remote=True)
            try:
                col.upsert(
                    ids=["p1"],
                    documents=["Persamaan lingkaran pusat (a, b) berjari-jari r."],
                    metadatas=[{"uploaded_by": 7, "source_file": "lingkaran.md"}],
                )
                # Simulasikan restart server: kosongkan RAM cache sepenuhnya
                rag_store._GLOBAL_OPENSEARCH_RECORDS.pop((col.namespace, test_idx), None)
                rehydrated = rag_store.OpenSearchCollectionAdapter(name=test_idx, sync_remote=True)
                self.assertEqual(rehydrated.count(), 1)
                q_res = rehydrated.query(query_texts=["persamaan lingkaran"], n_results=1)
                self.assertEqual(q_res["ids"][0], ["p1"])
                rehydrated.delete(ids=["p1"])
                rag_store._GLOBAL_OPENSEARCH_RECORDS.pop((col.namespace, test_idx), None)
                after_del = rag_store.OpenSearchCollectionAdapter(name=test_idx, sync_remote=True)
                self.assertEqual(after_del.count(), 0)
            finally:
                vs.delete_index(test_idx)

        # 3. Blocker Performa CPU: tidak ada duplikasi kb_snippet di user message & env-configurable
        user_msg = rag.build_sanitized_user_message("Hitung turunan x^2", kb_snippet="KONTEN_RAG_UNIK_12345")
        self.assertNotIn("KONTEN_RAG_UNIK_12345", user_msg)
        self.assertGreaterEqual(rag.OLLAMA_TIMEOUT, 240.0)
        self.assertEqual(rag.OLLAMA_NUM_CTX, 4096)

        # 4. Suggestion: pembersihan _USER_IMAGE_STORE saat delete_user_document()
        rag._USER_IMAGE_STORE[(77, "soal_foto.png")] = "base64dummy"
        tmp_dir = tempfile.mkdtemp(prefix="mathai_img_del_")
        try:
            client = rag_store.get_opensearch_client(tmp_dir)
            rag_store.delete_user_document(77, "soal_foto.png", client=client)
            self.assertEqual(rag.get_user_image_base64(77, "soal_foto.png"), "")

            # 5. Suggestion: batas byte aktual saat streaming ZIP (anti zip-bomb)
            bomb_zip = os.path.join(tmp_dir, "big.zip")
            with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("besar.txt", "A" * 500)
            with mock.patch.object(ingest, "MAX_ZIP_UNCOMPRESSED_BYTES", 100):
                with self.assertRaises(ValueError):
                    ingest.extract_text_from_zip(bomb_zip)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
