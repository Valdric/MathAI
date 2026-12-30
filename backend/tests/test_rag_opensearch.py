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

        self.assertEqual(RAG_TOP_K, 6)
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

    def test_module14_rag_chain_and_use_rag(self):
        """Module 14: Verifikasi ingest_document() tunggal, 3 jalur prompt (grounded/NO_CONTEXT/RAG_OFF), fallback httpx.HTTPError, multi-turn, dan use_rag."""
        import shutil
        import tempfile
        from unittest import mock
        import httpx
        from fastapi.testclient import TestClient

        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)

        import app.main as app_main
        from app.ingest import ingest_document, ingest_documents
        from app.system_prompt import (
            MATHAI_SYSTEM_PROMPT,
            MATHAI_SYSTEM_PROMPT_NO_CONTEXT,
            MATHAI_SYSTEM_PROMPT_RAG_OFF,
        )
        import rag

        tmp_kb = tempfile.mkdtemp(prefix="mathai_m14_kb_")
        test_idx = "mathai-m14-verify"
        vs = VectorStore(base_url=DEFAULT_OPENSEARCH_URL, index_name=test_idx, auto_index=False)
        vs.delete_index(test_idx)
        try:
            doc1 = os.path.join(tmp_kb, "barisan.md")
            doc2 = os.path.join(tmp_kb, "matriks.md")
            with open(doc1, "w", encoding="utf-8") as f:
                f.write("# Barisan Aritmetika\nRumus suku ke-n adalah Un = a + (n - 1)b.")
            with open(doc2, "w", encoding="utf-8") as f:
                f.write("# Matriks\nDeterminan matriks 2x2 adalah ad - bc.")

            # 1. Uji ingest_document() tunggal (idempotent, return jumlah chunk) + ingest_documents() jamak
            self.assertEqual(ingest_document(doc1, vector_store=vs, index_name=test_idx), 1)
            self.assertEqual(ingest_document(doc1, vector_store=vs, index_name=test_idx), 1)
            self.assertEqual(vs.count(test_idx), 1)
            total_docs = ingest_documents(tmp_kb, vector_store=vs, index_name=test_idx)
            self.assertEqual(total_docs, 2)
            self.assertEqual(vs.count(test_idx), 2)

            client = TestClient(app_main.app)
            captured_messages = []

            def fake_stream(msgs):
                captured_messages.append(msgs)
                yield "ok-stream"

            with (
                mock.patch.object(app_main, "vector_store", vs),
                mock.patch.object(app_main, "OPENSEARCH_INDEX", test_idx),
                mock.patch.object(app_main.ollama_client, "chat_stream", side_effect=fake_stream),
            ):
                # 2a. use_rag=True dengan hasil retrieval + multi-turn -> MATHAI_SYSTEM_PROMPT + [source] + riwayat utuh
                res_rag = client.post(
                    "/chat/stream",
                    json={
                        "messages": [
                            {"role": "user", "content": "Apa itu barisan aritmetika?"},
                            {"role": "assistant", "content": "Barisan dengan beda tetap."},
                            {"role": "user", "content": "Lalu apa rumus suku ke-n nya?"},
                        ]
                    },
                )
                self.assertEqual(res_rag.status_code, 200)
                self.assertEqual(res_rag.text, "ok-stream")
                msgs_rag = captured_messages[-1]
                self.assertTrue(msgs_rag[0]["content"].startswith(MATHAI_SYSTEM_PROMPT))
                self.assertNotIn("NO CONTEXT", msgs_rag[0]["content"])
                self.assertEqual(msgs_rag[1], {"role": "user", "content": "Apa itu barisan aritmetika?"})
                self.assertEqual(msgs_rag[2], {"role": "assistant", "content": "Barisan dengan beda tetap."})
                self.assertIn("Konteks:\n[", msgs_rag[-1]["content"])
                self.assertIn("Pertanyaan: Lalu apa rumus suku ke-n nya?", msgs_rag[-1]["content"])

                # 2b. use_rag=False -> benar-benar melewati embed_text & vector_store + pakai MATHAI_SYSTEM_PROMPT_RAG_OFF
                with (
                    mock.patch.object(app_main, "embed_text", side_effect=AssertionError("embed_text tidak boleh dipanggil saat use_rag=False")),
                    mock.patch.object(vs, "search_hybrid", side_effect=AssertionError("search_hybrid tidak boleh dipanggil saat use_rag=False")),
                ):
                    res_off = client.post(
                        "/chat/stream",
                        json={
                            "messages": [{"role": "user", "content": "Apa rumus suku ke-n barisan aritmetika?"}],
                            "use_rag": False,
                        },
                    )
                self.assertEqual(res_off.status_code, 200)
                msgs_off = captured_messages[-1]
                self.assertTrue(msgs_off[0]["content"].startswith(MATHAI_SYSTEM_PROMPT_RAG_OFF))
                self.assertEqual(msgs_off[-1]["content"], "Apa rumus suku ke-n barisan aritmetika?")

                # 2c. use_rag=True tapi httpx.HTTPError (OpenSearch tak terjangkau) -> fallback MATHAI_SYSTEM_PROMPT_NO_CONTEXT
                with mock.patch.object(vs, "search_hybrid", side_effect=httpx.ConnectError("opensearch down")):
                    res_err = client.post(
                        "/chat/stream",
                        json={"messages": [{"role": "user", "content": "Jelaskan determinan matriks"}]},
                    )
                self.assertEqual(res_err.status_code, 200)
                msgs_err = captured_messages[-1]
                self.assertTrue(msgs_err[0]["content"].startswith(MATHAI_SYSTEM_PROMPT_NO_CONTEXT))
                self.assertEqual(msgs_err[-1]["content"], "Jelaskan determinan matriks")

                # 2d. Index kosong -> fallback MATHAI_SYSTEM_PROMPT_NO_CONTEXT (bukan crash)
                vs.delete_index(test_idx)
                res_empty = client.post(
                    "/chat/stream",
                    json={"messages": [{"role": "user", "content": "Jelaskan determinan matriks"}]},
                )
                self.assertEqual(res_empty.status_code, 200)
                msgs_empty = captured_messages[-1]
                self.assertTrue(msgs_empty[0]["content"].startswith(MATHAI_SYSTEM_PROMPT_NO_CONTEXT))

            # 3. Verifikasi rag.generate_answer(use_rag=False) & fallback NO_CONTEXT pada endpoint chat utama
            captured_chat = []

            def fake_ollama_chat(msgs):
                captured_chat.append(msgs)
                return "ok-chat"

            with (
                mock.patch.object(rag, "_call_ollama_chat", side_effect=fake_ollama_chat),
                mock.patch.object(
                    rag,
                    "retrieve_relevant_curriculum_context",
                    side_effect=AssertionError("retrieve_relevant_curriculum_context tidak boleh dipanggil saat use_rag=False"),
                ),
            ):
                ans_off = rag.generate_answer(
                    query="Apa itu barisan aritmetika?",
                    system_instruction=rag.SMA_MATH_SYSTEM_PROMPT,
                    use_rag=False,
                )
            self.assertEqual(ans_off, "ok-chat")
            self.assertIn("RAG DIMATIKAN", captured_chat[-1][0]["content"])

            with (
                mock.patch.object(rag, "_call_ollama_chat", side_effect=fake_ollama_chat),
                mock.patch.object(rag, "retrieve_relevant_curriculum_context", return_value=""),
            ):
                ans_no_ctx = rag.generate_answer(
                    query="Apa itu barisan aritmetika?",
                    system_instruction=rag.SMA_MATH_SYSTEM_PROMPT,
                    use_rag=True,
                )
            self.assertEqual(ans_no_ctx, "ok-chat")
            self.assertIn("NO CONTEXT", captured_chat[-1][0]["content"])
        finally:
            vs.delete_index(test_idx)
            shutil.rmtree(tmp_kb, ignore_errors=True)

    def test_module15_chunking_and_level_chunk_ingest(self):
        """Module 15: Verifikasi chunk_text (500/50 + overlap + LaTeX-safe), chunk_markdown (heading), dan upgrade ingest_document ke level-chunk."""
        import shutil
        import tempfile

        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)

        from app.ingest import chunk_markdown, chunk_text, ingest_document, ingest_documents

        # 1. Fixed-size chunking: 1200 karakter -> 3 chunk [500, 500, 300] & teks pendek -> 1 chunk
        chunks_1200 = chunk_text("x" * 1200, chunk_size=500, overlap=50)
        self.assertEqual([len(c) for c in chunks_1200], [500, 500, 300])
        self.assertEqual([len(c) for c in chunk_text("y" * 100, chunk_size=500, overlap=50)], [100])

        # Verifikasi overlap persis 50 karakter antar chunk berurutan
        seq_text = "".join(f"{i:04d} " for i in range(250))  # 1250 karakter
        seq_chunks = chunk_text(seq_text, chunk_size=500, overlap=50)
        self.assertEqual(seq_chunks[0][-50:], seq_chunks[1][:50])

        # 2. Keamanan LaTeX atomik: $$...$$ tidak boleh terpotong di tengah rumus
        math_text = (
            ("Pembahasan integral fungsi aljabar dan trigonometri SMA. " * 10)
            + "\n\n$$\\int_{0}^{\\pi} \\left(\\sin^2(x) + \\cos^2(x) + \\frac{\\sqrt{x^2 + 1}}{x + 2}\\right) dx = \\pi$$\n\n"
            + ("Lanjutan langkah substitusi integral tentu kelas 12. " * 10)
        )
        math_chunks = chunk_text(math_text, chunk_size=350, overlap=50)
        self.assertGreater(len(math_chunks), 1)
        for ch in math_chunks:
            self.assertEqual(ch.count("$$") % 2, 0, f"LaTeX $$ terpotong pada chunk: {ch}")

        # 3. Structure-aware chunk_markdown berdasarkan heading Markdown
        md_doc = (
            "# Bab Barisan dan Deret\nPengantar barisan bilangan SMA.\n\n"
            "## 1. Barisan Aritmetika\nRumus suku ke-n: $U_n = a + (n - 1)b$.\n\n"
            "## 2. Deret Aritmetika\nRumus jumlah n suku pertama: $$S_n = \\frac{n}{2}(2a + (n - 1)b)$$.\n\n"
            "## 3. Barisan Geometri\nRumus suku ke-n: $U_n = a \\cdot r^{n-1}$."
        )
        md_chunks = chunk_markdown(md_doc, chunk_size=500, overlap=50)
        self.assertEqual(len(md_chunks), 4)
        self.assertTrue(all(c.startswith("#") for c in md_chunks))
        for ch in md_chunks:
            self.assertEqual(ch.count("$$") % 2, 0)

        # 4. Upgrade ingest_document() & ingest_documents() ke level-chunk (idempotent)
        tmp_kb = tempfile.mkdtemp(prefix="mathai_m15_kb_")
        test_idx = "mathai-m15-verify"
        vs = VectorStore(base_url=DEFAULT_OPENSEARCH_URL, index_name=test_idx, auto_index=False)
        vs.delete_index(test_idx)
        try:
            md_path = os.path.join(tmp_kb, "barisan_deret.md")
            txt_path = os.path.join(tmp_kb, "catatan_panjang.txt")
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md_doc)
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write("Catatan panjang matematika SMA. " * 40)  # > 1200 karakter -> 3 chunk

            c_md = ingest_document(md_path, vector_store=vs, index_name=test_idx)
            c_md_again = ingest_document(md_path, vector_store=vs, index_name=test_idx)
            self.assertEqual(c_md, 4)
            self.assertEqual(c_md_again, 4)
            self.assertEqual(vs.count(test_idx), 4)

            total = ingest_documents(tmp_kb, vector_store=vs, index_name=test_idx)
            self.assertEqual(total, vs.count(test_idx))
            self.assertGreater(total, 5)
        finally:
            vs.delete_index(test_idx)
            shutil.rmtree(tmp_kb, ignore_errors=True)

    def test_module16_get_upload_page_shows_form_and_documents(self):
        """Module 16 (Poin 1): GET /upload menampilkan form multipart dan daftar dokumen knowledge_base."""
        import shutil
        import tempfile
        from unittest import mock
        from fastapi.testclient import TestClient

        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        import app.main as app_main

        client = TestClient(app_main.app)
        res = client.get("/upload")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/html", res.headers.get("content-type", ""))
        self.assertIn('action="/upload"', res.text)
        self.assertIn('enctype="multipart/form-data"', res.text)
        self.assertIn('type="file"', res.text)
        self.assertIn("kelas_10/bab_01_eksponen_dan_logaritma.md", res.text)

        # Folder kosong / tidak ada tetap aman (tidak crash) dan nama file di-escape
        tmp_empty = tempfile.mkdtemp(prefix="mathai_upload_page_")
        try:
            with mock.patch.object(app_main, "KNOWLEDGE_BASE_PATH", tmp_empty):
                empty_res = client.get("/upload")
                self.assertEqual(empty_res.status_code, 200)
                self.assertIn("Belum ada dokumen di knowledge base.", empty_res.text)

            with mock.patch.object(app_main, "KNOWLEDGE_BASE_PATH", os.path.join(tmp_empty, "tidak_ada")):
                self.assertEqual(app_main.list_knowledge_base_documents(), [])

            xss_res = app_main._render_upload_page(message="ok", documents=["<script>alert(1)</script>.md"])
            self.assertNotIn("<script>alert(1)</script>", xss_res.body.decode("utf-8"))
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;.md", xss_res.body.decode("utf-8"))
        finally:
            shutil.rmtree(tmp_empty, ignore_errors=True)

    def test_module16_post_upload_html_form_indexes_and_shows_chunk_message(self):
        """Module 16 (Poin 3–5): POST /upload form HTML menyimpan file, memanggil ingest_document(), dan menampilkan pesan N chunk."""
        import httpx
        import shutil
        import tempfile
        from types import SimpleNamespace
        from unittest import mock
        from fastapi.testclient import TestClient

        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        import app.main as app_main
        import app.rate_limit as rate_limit_mod

        client = TestClient(app_main.app)
        tmp_kb = tempfile.mkdtemp(prefix="mathai_m16_post_")
        test_idx = "mathai-docs-m16-upload-test"
        vs = VectorStore(base_url=DEFAULT_OPENSEARCH_URL, index_name=test_idx)

        def _inline_enqueue(func_path, dest_path):
            self.assertEqual(func_path, "app.jobs.ingest_document_job")
            app_main.ingest_document(
                dest_path,
                vector_store=vs,
                index_name=test_idx,
                ollama_base_url=app_main.OLLAMA_BASE_URL,
            )
            return SimpleNamespace(id="test-job")

        try:
            vs.delete_index(test_idx)
            md_bytes = (
                b"# Catatan Turunan\n\n"
                b"## Aturan Pangkat\n"
                b"Turunan fungsi pangkat: $$\\frac{d}{dx}(x^n) = n x^{n-1}$$.\n"
            )
            with mock.patch.object(app_main, "KNOWLEDGE_BASE_PATH", tmp_kb), \
                 mock.patch.object(app_main, "vector_store", vs), \
                 mock.patch.object(app_main, "OPENSEARCH_INDEX", test_idx), \
                 mock.patch.object(rate_limit_mod, "check_rate_limit"), \
                 mock.patch.object(app_main.ingest_queue, "enqueue", side_effect=_inline_enqueue):
                res = client.post(
                    "/upload",
                    files={"file": ("catatan-turunan.md", md_bytes, "text/markdown")},
                )
                self.assertEqual(res.status_code, 200, res.text)
                self.assertIn("text/html", res.headers.get("content-type", ""))
                self.assertEqual(res.headers.get("cache-control"), "no-store")
                self.assertIn("sedang diproses di background (job test-job)", res.text)
                self.assertIn("Dokumen di Knowledge Base (1)", res.text)
                self.assertIn('<span class="doc-name">catatan-turunan.md</span>', res.text)
                self.assertIn('action="/upload/delete"', res.text)
                self.assertTrue(os.path.exists(os.path.join(tmp_kb, "catatan-turunan.md")))
                self.assertGreaterEqual(vs.count(test_idx), 1)

                # Upload dokumen kedua -> langsung bertambah jadi (2) tanpa refresh kedua
                res2 = client.post(
                    "/upload",
                    files={"file": ("catatan-integral.md", b"# Integral\nIntegral adalah antiturunan.", "text/markdown")},
                )
                self.assertEqual(res2.status_code, 200, res2.text)
                self.assertIn("Dokumen di Knowledge Base (2)", res2.text)
                self.assertIn('<span class="doc-name">catatan-turunan.md</span>', res2.text)
                self.assertIn('<span class="doc-name">catatan-integral.md</span>', res2.text)

                # Upload ulang file yang sama (versi lebih pendek) -> alert pembaruan, jumlah dokumen tetap (2), & stale chunk lama terhapus
                long_bytes = b"# Turunan Panjang\n\n" + (b"Aturan pangkat turunan fungsi aljabar kelas 12. " * 40)
                client.post(
                    "/upload",
                    files={"file": ("catatan-turunan.md", long_bytes, "text/markdown")},
                )
                count_before_shrink = vs.count(test_idx)
                res_update = client.post(
                    "/upload",
                    files={"file": ("catatan-turunan.md", md_bytes, "text/markdown")},
                )
                self.assertEqual(res_update.status_code, 200, res_update.text)
                self.assertIn('class="notice-update"', res_update.text)
                self.assertIn("sedang diproses ulang di background (job test-job)", res_update.text)
                self.assertIn("Dokumen di Knowledge Base (2)", res_update.text)
                self.assertLess(vs.count(test_idx), count_before_shrink)

                # Hapus file KB dari halaman /upload -> file & indeks terhapus, jumlah turun jadi (1)
                del_res = client.post("/upload/delete", data={"filename": "catatan-integral.md"})
                self.assertEqual(del_res.status_code, 200, del_res.text)
                self.assertIn('class="notice-delete"', del_res.text)
                self.assertIn("berhasil dihapus dari Knowledge Base", del_res.text)
                self.assertIn("Dokumen di Knowledge Base (1)", del_res.text)
                self.assertFalse(os.path.exists(os.path.join(tmp_kb, "catatan-integral.md")))
                # File kurikulum resmi (403) & path traversal / file katalog sistem (400) ditolak
                self.assertEqual(client.post("/upload/delete", data={"filename": "kelas_10/bab_01_eksponen_dan_logaritma.md"}).status_code, 403)
                self.assertEqual(client.post("/upload/delete", data={"filename": "../secret.md"}).status_code, 400)
                self.assertEqual(client.post("/upload/delete", data={"filename": "sma_m4thlab_curriculum.md"}).status_code, 400)

                # Poin 5: Dokumen baru langsung ditemukan & disuntikkan ke /chat/stream tanpa restart
                captured_messages = []

                def _fake_stream(msgs):
                    captured_messages.extend(msgs)
                    yield "Turunan fungsi pangkat adalah n x^(n-1)."

                with mock.patch.object(app_main.ollama_client, "chat_stream", side_effect=_fake_stream):
                    stream_res = client.post(
                        "/chat/stream",
                        json={"messages": [{"role": "user", "content": "Bagaimana rumus aturan pangkat turunan?"}]},
                    )
                    self.assertEqual(stream_res.status_code, 200, stream_res.text)
                    self.assertIn("n x^(n-1)", stream_res.text)
                    self.assertTrue(captured_messages)
                    last_user_content = captured_messages[-1]["content"]
                    self.assertIn("catatan-turunan.md", last_user_content)
                    self.assertIn("Turunan fungsi pangkat", last_user_content)

                # Poin 6: Validasi /chat/stream lama (messages kosong -> 400) tetap berfungsi
                empty_stream = client.post("/chat/stream", json={"messages": []})
                self.assertEqual(empty_stream.status_code, 400)

                # Fallback ramah saat Redis queue unreachable
                with mock.patch.object(app_main.ingest_queue, "enqueue", side_effect=httpx.ConnectError("offline")):
                    fb = client.post(
                        "/upload",
                        files={"file": ("offline-doc.md", b"# Offline\nIsi dokumen.", "text/markdown")},
                    )
                    self.assertEqual(fb.status_code, 200)
                    self.assertIn("Redis sedang tidak terjangkau", fb.text)
                    self.assertIn('<span class="doc-name">offline-doc.md</span>', fb.text)

            # Header Authorization tidak valid tetap ditolak 401
            with mock.patch.object(rate_limit_mod, "check_rate_limit"):
                bad_auth = client.post(
                    "/upload",
                    headers={"Authorization": "Bearer invalid-token"},
                    files={"file": ("x.md", b"# X", "text/markdown")},
                )
            self.assertEqual(bad_auth.status_code, 401)
        finally:
            vs.delete_index(test_idx)
            shutil.rmtree(tmp_kb, ignore_errors=True)

    def test_module18_19_switch_validation_skip_embed_and_rrf_rank_comparison(self):
        """
        [Module 18 & 19 — Data Scientist]
        Verifikasi lengkap switch search_method (BM25, Vector, Hybrid RRF):
          1. HTTP 422 pada search_method tidak valid di /chat/stream & MessageCreate.
          2. Mode 'bm25' TIDAK memanggil embed_text() pada /chat/stream maupun collection.query() pada rag_store.
          3. use_rag=False melewati retrieval sepenuhnya untuk semua nilai search_method.
          4. Mode 'hybrid' (default) memanggil search_hybrid(..., top_k=RAG_HYBRID_TOP_K) dengan _id & rrf_score.
          5. Helper VectorStore.find_chunk_rank() membandingkan peringkat Vector vs BM25 vs Hybrid RRF.
        """
        from unittest import mock
        from fastapi.testclient import TestClient
        from pydantic import ValidationError

        repo_root = os.path.dirname(BASE_DIR)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        import app.main as app_main
        from rag_store import get_opensearch_client, query_knowledge_opensearch
        from schemas.chat_schema import MessageCreate

        client = TestClient(app_main.app)

        # 1. Validasi Literal -> HTTP 422 pada nilai search_method ilegal
        invalid_res = client.post(
            "/chat/stream",
            json={
                "messages": [{"role": "user", "content": "Apa rumus turunan?"}],
                "search_method": "salah-ketik",
            },
        )
        self.assertEqual(invalid_res.status_code, 422)
        with self.assertRaises(ValidationError):
            MessageCreate(question="Apa rumus turunan?", search_method="invalid")
        self.assertEqual(MessageCreate(question="Turunan?").search_method, "hybrid")
        self.assertEqual(MessageCreate(question="Turunan?", search_method="bm25").search_method, "bm25")

        # 2. Backend rag_store: mode bm25 tidak memanggil vector query, mode vector berjalan murni
        tmp_store = os.path.join(BASE_DIR, ".tmp_m18_19_store")
        adapter_client = get_opensearch_client(tmp_store)
        try:
            col = adapter_client.get_or_create_collection("test_m18_19_col")
            col.upsert(
                ids=["c-horner", "c-log"],
                documents=[
                    "Skema Horner digunakan untuk membagi polinomial suku banyak dan mencari sisa pembagian.",
                    "Sifat perubahan basis logaritma log_a b = ln b / ln a pada Matematika Kelas 10.",
                ],
                metadatas=[
                    {"kelas": "11", "bab": "Polinomial", "origin": "curriculum"},
                    {"kelas": "10", "bab": "Logaritma", "origin": "curriculum"},
                ],
            )
            with mock.patch.object(col, "query", side_effect=AssertionError("BM25 dilarang memanggil vector query")):
                bm25_hits = query_knowledge_opensearch(
                    "skema horner polinomial",
                    n_results=2,
                    collection=col,
                    search_method="bm25",
                )
            self.assertTrue(bm25_hits)
            self.assertEqual(bm25_hits[0]["id"], "c-horner")

            vec_hits = query_knowledge_opensearch(
                "perubahan basis logaritma",
                n_results=2,
                collection=col,
                search_method="vector",
            )
            self.assertTrue(vec_hits)
            self.assertEqual(vec_hits[0]["id"], "c-log")
        finally:
            adapter_client.delete_collection("test_m18_19_col")

        # 3. /chat/stream: bm25 skip embed_text(), use_rag=False skip retrieval, hybrid default pakai top_k=RAG_HYBRID_TOP_K
        test_idx = "mathai-m18-19-verify"
        vs = VectorStore(base_url=DEFAULT_OPENSEARCH_URL, index_name=test_idx, auto_index=False)
        vs.delete_index(test_idx)
        try:
            docs = [
                ("polinomial-0", "Skema Horner membagi polinomial suku banyak secara cepat untuk mencari sisa.", {"source": "polinomial.md"}),
                ("logaritma-0", "Sifat perubahan basis logaritma log_a b = ln b / ln a.", {"source": "logaritma.md"}),
                ("turunan-0", "Aturan rantai turunan fungsi komposisi dy/dx = dy/du * du/dx.", {"source": "turunan.md"}),
                ("integral-0", "Integral substitusi dipakai menghitung antiturunan dan luas daerah kurva.", {"source": "integral.md"}),
            ]
            for doc_id, text, meta in docs:
                vs.index_document(test_idx, doc_id, text, embed_text(text), meta)

            captured_prompts = []

            def _fake_stream(msgs):
                captured_prompts.append(msgs)
                yield "ok-m18-19"

            with mock.patch.object(app_main, "vector_store", vs), \
                 mock.patch.object(app_main, "OPENSEARCH_INDEX", test_idx), \
                 mock.patch.object(app_main.ollama_client, "chat_stream", side_effect=_fake_stream):
                # 3a. search_method="bm25" dilarang memanggil embed_text()
                with mock.patch.object(app_main, "embed_text", side_effect=AssertionError("BM25 tidak boleh memanggil embed_text")):
                    res_bm25 = client.post(
                        "/chat/stream",
                        json={
                            "messages": [{"role": "user", "content": "Bagaimana cara memakai skema Horner pada polinomial?"}],
                            "search_method": "bm25",
                            "use_reranking": False,
                        },
                    )
                self.assertEqual(res_bm25.status_code, 200)
                self.assertIn("polinomial.md", captured_prompts[-1][-1]["content"])

                # 3b. use_rag=False dengan search_method="bm25" tetap melewati retrieval sepenuhnya
                with mock.patch.object(vs, "search_bm25", side_effect=AssertionError("use_rag=False dilarang retrieval")):
                    res_off = client.post(
                        "/chat/stream",
                        json={
                            "messages": [{"role": "user", "content": "Apa itu skema Horner?"}],
                            "use_rag": False,
                            "search_method": "bm25",
                        },
                    )
                self.assertEqual(res_off.status_code, 200)

                # 3c. Default (tanpa search_method, rerank OFF) -> hybrid RRF dengan top_k=RAG_HYBRID_TOP_K (default 3)
                with mock.patch.object(vs, "search_hybrid", wraps=vs.search_hybrid) as spy_hybrid:
                    res_hybrid = client.post(
                        "/chat/stream",
                        json={
                            "messages": [{"role": "user", "content": "Jelaskan aturan rantai turunan fungsi komposisi"}],
                            "use_reranking": False,
                        },
                    )
                self.assertEqual(res_hybrid.status_code, 200)
                self.assertEqual(spy_hybrid.call_count, 1)
                self.assertEqual(spy_hybrid.call_args.kwargs.get("top_k"), app_main.RAG_HYBRID_TOP_K)
                self.assertIn("turunan.md", captured_prompts[-1][-1]["content"])

            # 4. Module 19 Bagian 4: find_chunk_rank() (cari_posisi) & rrf_k tuning (20/60/100)
            ranks = vs.find_chunk_rank("skema horner sisa pembagian polinomial", "Skema Horner", max_k=10, index_name=test_idx)
            self.assertEqual(set(ranks.keys()), {"vector", "bm25", "hybrid"})
            self.assertEqual(ranks["bm25"], 0)
            self.assertEqual(ranks["hybrid"], 0)
            for rk in (20, 60, 100):
                h_res = vs.search_hybrid("skema horner polinomial", embed_text("skema horner polinomial"), top_k=3, rrf_k=rk, index_name=test_idx)
                self.assertTrue(h_res)
                self.assertIn("_id", h_res[0])
                self.assertIn("rrf_score", h_res[0])
                self.assertEqual(h_res[0]["_id"], "polinomial-0")
        finally:
            vs.delete_index(test_idx)


if __name__ == "__main__":
    unittest.main(verbosity=2)
