import os
import tempfile
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session
from werkzeug.utils import secure_filename

from core.database import get_db
from models.user_model import User
from services.user_service import get_current_user, decode_access_token
from rag import (
    get_knowledge_stats,
    list_curriculum_topics,
    normalize_grade,
    process_document,
    query_knowledge_opensearch,
)
import rag_store

router = APIRouter(prefix="/api/knowledge")

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".jpg", ".jpeg", ".png", ".zip"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def get_optional_user(
    request: Request,
    db: Session = Depends(get_db),
) -> Optional[User]:
    """Mengambil user jika token dikirim atau dependency di-override (test), atau None jika diakses publik via Swagger/Browser."""
    override = request.app.dependency_overrides.get(get_current_user)
    if override is not None:
        return override()
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        try:
            return decode_access_token(token=token, db=db)
        except HTTPException:
            return None
    return None


@router.get("/search")
def search_knowledge(
    q: str = Query(..., min_length=2, description="Pertanyaan / kata kunci"),
    grade: Optional[str] = Query(None, description="10 / 11 / 12 / Tambahan atau 'Kelas 10'"),
    k: int = Query(3, ge=1, le=10),
    strict_grade: bool = Query(False, description="True = hanya kelas tersebut"),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """
    Pencarian semantik pada OpenSearch (kurikulum + dokumen unggahan milik pengguna).
    Berguna untuk debugging retrieval oleh ML Engineer / Data Scientist dan sumber data UI.
    `distance` makin kecil = makin mirip.
    """
    if grade and normalize_grade(grade) is None:
        raise HTTPException(status_code=422, detail="Nilai grade tidak valid. Gunakan 10, 11, 12, atau Tambahan.")
    user_id = current_user.id if current_user is not None else None
    hits = query_knowledge_opensearch(
        q, grade=grade, n_results=k, user_id=user_id, strict_grade=strict_grade
    )
    return {
        "query": q,
        "grade": normalize_grade(grade),
        "count": len(hits),
        "results": [
            {
                "text": h["text"],
                "distance": round(h["distance"], 4),
                "matched_grade": h.get("matched_grade", True),
                "metadata": h["metadata"],
            }
            for h in hits
        ],
    }


@router.get("/topics")
def knowledge_topics(current_user: Optional[User] = Depends(get_optional_user)):
    """Daftar bab per kelas yang benar-benar ada di index (untuk sinkronisasi pilihan topik di UI)."""
    return {"topics": list_curriculum_topics()}


@router.get("/stats")
def knowledge_stats(current_user: Optional[User] = Depends(get_optional_user)):
    """Status index (idle/indexing/ready/error), jumlah chunk, distribusi per kelas, dan manifest."""
    return get_knowledge_stats()


@router.delete("/reset")
def reset_knowledge_database(current_user: User = Depends(get_current_user)):
    """Mereset / menghapus index OpenSearch smartai_knowledge (wajib JWT)."""
    client = rag_store.get_opensearch_client()
    count = 0
    try:
        col = client.get_collection(rag_store.KNOWLEDGE_COLLECTION_NAME)
        count = col.count()
        client.delete_collection(rag_store.KNOWLEDGE_COLLECTION_NAME)
        rag_store._COLLECTION_TEXT_CACHE.clear()
    except Exception:
        pass

    manifest = rag_store._read_manifest(rag_store.OPENSEARCH_CACHE_DIR)
    manifest.pop(rag_store.KNOWLEDGE_COLLECTION_NAME, None)
    rag_store._write_manifest(manifest, rag_store.OPENSEARCH_CACHE_DIR)

    return {
        "status": "success",
        "message": "Index OpenSearch smartai_knowledge berhasil dihapus/direset.",
        "deleted_chunks": count,
    }


@router.delete("/{filename}")
def delete_knowledge_file(
    filename: str,
    current_user: User = Depends(get_current_user),
):
    """Menghapus vektor dokumen materi dari OpenSearch serta file fisiknya di knowledge_base (wajib JWT)."""
    if not filename or filename in {".", ".."} or "\\" in filename:
        raise HTTPException(status_code=400, detail="Nama file tidak valid")
    kb_dir = os.path.abspath(rag_store.KNOWLEDGE_BASE_DIR)
    target_path = os.path.abspath(os.path.join(kb_dir, filename))
    try:
        inside_kb = os.path.commonpath([kb_dir, target_path]) == kb_dir and target_path != kb_dir
    except ValueError:
        inside_kb = False
    if not inside_kb:
        raise HTTPException(status_code=400, detail="Nama file tidak valid")

    client = rag_store.get_opensearch_client()
    deleted_count = 0
    try:
        col = client.get_collection(rag_store.KNOWLEDGE_COLLECTION_NAME)
        res = col.get(where={"$or": [{"source_file": filename}, {"source": filename}]})
        ids = res.get("ids", [])
        if ids:
            col.delete(ids=ids)
            deleted_count = len(ids)
            rag_store._COLLECTION_TEXT_CACHE.clear()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal menghapus vektor materi: {exc}")

    if deleted_count == 0:
        raise HTTPException(status_code=404, detail="Dokumen materi tidak ditemukan")

    manifest = rag_store._read_manifest(rag_store.OPENSEARCH_CACHE_DIR)
    manifest.pop(rag_store.KNOWLEDGE_COLLECTION_NAME, None)
    rag_store._write_manifest(manifest, rag_store.OPENSEARCH_CACHE_DIR)

    file_deleted = False
    if os.path.isfile(target_path):
        try:
            os.remove(target_path)
            file_deleted = True
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Vektor terhapus, namun gagal menghapus file fisik: {exc}")

    return {
        "status": "success",
        "message": (
            f"Vektor OpenSearch dan file fisik {filename} berhasil dihapus."
            if file_deleted
            else f"Vektor dari file {filename} berhasil dihapus dari OpenSearch."
        ),
        "deleted_chunks": deleted_count,
        "file_deleted": file_deleted,
    }


@router.post("/upload")
def upload_knowledge_document(
    file: UploadFile = File(..., description="Pilih file dokumen/arsip/gambar materi (.md / .txt / .docx / .pdf / .jpg / .png / .zip)"),
    kelas: Optional[str] = Form(None, description="Opsional: 10 / 11 / 12 / Tambahan"),
    bab: Optional[str] = Form(None, description="Opsional: Nama topik atau bab"),
    tingkat_lanjut: Optional[bool] = Form(False, description="Centang true jika Matematika Tingkat Lanjut"),
    current_user: User = Depends(get_current_user),
):
    """
    Menyimpan dokumen materi ke knowledge_base dan mengindeksnya ke OpenSearch (wajib JWT, maks 10 MB).
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Nama file kosong")
    filename = secure_filename(file.filename)
    if not filename:
        raise HTTPException(status_code=400, detail="Nama file tidak valid")

    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Tipe file {ext or '(tanpa ekstensi)'} tidak didukung. Gunakan: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    kelas_value = kelas.strip() if kelas and kelas.strip() else None
    if kelas_value and normalize_grade(kelas_value) is None:
        raise HTTPException(status_code=422, detail="Nilai kelas tidak valid. Gunakan 10, 11, 12, atau Tambahan.")

    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"Ukuran file melebihi batas {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    if not content:
        raise HTTPException(status_code=400, detail="File yang diunggah kosong")

    override = {
        "kelas": normalize_grade(kelas_value) if kelas_value else None,
        "judul": bab.strip() if bab and bab.strip() else os.path.splitext(filename)[0].replace("_", " ").title(),
        "tingkat_lanjut": tingkat_lanjut,
    }

    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(content)
            temp_path = tmp.name

        chunks = process_document(temp_path, override_metadata=override, source_name=filename)
        if not chunks:
            raise HTTPException(status_code=400, detail="Tidak ada teks materi yang dapat diekstrak dari file ini.")

        client = rag_store.get_opensearch_client()
        col = rag_store.get_knowledge_collection(client)

        try:
            existing = col.get(where={"$or": [{"source_file": filename}, {"source": filename}]})
            if existing.get("ids"):
                col.delete(ids=existing["ids"])
        except Exception:
            pass

        prefix = filename.replace("\\", "/").replace("/", "_").replace(".", "_")
        ids = [f"{prefix}_{i:05d}" for i in range(len(chunks))]
        docs = [c["text"] for c in chunks]
        metas = []
        for i, c in enumerate(chunks):
            m = dict(c["metadata"])
            m.setdefault("source_file", filename)
            m.setdefault("source", filename)
            m.setdefault("chunk_index", i)
            m.setdefault("origin", "curriculum")
            metas.append(m)

        col.upsert(ids=ids, documents=docs, metadatas=metas)
        rag_store._COLLECTION_TEXT_CACHE.clear()

        os.makedirs(rag_store.KNOWLEDGE_BASE_DIR, exist_ok=True)
        target_path = os.path.join(rag_store.KNOWLEDGE_BASE_DIR, filename)
        with open(target_path, "wb") as f:
            f.write(content)
        # Sinkronkan juga 1 file ini ke index /chat/stream (mathai-docs) tanpa restart
        try:
            import app.main as app_main

            app_main.ingest_document(
                target_path,
                vector_store=app_main.vector_store,
                index_name=app_main.OPENSEARCH_INDEX,
                ollama_base_url=app_main.OLLAMA_BASE_URL,
            )
        except Exception:
            pass
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memproses dan mengindeks dokumen: {exc}")
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

    return {
        "status": "success",
        "message": f"Dokumen '{filename}' berhasil diunggah dan di-index ({len(chunks)} chunk) ke OpenSearch.",
        "filename": filename,
        "saved_path": f"backend/knowledge_base/{filename}",
        "indexed_chunks": len(chunks),
        "total_knowledge_chunks": col.count(),
    }
