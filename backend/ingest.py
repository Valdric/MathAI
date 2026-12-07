"""
Module 10 — Knowledge Base Ingestion & Text Extraction
MathAI (Asisten AI Matematika SMA)
Unified with rag_chunking.py (Data Engineer & Data Scientist Pipeline)
"""

import base64
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile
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
SUPPORTED_INNER_EXTENSIONS = (".pdf", ".docx", ".txt", ".md", ".jpg", ".jpeg", ".png")
SUPPORTED_DOC_EXTENSIONS = SUPPORTED_INNER_EXTENSIONS + (".zip",)
MAX_ZIP_FILES = 30
MAX_ZIP_UNCOMPRESSED_BYTES = 25 * 1024 * 1024  # 25 MB batas aman anti zip-bomb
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


def _extract_text_windows_ocr(file_path: str) -> str:
    """Fallback OCR lokal bawaan Windows (Windows.Media.Ocr.OcrEngine) tanpa dependensi eksternal."""
    if os.name != "nt":
        return ""
    abs_path = os.path.abspath(file_path)
    ps_script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
Function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
$ocrEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $ocrEngine) { exit 0 }
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:MATHAI_OCR_PATH)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Await ($ocrEngine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
($result.Lines | ForEach-Object { $_.Text }) -join "`n"
"""
    env = os.environ.copy()
    env["MATHAI_OCR_PATH"] = abs_path
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            env=env,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def extract_text_from_image(
    file_path: str,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    vision_model: Optional[str] = None,
) -> str:
    """
    Mengekstrak teks soal matematika, rumus LaTeX, tulisan tangan, grafik fungsi,
    atau informasi bangun geometri dari file gambar (.jpg, .jpeg, .png) melalui
    Ollama Vision / multimodal, Windows native OCR, atau metadata gambar.
    """
    with open(file_path, "rb") as f:
        raw_bytes = f.read()
    if not raw_bytes:
        raise ValueError("File gambar kosong.")

    b64_img = base64.b64encode(raw_bytes).decode("ascii")
    embedded_text = _extract_embedded_image_text(raw_bytes)
    fname = os.path.basename(file_path)

    vision_prompt = (
        "Kamu adalah sistem OCR & Vision Matematika. "
        "Baca gambar/screenshot ini secara teliti, lalu: "
        "(1) Tuliskan ulang seluruh teks soal, angka, atau persamaan tulisan tangan ke dalam format Markdown dan LaTeX ($...$ / $$...$$) yang akurat; "
        "(2) Jika terdapat grafik fungsi atau bangun geometri, deskripsikan seluruh titik koordinat, panjang sisi, sudut, dan informasi visualnya secara lengkap."
    )

    candidate_models = [
        m for m in [vision_model, DEFAULT_VISION_MODEL, "llava", "qwen2.5-vl", "minicpm-v", "moondream"] if m
    ]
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

    ocr_output = ""
    if not vision_output:
        ocr_output = _extract_text_windows_ocr(file_path)

    sections = [f"# Soal Visual / Gambar Matematika ({fname})"]
    if vision_output:
        sections.append(vision_output)
    if ocr_output:
        sections.append(f"## Hasil Deteksi Teks OCR dari Screenshot/Gambar\n{ocr_output}")
    if embedded_text:
        sections.append(embedded_text)
    if not vision_output and not ocr_output and not embedded_text:
        clean_title = re.sub(r"[_.\-]+", " ", os.path.splitext(fname)[0]).strip()
        sections.append(
            f"Lampiran gambar soal matematika `{fname}` (topik/label: {clean_title}). "
            "Analisis informasi visual, persamaan, grafik fungsi, atau bangun geometri pada gambar ini "
            "dan selesaikan langkah demi langkah menggunakan rumus Matematika."
        )
    return "\n\n".join(sections)


def extract_text_from_pdf(
    file_path: str,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
) -> str:
    """
    Mengekstrak teks dari PDF. Jika halaman tidak memiliki teks (PDF scan/screenshot),
    otomatis mengekstrak gambar tertanam pada halaman dan menjalankan OCR/Vision.
    """
    reader = PdfReader(file_path)
    pages: List[str] = []
    for page_idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if len(text) < 20:
            ocr_parts: List[str] = []
            try:
                images = list(page.images)
            except Exception:
                images = []
            for img_idx, img in enumerate(images, start=1):
                img_ext = os.path.splitext(getattr(img, "name", "") or "")[1].lower()
                if img_ext not in IMAGE_EXTENSIONS:
                    img_ext = ".png"
                tmp_path = None
                try:
                    with tempfile.NamedTemporaryFile(delete=False, suffix=img_ext) as tmp:
                        tmp.write(img.data)
                        tmp_path = tmp.name
                    img_text = extract_text_from_image(tmp_path, ollama_base_url=ollama_base_url)
                    # Hanya terima hasil OCR/Vision nyata, bukan stub kosong
                    if "## Hasil Deteksi Teks OCR" in img_text or "Lampiran gambar soal matematika `" not in img_text:
                        ocr_parts.append(img_text)
                except Exception:
                    pass
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        os.remove(tmp_path)
            if ocr_parts:
                combined = "\n\n".join(ocr_parts)
                text = f"{text}\n\n{combined}".strip() if text else combined
        if text:
            pages.append(text)
    return "\n\n".join(pages)


def extract_text_from_zip(
    file_path: str,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
) -> str:
    """
    Mengekstrak teks/soal matematika secara aman dari arsip .zip yang berisi file
    .pdf, .docx, .txt, .md, .jpg, .jpeg, atau .png (dengan proteksi Zip Slip & Zip Bomb).
    """
    if not zipfile.is_zipfile(file_path):
        raise ValueError("File .zip rusak atau bukan arsip ZIP yang valid.")

    sections: List[str] = []
    total_uncompressed = 0
    processed_files = 0
    tmp_dir = tempfile.mkdtemp(prefix="mathai_zip_")
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            for info in sorted(zf.infolist(), key=lambda i: i.filename):
                if info.is_dir():
                    continue
                member_name = info.filename.replace("\\", "/")
                base_name = os.path.basename(member_name)
                if not base_name or member_name.startswith("__MACOSX/") or base_name.startswith("._"):
                    continue
                # Proteksi Zip Slip (path traversal)
                normalized = os.path.normpath(member_name)
                if os.path.isabs(normalized) or normalized.startswith(".."):
                    continue

                ext = os.path.splitext(base_name)[1].lower()
                if ext not in SUPPORTED_INNER_EXTENSIONS:
                    continue

                if info.file_size > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise ValueError("Total ukuran isi arsip ZIP melebihi batas aman 25 MB.")
                processed_files += 1
                if processed_files > MAX_ZIP_FILES:
                    break

                # Batasi byte aktual saat streaming dekompresi (anti zip-bomb dengan header palsu)
                safe_target = os.path.join(tmp_dir, f"{processed_files:02d}{ext}")
                with zf.open(info, "r") as src, open(safe_target, "wb") as dst:
                    while True:
                        buf = src.read(65536)
                        if not buf:
                            break
                        total_uncompressed += len(buf)
                        if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                            raise ValueError("Total ukuran isi arsip ZIP melebihi batas aman 25 MB.")
                        dst.write(buf)

                extracted_body = ""
                try:
                    if ext == ".pdf":
                        extracted_body = extract_text_from_pdf(safe_target, ollama_base_url=ollama_base_url)
                    elif ext == ".docx":
                        doc = DocxDocument(safe_target)
                        extracted_body = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
                    elif ext in IMAGE_EXTENSIONS:
                        extracted_body = extract_text_from_image(safe_target, ollama_base_url=ollama_base_url)
                    else:
                        with open(safe_target, "r", encoding="utf-8-sig", errors="replace") as tf:
                            extracted_body = tf.read()
                except Exception:
                    extracted_body = ""

                if extracted_body and extracted_body.strip():
                    sections.append(f"## File: {member_name}\n\n{extracted_body.strip()}")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Arsip .zip tidak dapat dibaca (rusak): {exc}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if not sections:
        raise ValueError(
            "Arsip .zip tidak berisi dokumen/gambar materi yang dapat dibaca "
            "(.pdf, .docx, .txt, .md, .jpg, .png)."
        )
    return f"# Arsip ZIP ({os.path.basename(file_path)})\n\n" + "\n\n---\n\n".join(sections)


def extract_text(file_path: str) -> str:
    """
    Mengekstrak teks utuh dari file .pdf, .docx, .md, .txt, .jpg, .jpeg, .png, atau .zip.
    Sesuai spesifikasi Module 10, 14 & 16 (Setup Knowledge Base, Visual & Archive Input).
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".pdf":
        return extract_text_from_pdf(file_path)
    if ext == ".docx":
        doc = DocxDocument(file_path)
        return "\n".join(para.text for para in doc.paragraphs)
    if ext in IMAGE_EXTENSIONS:
        return extract_text_from_image(file_path)
    if ext == ".zip":
        return extract_text_from_zip(file_path)
    with open(file_path, "r", encoding="utf-8-sig") as f:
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
            if fname.lower().endswith(SUPPORTED_DOC_EXTENSIONS):
                discovered.append(os.path.join(root, fname))
    return sorted(discovered)


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> List[str]:
    """
    [Module 15] Fixed-size chunking dengan overlap.
    Menjaga delimiter LaTeX ($$...$$ dan $...$) tetap atomik bila teks mengandung rumus matematika.
    """
    if not text:
        return []
    if "$" in text:
        from rag_chunking import split_text_preserving_math

        return split_text_preserving_math(text, chunk_size=chunk_size, chunk_overlap=overlap)

    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = end - overlap
    return chunks


def chunk_markdown(text: str, chunk_size: int = 500, overlap: int = 50) -> List[str]:
    """
    [Module 15] Structure-aware chunking berdasarkan heading Markdown (#..######),
    dengan fallback ke chunk_text() untuk section yang melebihi chunk_size.
    """
    sections = re.split(r"\n(?=#{1,6} )", text)
    chunks: List[str] = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        if len(section) <= chunk_size:
            chunks.append(section)
        else:
            chunks.extend(chunk_text(section, chunk_size=chunk_size, overlap=overlap))
    return chunks


def ingest_document(
    file_path: str,
    vector_store: Any = None,
    index_name: Optional[str] = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    doc_id: Optional[str] = None,
    chunk_size: int = 500,
    overlap: int = 50,
) -> int:
    """
    [Module 14 & 15] Memproses SATU dokumen secara level-chunk:
    extract_text -> chunk_markdown/chunk_text -> embed -> index ke OpenSearch
    dengan doc_id deterministik f"{resolved_id}-{i}" (idempotent).
    Mengembalikan jumlah chunk yang ter-index dari dokumen ini.
    """
    from vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore

    target_index = index_name or (getattr(vector_store, "index_name", None) or DEFAULT_INDEX_NAME)
    store = vector_store or VectorStore(
        base_url=DEFAULT_OPENSEARCH_URL,
        index_name=target_index,
        ollama_base_url=ollama_base_url,
    )
    store.ensure_index(target_index)

    resolved_id = doc_id or os.path.basename(file_path)
    text = extract_text(file_path)
    if file_path.lower().endswith(".md"):
        chunks = chunk_markdown(text, chunk_size=chunk_size, overlap=overlap)
    else:
        chunks = chunk_text(text, chunk_size=chunk_size, overlap=overlap)

    if not chunks:
        return 0

    if len(chunks) > 1 and hasattr(store, "index_chunks"):
        chunk_items = [
            {
                "id": f"{resolved_id}-{i}",
                "text": chunk,
                "metadata": {"source": resolved_id, "chunk_index": i},
            }
            for i, chunk in enumerate(chunks)
        ]
        return store.index_chunks(chunk_items, batch_size=16, uploaded_by="system", index_name=target_index)

    for i, chunk in enumerate(chunks):
        embedding = embed_text(chunk, base_url=ollama_base_url)
        store.index_document(
            target_index,
            doc_id=f"{resolved_id}-{i}",
            text=chunk,
            embedding=embedding,
            metadata={"source": resolved_id, "chunk_index": i},
        )
    return len(chunks)


def ingest_documents(
    knowledge_base_path: str,
    vector_store: Any = None,
    index_name: Optional[str] = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
) -> int:
    """
    [Module 14 & 15] Membaca seluruh dokumen/gambar di knowledge_base_path dan mendelegasikan
    setiap file ke ingest_document() (level-chunk) tanpa duplikasi logika.
    Mengembalikan total jumlah chunk yang ter-index.
    """
    from vector_store import DEFAULT_INDEX_NAME, DEFAULT_OPENSEARCH_URL, VectorStore

    kb_path = knowledge_base_path
    if not os.path.exists(kb_path):
        fallback_kb = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge_base")
        if os.path.exists(fallback_kb):
            kb_path = fallback_kb

    target_index = index_name or (getattr(vector_store, "index_name", None) or DEFAULT_INDEX_NAME)
    store = vector_store or VectorStore(
        base_url=DEFAULT_OPENSEARCH_URL,
        index_name=target_index,
        ollama_base_url=ollama_base_url,
    )

    direct_files = [
        os.path.join(kb_path, f)
        for f in sorted(os.listdir(kb_path))
        if os.path.isfile(os.path.join(kb_path, f))
        and f.lower().endswith(SUPPORTED_DOC_EXTENSIONS)
        and f.lower() != "readme.md"
    ] if os.path.isdir(kb_path) else []

    files = discover_knowledge_base_files(kb_path)
    if not files and direct_files:
        files = direct_files

    total_chunks = 0
    for file_path in files:
        rel_path = os.path.relpath(file_path, kb_path).replace("\\", "/")
        doc_id = os.path.basename(file_path) if "/" not in rel_path else rel_path
        total_chunks += ingest_document(
            file_path,
            vector_store=store,
            index_name=target_index,
            ollama_base_url=ollama_base_url,
            doc_id=doc_id,
        )
    return total_chunks
