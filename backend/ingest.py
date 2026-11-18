"""
Module 10 — Knowledge Base Ingestion & Text Extraction
MathAI (Asisten AI Matematika SMA)
Unified with rag_chunking.py (Data Engineer & Data Scientist Pipeline)
"""

import base64
import os
import re
import struct
from typing import List, Dict, Any, Optional, Tuple
import httpx
from pypdf import PdfReader
from docx import Document as DocxDocument

from embeddings import embed_text, DEFAULT_OLLAMA_BASE_URL
from rag_chunking import (
    chunk_markdown_with_metadata,
    clean_and_normalize_latex,
    extract_frontmatter,
)

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
DEFAULT_VISION_MODEL = os.environ.get("OLLAMA_VISION_MODEL", "llama3.2-vision")


def encode_image_base64(file_path: str) -> str:
    """Membaca file gambar (.jpg/.jpeg/.png) dan mengubahnya menjadi string base64."""
    with open(file_path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def _extract_embedded_image_text(raw_bytes: bytes) -> str:
    """Mengekstrak metadata teks/rumus yang tertanam pada chunk PNG tEXt atau komentar JPEG COM/EXIF."""
    extracted: List[str] = []
    # 1. PNG tEXt chunks
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        pos = 8
        while pos + 8 <= len(raw_bytes):
            length = struct.unpack(">I", raw_bytes[pos : pos + 4])[0]
            chunk_type = raw_bytes[pos + 4 : pos + 8]
            chunk_data = raw_bytes[pos + 8 : pos + 8 + length]
            if chunk_type == b"tEXt":
                parts = chunk_data.split(b"\x00", 1)
                text_val = parts[-1].decode("utf-8", errors="ignore").strip()
                if text_val:
                    extracted.append(text_val)
            pos += 12 + length
    # 2. JPEG COM marker (0xFFFE)
    elif raw_bytes.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 4 <= len(raw_bytes):
            if raw_bytes[pos] != 0xFF:
                break
            marker = raw_bytes[pos + 1]
            if marker in (0xD9, 0xDA):
                break
            seg_len = struct.unpack(">H", raw_bytes[pos + 2 : pos + 4])[0]
            if marker == 0xFE:
                comment = raw_bytes[pos + 4 : pos + 2 + seg_len].decode("utf-8", errors="ignore").strip()
                if comment:
                    extracted.append(comment)
            pos += 2 + seg_len
    return "\n".join(extracted).strip()


def extract_text_from_image(
    file_path: str,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    vision_model: Optional[str] = None,
) -> str:
    """
    Mengekstrak teks soal matematika, rumus LaTeX, tulisan tangan, grafik fungsi,
    atau informasi bangun geometri dari file gambar (.jpg, .jpeg, .png) melalui
    Ollama Vision / multimodal atau metadata OCR gambar.
    """
    with open(file_path, "rb") as f:
        raw_bytes = f.read()
    if not raw_bytes:
        raise ValueError("File gambar kosong.")

    b64_img = base64.b64encode(raw_bytes).decode("ascii")
    embedded_text = _extract_embedded_image_text(raw_bytes)
    fname = os.path.basename(file_path)

    vision_prompt = (
        "Kamu adalah sistem OCR & Vision Matematika SMA. "
        "Baca gambar ini secara teliti, lalu: "
        "(1) Tuliskan ulang seluruh teks soal, angka, atau persamaan tulisan tangan ke dalam format Markdown dan LaTeX ($...$ / $$...$$) yang akurat; "
        "(2) Jika terdapat grafik fungsi atau bangun geometri, deskripsikan seluruh titik koordinat, panjang sisi, sudut, dan informasi visualnya secara lengkap."
    )

    candidate_models = [m for m in [vision_model, DEFAULT_VISION_MODEL, "llava", "qwen2.5-vl"] if m]
    vision_output = ""
    try:
        with httpx.Client(timeout=15.0) as client:
            tags_res = client.get(f"{ollama_base_url.rstrip('/')}/api/tags", timeout=1.5)
            installed = []
            if tags_res.status_code == 200:
                installed = [m.get("name", "") for m in tags_res.json().get("models", [])]

            active_vision = [
                cm for cm in candidate_models
                if any(cm in inst for inst in installed)
            ]
            for v_model in active_vision:
                res = client.post(
                    f"{ollama_base_url.rstrip('/')}/api/chat",
                    json={
                        "model": v_model,
                        "messages": [
                            {
                                "role": "user",
                                "content": vision_prompt,
                                "images": [b64_img],
                            }
                        ],
                        "stream": False,
                        "options": {"temperature": 0.1},
                    },
                    timeout=30.0,
                )
                if res.status_code == 200:
                    vision_output = (res.json().get("message", {}).get("content") or "").strip()
                    if vision_output:
                        break
    except Exception:
        pass

    sections = [f"# Soal Visual / Gambar Matematika ({fname})"]
    if vision_output:
        sections.append(vision_output)
    if embedded_text:
        sections.append(embedded_text)
    if not vision_output and not embedded_text:
        clean_title = re.sub(r"[_.\-]+", " ", os.path.splitext(fname)[0]).strip()
        sections.append(
            f"Lampiran gambar soal matematika `{fname}` (topik/label: {clean_title}). "
            "Analisis informasi visual, persamaan, grafik fungsi, atau bangun geometri pada gambar ini "
            "dan selesaikan langkah demi langkah menggunakan rumus Matematika SMA."
        )
    return "\n\n".join(sections)


def extract_text(file_path: str) -> str:
    """
    Mengekstrak teks utuh dari file .pdf, .docx, .md, .txt, .jpg, .jpeg, atau .png.
    Sesuai spesifikasi Module 10 & 14 (Setup Knowledge Base & Visual Input).
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".pdf":
        reader = PdfReader(file_path)
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if ext == ".docx":
        doc = DocxDocument(file_path)
        return "\n".join(para.text for para in doc.paragraphs)
    if ext in IMAGE_EXTENSIONS:
        return extract_text_from_image(file_path)
    with open(file_path, "r", encoding="utf-8") as f:
        return f.read()


def parse_markdown_frontmatter(text: str, rel_path: str = "") -> Tuple[Dict[str, str], str]:
    """
    Mengekstrak YAML frontmatter dari dokumen Markdown (judul, kelas, fase, bab, mapel, kurikulum)
    menggunakan parser kanonik rag_chunking.extract_frontmatter.
    """
    raw_fm, body = extract_frontmatter(text)
    metadata: Dict[str, str] = {
        "source": rel_path.replace("\\", "/"),
        "source_file": rel_path.replace("\\", "/"),
        "judul": str(raw_fm.get("judul", "")),
        "kelas": str(raw_fm.get("kelas", "")),
        "fase": str(raw_fm.get("fase", "")),
        "bab": str(raw_fm.get("bab", "")),
        "mapel": str(raw_fm.get("mapel", "Matematika SMA")),
    }

    norm_path = rel_path.replace("\\", "/").lower()
    if not metadata["kelas"]:
        if "kelas_10" in norm_path:
            metadata["kelas"] = "10"
        elif "kelas_11" in norm_path:
            metadata["kelas"] = "11"
        elif "kelas_12" in norm_path:
            metadata["kelas"] = "12"
        elif "tambahan" in norm_path:
            metadata["kelas"] = "Tambahan"

    for key in ("kurikulum", "sumber"):
        if key in raw_fm:
            metadata[key] = str(raw_fm[key])

    return metadata, clean_and_normalize_latex(body)


def split_markdown_into_chunks(
    text: str,
    rel_path: str = "",
    chunk_size: int = 900,
    chunk_overlap: int = 150,
) -> List[Dict[str, Any]]:
    """
    Memecah dokumen Markdown di knowledge_base menjadi potongan teks (chunks)
    menggunakan structure-aware chunker kanonik (rag_chunking.chunk_markdown_with_metadata)
    yang menjamin rumus LaTeX ($$...$$ dan $...$) tidak pernah terpotong di tengah formula.
    """
    norm_rel = rel_path.replace("\\", "/") or "document.md"
    raw_chunks = chunk_markdown_with_metadata(
        raw_text=text,
        source_name=norm_rel,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        breadcrumb_in_text=True,
    )
    results: List[Dict[str, Any]] = []
    for idx, ch in enumerate(raw_chunks):
        meta = dict(ch["metadata"])
        meta["source"] = norm_rel
        meta["source_file"] = norm_rel
        meta["chunk_index"] = idx
        results.append(
            {
                "id": f"{norm_rel}::chunk_{idx}",
                "text": ch["text"],
                "metadata": meta,
            }
        )
    return results


def discover_knowledge_base_files(kb_root: str) -> List[str]:
    """
    Menemukan seluruh file dokumen (.md, .txt, .pdf, .docx, .jpg, .jpeg, .png) di dalam folder knowledge_base
    (termasuk subfolder kelas_10, kelas_11, kelas_12, tambahan).
    """
    if not os.path.exists(kb_root):
        return []

    discovered: List[str] = []
    for root, _, files in os.walk(kb_root):
        for fname in sorted(files):
            if fname.lower() in ("readme.md", "sma_m4thlab_curriculum.md"):
                continue
            if fname.lower().endswith((".md", ".txt", ".pdf", ".docx", ".jpg", ".jpeg", ".png")):
                discovered.append(os.path.join(root, fname))
    return sorted(discovered)


def ingest_documents(
    knowledge_base_path: str,
    vector_store: Any,
    index_name: str = "mathai-docs",
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
) -> int:
    """
    [Module 14] Membaca seluruh dokumen/gambar di knowledge_base_path, meng-embed dengan nomic-embed-text,
    dan menyimpannya ke VectorStore (OpenSearch) menggunakan doc_id=filename agar idempotent
    (overwrite di tempat tanpa menduplikasi dokumen saat dijalankan berulang kali).
    """
    kb_path = knowledge_base_path
    if not os.path.exists(kb_path):
        fallback_kb = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge_base")
        if os.path.exists(fallback_kb):
            kb_path = fallback_kb

    vector_store.ensure_index(index_name)

    direct_files = [
        os.path.join(kb_path, f)
        for f in sorted(os.listdir(kb_path))
        if os.path.isfile(os.path.join(kb_path, f))
        and f.lower().endswith((".md", ".txt", ".pdf", ".docx", ".jpg", ".jpeg", ".png"))
        and f.lower() != "readme.md"
    ] if os.path.isdir(kb_path) else []

    files = discover_knowledge_base_files(kb_path)
    if not files and direct_files:
        files = direct_files

    count = 0
    for file_path in files:
        rel_path = os.path.relpath(file_path, kb_path).replace("\\", "/")
        doc_id = os.path.basename(file_path) if "/" not in rel_path else rel_path
        text = extract_text(file_path)
        embedding = embed_text(text, base_url=ollama_base_url)
        vector_store.index_document(
            index_name,
            doc_id=doc_id,
            text=text,
            embedding=embedding,
            metadata={"source": doc_id},
        )
        count += 1
    return count
