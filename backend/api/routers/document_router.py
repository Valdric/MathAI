import os
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session
from werkzeug.utils import secure_filename

from core.database import get_db
from models.user_model import User
from services.user_service import decode_access_token, get_current_user
from rag import (
    delete_user_document,
    ingest_uploaded_document,
    list_user_documents,
    normalize_grade,
)

router = APIRouter()

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "uploads")
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".jpg", ".jpeg", ".png", ".zip"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _get_upload_user(request: Request, db: Session = Depends(get_db)) -> Optional[User]:
    """Mengembalikan User jika JWT/override tersedia; None jika form HTML Module 16 dikirim tanpa header Authorization."""
    override = request.app.dependency_overrides.get(get_current_user)
    if override is not None:
        return override()
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        return None
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Format Authorization header tidak valid")
    token = auth_header.split(" ", 1)[1].strip()
    return decode_access_token(token=token, db=db)


@router.post("/upload")
def upload_file(
    request: Request,
    file: UploadFile = File(...),
    kelas: Optional[str] = Form(None, description="Opsional: 10 / 11 / 12 / Tambahan (juga menerima 'Kelas 10', 'X')"),
    bab: Optional[str] = Form(None, description="Opsional: nama bab/topik dokumen"),
    tingkat_lanjut: Optional[bool] = Form(None, description="Opsional: true untuk Matematika Tingkat Lanjut"),
    current_user: Optional[User] = Depends(_get_upload_user),
):
    """
    [Module 16] Mengunggah dokumen/arsip/gambar (.pdf/.docx/.txt/.md/.jpg/.jpeg/.png/.zip),
    mengekstrak teks & OCR, membersihkan LaTeX, memotong secara structure-aware, lalu meng-index
    ke OpenSearch (index smartai_uploads). Dokumen hanya dapat diambil oleh pengunggahnya saat chat.
    """
    from app.rate_limit import check_rate_limit

    check_rate_limit(request, bucket="upload", max_requests=5)
    if not file.filename:
        raise HTTPException(status_code=400, detail="Nama file kosong")
    filename = secure_filename(file.filename)
    if not filename:
        raise HTTPException(status_code=400, detail="Nama file tidak valid")
    extension = os.path.splitext(filename)[1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Tipe file {extension or '(tanpa ekstensi)'} tidak didukung. Gunakan: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    kelas_value = kelas.strip() if kelas and kelas.strip() else None
    if kelas_value and normalize_grade(kelas_value) is None:
        raise HTTPException(status_code=422, detail="Nilai kelas tidak valid. Gunakan 10, 11, 12, atau Tambahan.")

    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"Ukuran file melebihi batas {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    if not content:
        raise HTTPException(status_code=400, detail="File kosong")

    if current_user is None:
        from app.main import handle_kb_upload

        return handle_kb_upload(filename, content)

    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    temp_path = os.path.join(UPLOAD_FOLDER, f"{uuid.uuid4().hex}_{filename}")
    try:
        with open(temp_path, "wb") as buffer:
            buffer.write(content)
        result = ingest_uploaded_document(
            temp_path,
            user_id=current_user.id,
            original_filename=filename,
            kelas=kelas_value,
            bab=bab,
            tingkat_lanjut=tingkat_lanjut,
        )
        return {
            "message": f"File {filename} berhasil diproses dan di-index ke OpenSearch ({result['indexed_chunks']} potongan teks).",
            "filename": filename,
            "chunks_count": result["chunks_count"],
            "indexed_to_opensearch": True,
            "indexed_chunks": result["indexed_chunks"],
            "collection": result["collection"],
            "kelas": result["kelas"],
            "bab": result["bab"],
            "tingkat_lanjut": result["tingkat_lanjut"],
            "uploaded_by": current_user.id,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memproses dokumen: {exc}")
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


@router.get("/api/documents")
def list_documents(current_user: User = Depends(get_current_user)):
    """Daftar dokumen unggahan milik pengguna yang sedang login."""
    try:
        return {"documents": list_user_documents(current_user.id)}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.delete("/api/documents/{filename}")
def delete_document(filename: str, current_user: User = Depends(get_current_user)):
    """Menghapus satu dokumen unggahan (beserta seluruh chunk-nya di OpenSearch) milik pengguna."""
    try:
        deleted = delete_user_document(current_user.id, filename)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Dokumen tidak ditemukan")
    return {"message": f"Dokumen {filename} dihapus", "deleted_chunks": deleted}
