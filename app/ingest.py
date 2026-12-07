"""
Module 14 & 15 — Simpan Dokumen & Gambar Soal Matematika ke OpenSearch (chunking + ingest_document + ingest_documents)
MathAI (Platform AI Tutor & Problem Solver Matematika SMA Kelas 10–12)
"""

import os
import sys

BACKEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from ingest import (  # noqa: E402, F401
    IMAGE_EXTENSIONS,
    SUPPORTED_DOC_EXTENSIONS,
    chunk_markdown,
    chunk_text,
    discover_knowledge_base_files,
    encode_image_base64,
    extract_text,
    extract_text_from_image,
    extract_text_from_pdf,
    extract_text_from_zip,
    ingest_document,
    ingest_documents,
    parse_markdown_frontmatter,
    split_markdown_into_chunks,
)

__all__ = [
    "IMAGE_EXTENSIONS",
    "SUPPORTED_DOC_EXTENSIONS",
    "chunk_markdown",
    "chunk_text",
    "discover_knowledge_base_files",
    "encode_image_base64",
    "extract_text",
    "extract_text_from_image",
    "extract_text_from_pdf",
    "extract_text_from_zip",
    "ingest_document",
    "ingest_documents",
    "parse_markdown_frontmatter",
    "split_markdown_into_chunks",
]
