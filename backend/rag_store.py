"""
MathAI RAG - Lapisan Vector Store (OpenSearch k-NN cosinesimil, nmslib, hnsw, 768-D)
Role pemilik : Data Engineer & Data Scientist

Dua index pada OpenSearch:
  - smartai_knowledge : materi kurikulum resmi (dibangun dari backend/knowledge_base/**/*.md).
                        Dibaca semua pengguna. Dibangun ulang otomatis jika isi materi / parameter
                        chunking berubah (fingerprint di index_manifest.json).
  - smartai_uploads   : dokumen/gambar yang diunggah siswa lewat POST /upload. Setiap chunk memiliki
                        metadata uploaded_by sehingga HANYA dapat diambil oleh pengunggahnya.
"""

import glob
import hashlib
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
import httpx

from rag_chunking import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    PIPELINE_VERSION,
    chunk_markdown_with_metadata,
    normalize_grade,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KNOWLEDGE_BASE_DIR = os.environ.get("KNOWLEDGE_BASE_PATH") or os.path.join(BASE_DIR, "knowledge_base")
OPENSEARCH_BASE_URL = os.environ.get("OPENSEARCH_BASE_URL", "http://localhost:9200").rstrip("/")
OPENSEARCH_CACHE_DIR = os.path.join(BASE_DIR, ".opensearch_cache")
CHROMA_PERSIST_DIR = OPENSEARCH_CACHE_DIR  # Alias backward-compatibility untuk test lama
KNOWLEDGE_COLLECTION_NAME = "smartai_knowledge"
UPLOAD_COLLECTION_NAME = "smartai_uploads"
MANIFEST_FILENAME = "index_manifest.json"

# Sentinel ketersediaan engine vector store (tetap bernama chromadb agar unit test mock kompatibel)
chromadb: Any = True

_clients: Dict[str, Any] = {}
_clients_lock = threading.Lock()
_index_lock = threading.Lock()

# state: idle | indexing | ready | error | unavailable
INDEX_STATUS: Dict[str, Any] = {"state": "idle", "detail": "", "updated_at": None}


def _set_status(state: str, detail: str = "") -> None:
    INDEX_STATUS.update({"state": state, "detail": detail, "updated_at": datetime.now(timezone.utc).isoformat()})


def chromadb_available() -> bool:
    return chromadb is not None


class MathAIEmbeddingFunction:
    """
    Embedding function 768-dimensi (unit vector ||v|| = 1.0) berbasis Ollama nomic-embed-text
    (Module 11) dengan fallback deterministik otomatis bila Ollama/model offline.
    """

    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None) -> None:
        self.base_url = base_url
        self.model = model

    def __call__(self, input: List[str]) -> List[List[float]]:
        from embeddings import DEFAULT_EMBED_MODEL, DEFAULT_OLLAMA_BASE_URL, embed_texts

        texts = [input] if isinstance(input, str) else list(input)
        return embed_texts(
            texts,
            base_url=self.base_url or DEFAULT_OLLAMA_BASE_URL,
            model=self.model or DEFAULT_EMBED_MODEL,
        )

    def embed_documents(self, input: List[str]) -> List[List[float]]:
        return self.__call__(input)

    def embed_query(self, input: List[str]) -> List[List[float]]:
        return self.__call__(input)

    @staticmethod
    def is_legacy() -> bool:
        return False

    @staticmethod
    def name() -> str:
        return "ollama_nomic_embed_text_768d"

    def default_space(self) -> str:
        return "cosinesimil"

    def supported_spaces(self) -> List[str]:
        return ["cosinesimil", "cosine", "l2", "ip"]

    def get_config(self) -> Dict[str, Any]:
        return {"dim": 768, "model": self.model or "nomic-embed-text"}

    @staticmethod
    def build_from_config(config: Dict[str, Any]) -> "MathAIEmbeddingFunction":
        return MathAIEmbeddingFunction(model=config.get("model"))


_DEFAULT_EMBEDDING_FN = MathAIEmbeddingFunction()


def get_embedding_function(name: Optional[str] = None):
    if not name or name in ("default", "onnx"):
        return _DEFAULT_EMBEDDING_FN
    if name.startswith("st:"):
        return _DEFAULT_EMBEDDING_FN
    raise ValueError(f"Embedding '{name}' tidak dikenali. Gunakan 'default', 'onnx', atau 'st:<model>'.")


def _matches_where(meta: Dict[str, Any], where: Optional[Dict[str, Any]]) -> bool:
    if not where:
        return True
    for k, v in where.items():
        if k == "$and" and isinstance(v, list):
            if not all(_matches_where(meta, cond) for cond in v):
                return False
        elif k == "$or" and isinstance(v, list):
            if not any(_matches_where(meta, cond) for cond in v):
                return False
        elif isinstance(v, dict):
            val = meta.get(k)
            if "$in" in v and val not in v["$in"]:
                return False
            if "$eq" in v and val != v["$eq"]:
                return False
            if "$ne" in v and val == v["$ne"]:
                return False
            if "$gte" in v and (val is None or val < v["$gte"]):
                return False
            if "$gt" in v and (val is None or val <= v["$gt"]):
                return False
            if "$lte" in v and (val is None or val > v["$lte"]):
                return False
            if "$lt" in v and (val is None or val >= v["$lt"]):
                return False
        else:
            if meta.get(k) != v:
                return False
    return True


def _vec_distance(vec_a: List[float], vec_b: List[float], space: str = "cosinesimil") -> float:
    if not vec_a or not vec_b:
        return 1.0
    if space == "l2":
        return sum((x - y) ** 2 for x, y in zip(vec_a, vec_b))
    dot = sum(x * y for x, y in zip(vec_a, vec_b))
    if space in ("ip", "innerproduct"):
        return max(0.0, 1.0 - dot)
    norm_a = math.sqrt(sum(x * x for x in vec_a))
    norm_b = math.sqrt(sum(y * y for y in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 1.0
    cos_sim = dot / (norm_a * norm_b)
    return max(0.0, 1.0 - cos_sim)


_GLOBAL_OPENSEARCH_RECORDS: Dict[tuple[str, str], Dict[str, Dict[str, Any]]] = {}


class OpenSearchCollectionAdapter:
    """
    Adapter Index OpenSearch (k-NN cosinesimil, nmslib, hnsw, 768-D) dengan sinkronisasi penuh
    ke server OpenSearch via httpx (_bulk upsert/delete, _search k-NN, scroll hydration saat startup)
    serta fallback RAM cache bila OpenSearch sedang offline.
    """

    def __init__(
        self,
        name: str,
        metadata: Optional[Dict[str, Any]] = None,
        embedding_function: Any = None,
        base_url: str = OPENSEARCH_BASE_URL,
        namespace: str = "",
        sync_remote: Optional[bool] = None,
    ) -> None:
        self.name = name
        self.namespace = os.path.abspath(namespace or OPENSEARCH_CACHE_DIR)
        self.metadata = dict(metadata or {"hnsw:space": "cosinesimil"})
        self.embedding_function = embedding_function or _DEFAULT_EMBEDDING_FN
        self.base_url = base_url.rstrip("/")
        # Sinkronkan ke OpenSearch live untuk namespace produksi (atau bila sync_remote=True);
        # direktori temp pengujian tetap terisolasi agar unit test tidak menimpa index produksi.
        if sync_remote is None:
            self._sync_remote = self.namespace == os.path.abspath(OPENSEARCH_CACHE_DIR)
        else:
            self._sync_remote = bool(sync_remote)
        self._remote_index = self.name.lower()
        self._records: Dict[str, Dict[str, Any]] = _GLOBAL_OPENSEARCH_RECORDS.setdefault(
            (self.namespace, self.name), {}
        )
        self._lock = threading.Lock()
        if self._sync_remote:
            self._ensure_remote_index()
            if not self._records:
                self._hydrate_from_remote()

    def _remote_online(self) -> bool:
        if not self._sync_remote:
            return False
        from vector_store import _is_opensearch_reachable
        return _is_opensearch_reachable(self.base_url)

    def _ensure_remote_index(self) -> None:
        if not self._remote_online():
            return
        try:
            with httpx.Client() as client:
                existing = client.head(f"{self.base_url}/{self._remote_index}", timeout=1.0)
                if existing.status_code == 200:
                    return
                client.put(
                    f"{self.base_url}/{self._remote_index}",
                    json={
                        "settings": {"index": {"knn": True}},
                        "mappings": {
                            "properties": {
                                "text": {"type": "text"},
                                "embedding": {
                                    "type": "knn_vector",
                                    "dimension": 768,
                                    "method": {
                                        "engine": "nmslib",
                                        "space_type": "cosinesimil",
                                        "name": "hnsw",
                                    },
                                },
                                "metadata": {"type": "object"},
                            }
                        },
                    },
                    timeout=3.0,
                )
        except Exception:
            pass

    def _hydrate_from_remote(self) -> None:
        """Memuat ulang dokumen tersimpan dari OpenSearch ke cache RAM saat startup/restart server."""
        if not self._remote_online():
            return
        scroll_id = None
        try:
            with httpx.Client(timeout=15.0) as client:
                res = client.post(
                    f"{self.base_url}/{self._remote_index}/_search",
                    params={"scroll": "1m"},
                    json={"size": 500, "query": {"match_all": {}}},
                )
                if res.status_code != 200:
                    return
                data = res.json()
                scroll_id = data.get("_scroll_id")
                hits = data.get("hits", {}).get("hits", [])
                loaded: Dict[str, Dict[str, Any]] = {}
                while hits:
                    for h in hits:
                        src = h.get("_source") or {}
                        cid = str(h.get("_id", ""))
                        if not cid:
                            continue
                        loaded[cid] = {
                            "id": cid,
                            "document": src.get("text", ""),
                            "metadata": dict(src.get("metadata") or {}),
                            "embedding": list(src.get("embedding") or []),
                        }
                    if not scroll_id or len(hits) < 500:
                        break
                    s_res = client.post(
                        f"{self.base_url}/_search/scroll",
                        json={"scroll": "1m", "scroll_id": scroll_id},
                    )
                    if s_res.status_code != 200:
                        break
                    s_data = s_res.json()
                    scroll_id = s_data.get("_scroll_id", scroll_id)
                    hits = s_data.get("hits", {}).get("hits", [])
                if loaded:
                    with self._lock:
                        self._records.update(loaded)
        except Exception:
            pass
        finally:
            if scroll_id:
                try:
                    with httpx.Client(timeout=2.0) as client:
                        client.request("DELETE", f"{self.base_url}/_search/scroll", json={"scroll_id": scroll_id})
                except Exception:
                    pass

    def count(self) -> int:
        with self._lock:
            return len(self._records)

    def _embed_list(self, texts: List[str]) -> List[List[float]]:
        if callable(self.embedding_function):
            return self.embedding_function(texts)
        return _DEFAULT_EMBEDDING_FN(texts)

    def upsert(
        self,
        ids: List[str],
        documents: Optional[List[str]] = None,
        metadatas: Optional[List[Dict[str, Any]]] = None,
        embeddings: Optional[List[List[float]]] = None,
    ) -> None:
        docs = documents or [""] * len(ids)
        metas = metadatas or [{}] * len(ids)
        embs = embeddings if embeddings is not None else self._embed_list(docs)
        records_batch: List[Dict[str, Any]] = []
        with self._lock:
            for cid, doc, meta, emb in zip(ids, docs, metas, embs):
                rec = {
                    "id": str(cid),
                    "document": doc,
                    "metadata": dict(meta or {}),
                    "embedding": list(emb),
                }
                self._records[str(cid)] = rec
                records_batch.append(rec)

        if records_batch and self._remote_online():
            self._ensure_remote_index()
            try:
                with httpx.Client(timeout=30.0) as client:
                    for i in range(0, len(records_batch), 200):
                        chunk_batch = records_batch[i : i + 200]
                        ndjson: List[str] = []
                        for rec in chunk_batch:
                            ndjson.append(json.dumps({"index": {"_index": self._remote_index, "_id": rec["id"]}}))
                            ndjson.append(
                                json.dumps(
                                    {
                                        "text": rec["document"],
                                        "embedding": rec["embedding"],
                                        "metadata": rec["metadata"],
                                    }
                                )
                            )
                        res = client.post(
                            f"{self.base_url}/_bulk",
                            params={"refresh": "true"},
                            content="\n".join(ndjson) + "\n",
                            headers={"Content-Type": "application/x-ndjson"},
                        )
                        res.raise_for_status()
            except Exception:
                pass

    def add(
        self,
        ids: List[str],
        documents: Optional[List[str]] = None,
        metadatas: Optional[List[Dict[str, Any]]] = None,
        embeddings: Optional[List[List[float]]] = None,
    ) -> None:
        self.upsert(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)

    def get(
        self,
        ids: Optional[List[str]] = None,
        where: Optional[Dict[str, Any]] = None,
        include: Optional[List[str]] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            items = list(self._records.values())
        if ids is not None:
            id_set = {str(i) for i in ids}
            items = [it for it in items if it["id"] in id_set]
        if where:
            items = [it for it in items if _matches_where(it["metadata"], where)]
        if limit is not None:
            items = items[:limit]
        return {
            "ids": [it["id"] for it in items],
            "documents": [it["document"] for it in items],
            "metadatas": [dict(it["metadata"]) for it in items],
            "embeddings": [it["embedding"] for it in items],
        }

    def delete(
        self,
        ids: Optional[List[str]] = None,
        where: Optional[Dict[str, Any]] = None,
    ) -> None:
        deleted_ids: List[str] = []
        with self._lock:
            if ids is not None:
                for cid in ids:
                    cid_str = str(cid)
                    self._records.pop(cid_str, None)
                    deleted_ids.append(cid_str)
            elif where:
                to_del = [cid for cid, it in self._records.items() if _matches_where(it["metadata"], where)]
                for cid in to_del:
                    self._records.pop(cid, None)
                    deleted_ids.append(cid)

        if deleted_ids and self._remote_online():
            try:
                with httpx.Client(timeout=15.0) as client:
                    for i in range(0, len(deleted_ids), 200):
                        ndjson = [
                            json.dumps({"delete": {"_index": self._remote_index, "_id": cid}})
                            for cid in deleted_ids[i : i + 200]
                        ]
                        client.post(
                            f"{self.base_url}/_bulk",
                            params={"refresh": "true"},
                            content="\n".join(ndjson) + "\n",
                            headers={"Content-Type": "application/x-ndjson"},
                        )
            except Exception:
                pass

    def query(
        self,
        query_texts: Optional[List[str]] = None,
        query_embeddings: Optional[List[List[float]]] = None,
        n_results: int = 5,
        where: Optional[Dict[str, Any]] = None,
        include: Optional[List[str]] = None,
    ) -> Dict[str, List[List[Any]]]:
        if query_embeddings is not None:
            q_vecs = query_embeddings
        elif query_texts is not None:
            q_vecs = self._embed_list(query_texts)
        else:
            return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

        space = str(self.metadata.get("hnsw:space", "cosinesimil"))
        # Jika query tanpa filter kompleks & OpenSearch online, gunakan live k-NN OpenSearch langsung
        if not where and self._remote_online():
            try:
                remote_ids, remote_docs, remote_metas, remote_dists = [], [], [], []
                k_val = max(1, n_results)
                with httpx.Client(timeout=5.0) as client:
                    for q_vec in q_vecs:
                        res = client.post(
                            f"{self.base_url}/{self._remote_index}/_search",
                            json={"size": k_val, "query": {"knn": {"embedding": {"vector": q_vec, "k": k_val}}}},
                        )
                        if res.status_code != 200:
                            raise RuntimeError(f"OpenSearch status {res.status_code}")
                        hits = res.json().get("hits", {}).get("hits", [])
                        q_ids, q_docs, q_metas, q_dists = [], [], [], []
                        for h in hits:
                            src = h.get("_source") or {}
                            emb = src.get("embedding") or []
                            dist = _vec_distance(q_vec, emb, space=space) if emb else max(0.0, 1.0 - float(h.get("_score") or 0.0))
                            q_ids.append(str(h.get("_id", "")))
                            q_docs.append(src.get("text", ""))
                            q_metas.append(dict(src.get("metadata") or {}))
                            q_dists.append(round(float(dist), 6))
                        remote_ids.append(q_ids)
                        remote_docs.append(q_docs)
                        remote_metas.append(q_metas)
                        remote_dists.append(q_dists)
                if any(remote_ids):
                    return {
                        "ids": remote_ids,
                        "documents": remote_docs,
                        "metadatas": remote_metas,
                        "distances": remote_dists,
                    }
            except Exception:
                pass

        with self._lock:
            candidates = [it for it in self._records.values() if _matches_where(it["metadata"], where)]

        all_ids, all_docs, all_metas, all_dists = [], [], [], []
        for q_vec in q_vecs:
            scored = []
            for it in candidates:
                d = _vec_distance(q_vec, it["embedding"], space=space)
                scored.append((d, it))
            scored.sort(key=lambda pair: pair[0])
            top = scored[: max(1, n_results)]
            all_ids.append([it["id"] for _, it in top])
            all_docs.append([it["document"] for _, it in top])
            all_metas.append([dict(it["metadata"]) for _, it in top])
            all_dists.append([round(float(d), 6) for d, _ in top])

        return {
            "ids": all_ids,
            "documents": all_docs,
            "metadatas": all_metas,
            "distances": all_dists,
        }


class OpenSearchClientAdapter:
    """Client adapter OpenSearch dengan persistensi index remote & isolasi namespace uji."""

    def __init__(self, path: str, base_url: str = OPENSEARCH_BASE_URL) -> None:
        self.path = os.path.abspath(path)
        self.base_url = base_url.rstrip("/")
        self._collections: Dict[str, OpenSearchCollectionAdapter] = {}
        self._lock = threading.Lock()

    def get_or_create_collection(
        self,
        name: str,
        metadata: Optional[Dict[str, Any]] = None,
        embedding_function: Any = None,
    ) -> OpenSearchCollectionAdapter:
        with self._lock:
            col = self._collections.get(name)
            if col is None:
                col = OpenSearchCollectionAdapter(
                    name=name,
                    metadata=metadata,
                    embedding_function=embedding_function,
                    base_url=self.base_url,
                    namespace=self.path,
                )
                self._collections[name] = col
            return col

    def get_collection(self, name: str, embedding_function: Any = None) -> OpenSearchCollectionAdapter:
        return self.get_or_create_collection(name=name, embedding_function=embedding_function)

    def delete_collection(self, name: str) -> None:
        with self._lock:
            col = self._collections.pop(name, None)
            _GLOBAL_OPENSEARCH_RECORDS.pop((self.path, name), None)
        should_sync = col._sync_remote if col is not None else (self.path == os.path.abspath(OPENSEARCH_CACHE_DIR))
        if should_sync:
            from vector_store import _is_opensearch_reachable
            if _is_opensearch_reachable(self.base_url):
                try:
                    with httpx.Client(timeout=5.0) as client:
                        client.delete(f"{self.base_url}/{name.lower()}")
                except Exception:
                    pass

    def list_collections(self) -> List[OpenSearchCollectionAdapter]:
        with self._lock:
            return list(self._collections.values())


def get_chroma_client(path: Optional[str] = None) -> OpenSearchClientAdapter:
    """Singleton OpenSearchClientAdapter per namespace."""
    if chromadb is None:
        raise RuntimeError("Vector store engine tidak tersedia.")
    persist_key = os.path.abspath(path or CHROMA_PERSIST_DIR)
    with _clients_lock:
        client = _clients.get(persist_key)
        if client is None:
            client = OpenSearchClientAdapter(path=persist_key, base_url=OPENSEARCH_BASE_URL)
            _clients[persist_key] = client
        return client


def reset_chroma_clients() -> None:
    """Melupakan semua client yang di-cache (dipakai pada pengujian dengan direktori sementara)."""
    with _clients_lock:
        _clients.clear()
    _COLLECTION_TEXT_CACHE.clear()


def get_knowledge_collection(client=None, name: Optional[str] = None, embedding_function=None):
    client = client or get_chroma_client()
    ef = embedding_function if embedding_function is not None else _DEFAULT_EMBEDDING_FN
    return client.get_or_create_collection(
        name=name or KNOWLEDGE_COLLECTION_NAME,
        metadata={"description": "MathAI SMA Curriculum Knowledge Base (OpenSearch k-NN cosinesimil)"},
        embedding_function=ef,
    )


def get_upload_collection(client=None):
    client = client or get_chroma_client()
    return client.get_or_create_collection(
        name=UPLOAD_COLLECTION_NAME,
        metadata={"description": "Dokumen & gambar unggahan siswa (OpenSearch k-NN cosinesimil)"},
        embedding_function=_DEFAULT_EMBEDDING_FN,
    )


# ------------------------------------------------------------------------------
# ROW 20 - INDEXING KURIKULUM
# ------------------------------------------------------------------------------

def list_curriculum_files(kb_dir: Optional[str] = None) -> List[str]:
    target = kb_dir or KNOWLEDGE_BASE_DIR
    files = sorted(glob.glob(os.path.join(target, "**", "*.md"), recursive=True))
    return [
        f for f in files
        if not os.path.basename(f).lower().startswith("readme")
        and os.path.basename(f).lower() != "sma_m4thlab_curriculum.md"
    ]


def _chunk_id_prefix(rel_path: str) -> str:
    return rel_path.replace("\\", "/").replace("/", "_").replace(".", "_")


def build_curriculum_chunks(
    kb_dir: Optional[str] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    breadcrumb_in_text: bool = True,
) -> List[Dict[str, Any]]:
    """Membaca seluruh materi, membersihkan LaTeX, chunking structure-aware. Hasil siap di-upsert."""
    target = kb_dir or KNOWLEDGE_BASE_DIR
    if not os.path.isdir(target):
        raise FileNotFoundError(f"Direktori Knowledge Base tidak ditemukan: {target}")

    all_chunks: List[Dict[str, Any]] = []
    for path in list_curriculum_files(target):
        rel = os.path.relpath(path, target).replace("\\", "/")
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
        prefix = _chunk_id_prefix(rel)
        for chunk in chunk_markdown_with_metadata(
            raw, source_name=rel, chunk_size=chunk_size, chunk_overlap=chunk_overlap,
            breadcrumb_in_text=breadcrumb_in_text,
        ):
            chunk["metadata"]["origin"] = "curriculum"
            chunk["id"] = f"{prefix}_{chunk['metadata']['chunk_index']:05d}"
            all_chunks.append(chunk)
    return all_chunks


def compute_kb_fingerprint(
    kb_dir: Optional[str] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    breadcrumb_in_text: bool = True,
    embedding_name: Optional[str] = None,
) -> str:
    """Sidik jari isi materi + parameter chunking + versi pipeline + nama embedding. Berubah => index perlu dibangun ulang."""
    target = kb_dir or KNOWLEDGE_BASE_DIR
    embed_id = embedding_name or _DEFAULT_EMBEDDING_FN.name()
    digest = hashlib.sha1()
    digest.update(f"{PIPELINE_VERSION}|{embed_id}|{chunk_size}|{chunk_overlap}|{breadcrumb_in_text}".encode())
    for path in list_curriculum_files(target):
        digest.update(os.path.relpath(path, target).replace("\\", "/").encode())
        with open(path, "rb") as handle:
            digest.update(handle.read())
    return digest.hexdigest()


def _manifest_path(persist_dir: Optional[str] = None) -> str:
    return os.path.join(os.path.abspath(persist_dir or CHROMA_PERSIST_DIR), MANIFEST_FILENAME)


def _read_manifest(persist_dir: Optional[str] = None) -> Dict[str, Any]:
    try:
        with open(_manifest_path(persist_dir), "r", encoding="utf-8") as handle:
            data = json.load(handle)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_manifest(manifest: Dict[str, Any], persist_dir: Optional[str] = None) -> None:
    path = _manifest_path(persist_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    os.replace(tmp, path)


def is_curriculum_index_current(
    kb_dir: Optional[str] = None,
    collection_name: Optional[str] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    client=None,
    persist_dir: Optional[str] = None,
    breadcrumb_in_text: bool = True,
) -> bool:
    name = collection_name or KNOWLEDGE_COLLECTION_NAME
    entry = _read_manifest(persist_dir).get(name)
    if not entry:
        return False
    try:
        collection = get_knowledge_collection(client, name)
        if collection.count() != entry.get("chunks"):
            return False
    except Exception:
        return False
    return entry.get("fingerprint") == compute_kb_fingerprint(kb_dir, chunk_size, chunk_overlap, breadcrumb_in_text)


def index_curriculum_to_chromadb(
    kb_dir: Optional[str] = None,
    batch_size: int = 150,
    force_reindex: bool = False,
    collection_name: Optional[str] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    breadcrumb_in_text: bool = True,
    embedding_function=None,
    client=None,
    persist_dir: Optional[str] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, Any]:
    """
    [Row 20] Mengindeks seluruh materi kurikulum ke ChromaDB beserta metadata lengkapnya.

    - Idempoten: jika materi & parameter tidak berubah, tidak melakukan apa-apa ("already_indexed").
    - Jika materi/parameter berubah (atau force_reindex), koleksi dibangun ulang dari nol sehingga
      tidak ada chunk usang yang tertinggal.
    - Manifest ditulis HANYA setelah seluruh batch sukses; proses yang terhenti di tengah jalan
      akan otomatis dibangun ulang pada start berikutnya.
    Data Scientist dapat memakai collection_name/chunk_size/chunk_overlap/embedding_function lain
    untuk eksperimen (disarankan persist_dir terpisah) tanpa mengubah koleksi produksi.
    """
    name = collection_name or KNOWLEDGE_COLLECTION_NAME
    client = client or get_chroma_client(persist_dir)

    with _index_lock:
        if not force_reindex and is_curriculum_index_current(
            kb_dir, name, chunk_size, chunk_overlap, client, persist_dir, breadcrumb_in_text
        ):
            total = get_knowledge_collection(client, name).count()
            return {"status": "already_indexed", "total_chunks": total, "collection_name": name}

        started = time.time()
        manifest = _read_manifest(persist_dir)
        manifest.pop(name, None)
        _write_manifest(manifest, persist_dir)

        chunks = build_curriculum_chunks(kb_dir, chunk_size, chunk_overlap, breadcrumb_in_text)
        if not chunks:
            raise ValueError("Tidak ada materi yang dapat diindeks dari direktori knowledge_base.")

        try:
            client.delete_collection(name)
        except Exception:
            pass
        collection = get_knowledge_collection(client, name, embedding_function)

        total = len(chunks)
        for start in range(0, total, batch_size):
            batch = chunks[start:start + batch_size]
            collection.upsert(
                ids=[c["id"] for c in batch],
                documents=[c["text"] for c in batch],
                metadatas=[c["metadata"] for c in batch],
            )
            if progress:
                progress(min(start + batch_size, total), total)

        manifest[name] = {
            "fingerprint": compute_kb_fingerprint(kb_dir, chunk_size, chunk_overlap, breadcrumb_in_text),
            "chunks": collection.count(),
            "chunk_size": chunk_size,
            "chunk_overlap": chunk_overlap,
            "pipeline_version": PIPELINE_VERSION,
            "indexed_at": datetime.now(timezone.utc).isoformat(),
        }
        _write_manifest(manifest, persist_dir)
        return {
            "status": "success",
            "total_chunks": collection.count(),
            "elapsed_seconds": round(time.time() - started, 2),
            "collection_name": name,
            "chroma_dir": os.path.abspath(persist_dir or CHROMA_PERSIST_DIR),
        }


def _background_index_worker() -> None:
    try:
        _set_status("indexing", "Membangun index kurikulum ke OpenSearch...")
        result = index_curriculum_to_chromadb()
        _set_status("ready", f"{result.get('total_chunks')} chunks")
    except Exception as exc:  # jangan pernah menjatuhkan server
        _set_status("error", str(exc))
        print(f"[OpenSearch] Indexing gagal: {exc}")


def ensure_chromadb_indexed(background: bool = True) -> Optional[threading.Thread]:
    """
    Dipanggil saat aplikasi start. Jika index sudah mutakhir -> langsung "ready".
    Jika belum, index dibangun di thread latar sehingga server tidak tertahan; selama proses
    berjalan retrieval otomatis memakai fallback keyword.
    """
    if chromadb is None:
        _set_status("unavailable", "OpenSearch vector store tidak tersedia; memakai fallback keyword")
        return None
    try:
        if is_curriculum_index_current():
            _set_status("ready", "index mutakhir")
            return None
    except Exception as exc:
        _set_status("error", str(exc))
        return None

    if not background:
        _background_index_worker()
        return None
    _set_status("indexing", "Membangun index kurikulum ke OpenSearch...")
    thread = threading.Thread(target=_background_index_worker, name="opensearch-indexer", daemon=True)
    thread.start()
    return thread


# ------------------------------------------------------------------------------
# ROW 21 - INDEXING DOKUMEN UNGGAHAN
# ------------------------------------------------------------------------------

def _upload_id_prefix(user_id: int, filename: str) -> str:
    return f"u{int(user_id)}_{hashlib.sha1(filename.encode('utf-8')).hexdigest()[:10]}"


def index_uploaded_chunks(
    chunks: List[Dict[str, Any]],
    user_id: int,
    filename: str,
    batch_size: int = 150,
    client=None,
) -> Dict[str, Any]:
    """
    [Row 21] Menyimpan (upsert) chunk dokumen unggahan beserta metadata ke koleksi smartai_uploads.
    Mengunggah ulang file bernama sama milik pengguna yang sama MENGGANTI versi lama (tanpa duplikat).
    """
    if not chunks:
        raise ValueError("Tidak ada chunk untuk diindeks.")
    collection = get_upload_collection(client)
    collection.delete(where={"$and": [{"uploaded_by": int(user_id)}, {"source_file": filename}]})

    prefix = _upload_id_prefix(user_id, filename)
    uploaded_at = datetime.now(timezone.utc).isoformat()
    ids, docs, metas = [], [], []
    for index, chunk in enumerate(chunks):
        meta = dict(chunk["metadata"])
        meta.update({
            "origin": "upload",
            "uploaded_by": int(user_id),
            "source_file": filename,
            "uploaded_at": uploaded_at,
            "chunk_index": index,
        })
        ids.append(f"{prefix}_{index:05d}")
        docs.append(chunk["text"])
        metas.append(meta)

    for start in range(0, len(ids), batch_size):
        collection.upsert(
            ids=ids[start:start + batch_size],
            documents=docs[start:start + batch_size],
            metadatas=metas[start:start + batch_size],
        )
    _COLLECTION_TEXT_CACHE.clear()
    return {
        "indexed_chunks": len(ids),
        "collection": UPLOAD_COLLECTION_NAME,
        "total_in_collection": collection.count(),
    }


def list_user_documents(user_id: int, client=None) -> List[Dict[str, Any]]:
    collection = get_upload_collection(client)
    data = collection.get(where={"uploaded_by": int(user_id)}, include=["metadatas"])
    grouped: Dict[str, Dict[str, Any]] = {}
    for meta in data.get("metadatas") or []:
        name = meta.get("source_file", "")
        entry = grouped.setdefault(name, {
            "filename": name,
            "chunks": 0,
            "kelas": meta.get("kelas"),
            "bab": meta.get("bab"),
            "tingkat_lanjut": meta.get("tingkat_lanjut"),
            "uploaded_at": meta.get("uploaded_at"),
        })
        entry["chunks"] += 1
    return sorted(grouped.values(), key=lambda d: d.get("uploaded_at") or "", reverse=True)


def get_user_document_text(user_id: int, filename: str, max_chars: int = 6000, client=None) -> str:
    """Isi dokumen unggahan milik user_id (urut chunk_index), dipotong max_chars. '' bila tidak ada / bukan miliknya."""
    if chromadb is None or not filename:
        return ""
    collection = get_upload_collection(client)
    candidates = [filename]
    sanitized = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename).strip("._")
    if sanitized and sanitized not in candidates:
        candidates.append(sanitized)
    data: Dict[str, Any] = {}
    for cand in candidates:
        where = {"$and": [{"uploaded_by": int(user_id)}, {"source_file": cand}]}
        data = collection.get(where=where, include=["documents", "metadatas"])
        if data.get("documents"):
            break
    pairs = sorted(
        zip(data.get("metadatas") or [], data.get("documents") or []),
        key=lambda p: (p[0] or {}).get("chunk_index", 0),
    )
    # Buang prefix breadcrumb "[nama-file]" di tiap chunk agar tidak berulang
    texts = [re.sub(r"^\[[^\]\n]*\]\n", "", doc or "") for _, doc in pairs]
    return "\n".join(texts)[:max_chars]


def delete_user_document(user_id: int, filename: str, client=None) -> int:
    collection = get_upload_collection(client)
    where = {"$and": [{"uploaded_by": int(user_id)}, {"source_file": filename}]}
    existing = collection.get(where=where, include=[])
    count = len(existing.get("ids") or [])
    if count:
        collection.delete(where=where)
        _COLLECTION_TEXT_CACHE.clear()
    try:
        from rag import clear_user_image_base64
        clear_user_image_base64(user_id, filename)
    except Exception:
        pass
    return count


# ------------------------------------------------------------------------------
# RETRIEVAL (dipakai ML Engineer - Row 29/30)
# ------------------------------------------------------------------------------

def _and(conditions: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


_STOPWORDS_ID = {
    "apa", "itu", "dan", "yang", "di", "ke", "dari", "untuk", "pada", "cara",
    "bagaimana", "menghitung", "tentukan", "nilai", "soal", "materi", "rumus",
    "contoh", "dengan", "adalah", "jika", "maka", "jelaskan", "tentang", "kelas",
    "sma", "matematika", "bab", "pengertian", "definisi", "berikan", "tuliskan",
}

_MATH_SYNONYM_MAP: Dict[str, List[str]] = {
    "rerata": ["mean", "rata"],
    "rataan": ["mean", "rata"],
    "rata": ["mean", "rerata"],
    "mean": ["rata", "rerata"],
    "ragam": ["varian", "varians"],
    "varians": ["varian", "ragam"],
    "varian": ["varians", "ragam"],
    "polinom": ["polinomial", "suku banyak"],
    "polinomial": ["suku banyak"],
    "cosinus": ["kosinus"],
    "kosinus": ["cosinus"],
    "pencerminan": ["refleksi"],
    "refleksi": ["pencerminan"],
    "pergeseran": ["translasi"],
    "translasi": ["pergeseran"],
    "perputaran": ["rotasi"],
    "rotasi": ["perputaran"],
    "aritmatika": ["aritmetika"],
    "derivatif": ["turunan"],
    "antiturunan": ["integral"],
    "anuitas": ["pinjaman", "investasi"],
}


def _extract_query_terms(query: str) -> List[str]:
    q_lower = query.lower()
    raw_terms = [
        t for t in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", q_lower)
        if len(t) >= 2 and t not in _STOPWORDS_ID and not t.isdigit()
    ]
    expanded: List[str] = []
    for t in raw_terms:
        expanded.append(t)
        for syn in _MATH_SYNONYM_MAP.get(t, ()):
            expanded.append(syn)
    if "suku banyak" in q_lower and "polinomial" not in expanded:
        expanded.append("polinomial")
    return list(dict.fromkeys(expanded))


_GENERIC_BAB_WORDS = {"dan", "fungsi", "persamaan", "pertidaksamaan", "sistem", "analisis", "data", "pada"}
_GENERIC_HEADING_MODIFIERS = _GENERIC_BAB_WORDS | {
    "tunggal", "kelompok", "berkelompok", "ukuran", "sifat", "aturan", "bentuk",
    "grafik", "operasi", "menentukan", "penyelesaian", "masalah", "bagian",
    "umum", "lanjut", "dasar", "konsep", "jenis",
}
_EXAMPLE_HEADING_PREFIXES = ("contoh", "eksplorasi", "latihan", "uji kompetensi", "data:")


def _lexical_bonus(query_lower: str, query_terms: List[str], doc_text: str, meta: Dict[str, Any]) -> float:
    if not query_terms:
        return 0.0
    haystack = f"{meta.get('bab', '')} {meta.get('heading_path', '')} {doc_text}".lower()
    matched = sum(1 for t in query_terms if t in haystack)
    if matched == 0:
        return 0.0
    ratio = matched / len(query_terms)
    bonus = ratio * 0.45 + min(0.25, matched * 0.06)

    # Bonus tambahan bila kata cocok tepat di judul subbab (konsep spesifik > modifier generik)
    heading_haystack = f"{meta.get('bab', '')} {meta.get('heading_path', '')}".lower()
    specific_h_matched = sum(
        1 for t in query_terms if t not in _GENERIC_HEADING_MODIFIERS and t in heading_haystack
    )
    generic_h_matched = sum(
        1 for t in query_terms if t in _GENERIC_HEADING_MODIFIERS and t in heading_haystack
    )
    if specific_h_matched or generic_h_matched:
        bonus += min(0.85, specific_h_matched * 0.20 + generic_h_matched * 0.05)

    # Fokus pada judul terdalam (leaf heading: topic / sub_section / section)
    leaf_heading = str(meta.get("topic") or meta.get("sub_section") or meta.get("section") or "").lower().strip()
    if leaf_heading:
        leaf_specific = sum(
            1 for t in query_terms if t not in _GENERIC_HEADING_MODIFIERS and t in leaf_heading
        )
        if leaf_specific:
            bonus += min(0.30, leaf_specific * 0.16)
        # Prioritaskan chunk definisi/rumus di atas sub-chunk contoh soal jika user tidak meminta contoh
        if leaf_heading.startswith(_EXAMPLE_HEADING_PREFIXES) and not any(
            k in query_lower for k in ("contoh", "eksplorasi", "masalah", "latihan")
        ):
            bonus = max(0.0, bonus - 0.08)

    # Bonus anchor bab spesifik (mengatasi class imbalance bab besar vs bab kecil seperti Integral/Induksi)
    bab_lower = str(meta.get("bab", "")).lower()
    specific_bab_matched = sum(
        1 for t in query_terms if len(t) >= 4 and t not in _GENERIC_BAB_WORDS and t in bab_lower
    )
    if specific_bab_matched:
        bonus += min(0.45, specific_bab_matched * 0.28)
    return bonus


_COLLECTION_TEXT_CACHE: Dict[Any, Dict[str, Any]] = {}


def _get_cached_collection_data(collection) -> Dict[str, Any]:
    key = (getattr(collection, "name", id(collection)), collection.count())
    cached = _COLLECTION_TEXT_CACHE.get(key)
    if cached is None:
        if len(_COLLECTION_TEXT_CACHE) > 4:
            _COLLECTION_TEXT_CACHE.clear()
        cached = collection.get(include=["documents", "metadatas"])
        _COLLECTION_TEXT_CACHE[key] = cached
    return cached


def _bm25_local_search(
    collection,
    query: str,
    n_results: int,
    where: Optional[Dict[str, Any]],
    k1: float = 1.2,
    b: float = 0.75,
) -> List[Dict[str, Any]]:
    """[Module 18] Pencarian leksikal Okapi BM25 murni tanpa memanggil vector query/embedding."""
    q_terms = re.findall(r"[a-z0-9]+|\\[a-z]+", (query or "").lower())
    if not q_terms:
        return []
    all_data = _get_cached_collection_data(collection)
    docs_raw = [
        (cid, doc, meta or {})
        for cid, doc, meta in zip(
            all_data.get("ids") or [],
            all_data.get("documents") or [],
            all_data.get("metadatas") or [],
        )
        if _matches_where(meta or {}, where)
    ]
    if not docs_raw:
        return []
    tokenized = [
        re.findall(r"[a-z0-9]+|\\[a-z]+", f"{m.get('bab', '')} {m.get('heading_path', '')} {d}".lower())
        for _, d, m in docs_raw
    ]
    n_docs = len(tokenized)
    avgdl = sum(len(t) for t in tokenized) / max(1, n_docs)
    df: Dict[str, int] = {}
    for toks in tokenized:
        for term in set(toks):
            df[term] = df.get(term, 0) + 1
    scored: List[Dict[str, Any]] = []
    for (cid, doc, meta), toks in zip(docs_raw, tokenized):
        dl = len(toks)
        if dl == 0:
            continue
        tf_map: Dict[str, int] = {}
        for t in toks:
            tf_map[t] = tf_map.get(t, 0) + 1
        score = 0.0
        for qt in set(q_terms):
            tf = tf_map.get(qt, 0)
            if tf == 0:
                continue
            idf = math.log((n_docs - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5) + 1.0)
            score += idf * (tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * dl / max(1.0, avgdl)))
        if score > 0.0:
            scored.append(
                {
                    "id": cid,
                    "text": doc,
                    "metadata": meta,
                    "distance": round(1.0 / (1.0 + score), 6),
                    "bm25_score": round(score, 6),
                }
            )
    scored.sort(key=lambda item: item["distance"])
    return scored[: max(1, n_results)]


def _run_query(
    collection,
    query: str,
    n_results: int,
    where: Optional[Dict[str, Any]],
    search_method: str = "hybrid",
) -> List[Dict[str, Any]]:
    count = collection.count()
    if count == 0:
        return []
    method = (search_method or "hybrid").lower()
    if method == "bm25":
        return _bm25_local_search(collection, query, min(n_results, count), where)

    candidate_k = min(n_results, count) if method == "vector" else min(max(n_results * 10, 30), count)
    params: Dict[str, Any] = {"query_texts": [query], "n_results": candidate_k}
    if where:
        params["where"] = where
    result = collection.query(**params)
    docs = (result.get("documents") or [[]])[0]
    metas = (result.get("metadatas") or [[]])[0]
    dists = (result.get("distances") or [[]])[0]
    ids = (result.get("ids") or [[]])[0]

    if method == "vector":
        return [
            {"id": cid, "text": doc, "metadata": meta or {}, "distance": round(float(dist), 6)}
            for cid, doc, meta, dist in zip(ids, docs, metas, dists)
        ][: min(n_results, count)]

    q_lower = query.lower()
    q_terms = _extract_query_terms(query)

    by_id: Dict[str, Dict[str, Any]] = {}
    for cid, doc, meta, dist in zip(ids, docs, metas, dists):
        meta_dict = meta or {}
        bonus = _lexical_bonus(q_lower, q_terms, doc, meta_dict)
        base_d = min(float(dist), 0.90) if bonus >= 0.25 else float(dist)
        adj_dist = float(dist) if float(dist) == 0.0 else max(0.0001, round(base_d / (1.0 + bonus * 2.5), 6))
        by_id[cid] = {"id": cid, "text": doc, "metadata": meta_dict, "distance": adj_dist}

    # Hybrid lexical scan menggunakan cache memori agar subbab Bahasa Indonesia selalu tertangkap (<1ms)
    if q_terms and count <= 5000:
        try:
            all_data = _get_cached_collection_data(collection)
            for cid, doc, meta in zip(
                all_data.get("ids") or [],
                all_data.get("documents") or [],
                all_data.get("metadatas") or [],
            ):
                if cid in by_id:
                    continue
                meta_dict = meta or {}
                if not _matches_where(meta_dict, where):
                    continue
                bonus = _lexical_bonus(q_lower, q_terms, doc, meta_dict)
                if bonus >= 0.25:
                    adj_dist = max(0.0001, round(0.90 / (1.0 + bonus * 2.5), 6))
                    by_id[cid] = {"id": cid, "text": doc, "metadata": meta_dict, "distance": adj_dist}
        except Exception:
            pass

    ranked = sorted(by_id.values(), key=lambda item: item["distance"])
    return ranked[: min(n_results, count)]


def query_knowledge_chromadb(
    query: str,
    grade: Optional[Any] = None,
    is_advanced: Optional[bool] = None,
    n_results: int = 3,
    user_id: Optional[int] = None,
    strict_grade: bool = False,
    client=None,
    collection=None,
    search_method: str = "hybrid",
    use_reranking: bool = False,
) -> List[Dict[str, Any]]:
    """
    Pencarian kurikulum pada OpenSearch adapter (Module 18 BM25, Module 19 Hybrid, Module 20 Reranking).

    - grade         : menerima 'Kelas 10' / 'X' / '10' (dinormalisasi). Kosong => tanpa filter kelas.
    - strict_grade  : False (default) => chunk sesuai kelas diprioritaskan, sisa slot diisi chunk kelas
                      lain bila kurang (mis. Logika Matematika kelas 'Tambahan'). True => hanya kelas itu.
    - user_id       : bila diberikan, dokumen unggahan milik pengguna tsb ikut dicari.
    - search_method : 'hybrid' (default, Mod 19), 'vector' (Mod 13), atau 'bm25' (Mod 18, tanpa embedding).
    - use_reranking : True => ambil kandidat pool lebih besar (20) lalu sortir ulang via Cross-Encoder (Mod 20).
    Mengembalikan [{'id','text','metadata','distance','matched_grade'}] diurutkan: kelas cocok dahulu,
    lalu jarak terkecil (atau skor rerank tertinggi). Tidak pernah melempar exception.
    """
    if not query or not query.strip() or chromadb is None:
        return []
    if collection is None and INDEX_STATUS["state"] == "indexing":
        return []  # index belum lengkap -> biarkan pemanggil memakai fallback keyword
    try:
        reranker_instance = None
        if use_reranking:
            try:
                from app.reranker import get_reranker

                reranker_instance = get_reranker()
            except Exception:
                reranker_instance = None
        do_rerank = reranker_instance is not None
        fetch_k = max(20, n_results) if do_rerank else n_results

        coll = collection or get_knowledge_collection(client)
        grade_value = normalize_grade(grade)
        extra: List[Dict[str, Any]] = []
        if is_advanced is not None:
            extra.append({"tingkat_lanjut": bool(is_advanced)})

        hits: List[Dict[str, Any]] = []
        if grade_value:
            hits = _run_query(coll, query, fetch_k, _and([{"kelas": grade_value}] + extra), search_method=search_method)
            for hit in hits:
                hit["matched_grade"] = True
        if not grade_value or (not strict_grade and len(hits) < fetch_k):
            seen = {h["id"] for h in hits}
            for hit in _run_query(coll, query, fetch_k, _and(extra), search_method=search_method):
                if hit["id"] not in seen and len(hits) < fetch_k:
                    hit["matched_grade"] = not grade_value
                    hits.append(hit)

        if user_id is not None and collection is None:
            try:
                uploads = get_upload_collection(client)
                for hit in _run_query(uploads, query, fetch_k, {"uploaded_by": int(user_id)}, search_method=search_method):
                    hit["matched_grade"] = True
                    hits.append(hit)
            except Exception as upload_exc:
                print(f"[ChromaDB Upload Retrieval Warning] {upload_exc}")

        if do_rerank and hits:
            try:
                return reranker_instance.rerank(query, hits, top_k=n_results)
            except Exception:
                pass

        hits.sort(key=lambda h: (0 if h.get("matched_grade", True) else 1, h["distance"]))
        return hits[:n_results]
    except Exception as exc:
        print(f"[ChromaDB Retrieval Warning] Gagal query vektor: {exc}")
        return []


# ------------------------------------------------------------------------------
# STATISTIK & DAFTAR TOPIK (untuk Data Scientist, ML Engineer, dan sinkronisasi UI)
# ------------------------------------------------------------------------------

def get_knowledge_stats(client=None) -> Dict[str, Any]:
    stats: Dict[str, Any] = {
        "index_state": INDEX_STATUS["state"],
        "index_detail": INDEX_STATUS["detail"],
        "chromadb_available": chromadb is not None,
        "curriculum_chunks": 0,
        "upload_chunks": 0,
        "by_kelas": {},
        "advanced_chunks": 0,
        "manifest": _read_manifest().get(KNOWLEDGE_COLLECTION_NAME, {}),
    }
    if chromadb is None:
        return stats
    try:
        client = client or get_chroma_client()
        coll = get_knowledge_collection(client)
        stats["curriculum_chunks"] = coll.count()
        stats["upload_chunks"] = get_upload_collection(client).count()
        if stats["curriculum_chunks"]:
            for meta in coll.get(include=["metadatas"]).get("metadatas") or []:
                kelas = meta.get("kelas", "?")
                stats["by_kelas"][kelas] = stats["by_kelas"].get(kelas, 0) + 1
                if meta.get("tingkat_lanjut"):
                    stats["advanced_chunks"] += 1
    except Exception as exc:
        stats["error"] = str(exc)
    return stats


def list_curriculum_topics(client=None) -> Dict[str, List[Dict[str, Any]]]:
    """Daftar bab per kelas sesuai isi index, mis. {'10': [{'bab': 'Eksponen dan Logaritma', ...}]}."""
    topics: Dict[str, Dict[str, Dict[str, Any]]] = {}
    if chromadb is None:
        return {}
    try:
        coll = get_knowledge_collection(client or get_chroma_client())
        if coll.count() == 0:
            return {}
        for meta in coll.get(include=["metadatas"]).get("metadatas") or []:
            kelas = meta.get("kelas", "Umum")
            bab = meta.get("bab", "")
            topics.setdefault(kelas, {}).setdefault(bab, {
                "bab": bab,
                "mapel": meta.get("mapel"),
                "tingkat_lanjut": bool(meta.get("tingkat_lanjut")),
                "source_file": meta.get("source_file"),
            })
    except Exception as exc:
        print(f"[OpenSearch] Gagal membaca daftar topik: {exc}")
        return {}
    return {kelas: list(items.values()) for kelas, items in sorted(topics.items())}


# Nama kanonik OpenSearch (tanpa ChromaDB)
opensearch_available = chromadb_available
get_opensearch_client = get_chroma_client
reset_opensearch_clients = reset_chroma_clients
index_curriculum_to_opensearch = index_curriculum_to_chromadb
ensure_opensearch_indexed = ensure_chromadb_indexed
query_knowledge_opensearch = query_knowledge_chromadb
