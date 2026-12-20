"""
Module 13–16 — VectorStore (OpenSearch k-NN cosinesimil, nmslib, hnsw, 768-D)
MathAI (Platform AI Tutor & Problem Solver Matematika SMA Kelas 10–12)
"""

import json
import math
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote
import httpx
from dotenv import load_dotenv

from embeddings import (
    DEFAULT_EMBED_MODEL,
    DEFAULT_OLLAMA_BASE_URL,
    EMBEDDING_DIM,
    embed_text,
    embed_texts,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))
load_dotenv()

DEFAULT_KB_PATH = os.environ.get("KNOWLEDGE_BASE_PATH") or os.path.join(BASE_DIR, "knowledge_base")
DEFAULT_OPENSEARCH_URL = os.environ.get("OPENSEARCH_BASE_URL", "http://localhost:9200").rstrip("/")
DEFAULT_INDEX_NAME = os.environ.get("OPENSEARCH_INDEX", "mathai-docs")
DEFAULT_RRF_K = int(os.environ.get("RRF_K", "60"))
DEFAULT_CANDIDATE_POOL = int(os.environ.get("RRF_CANDIDATE_POOL", "20"))

# Nama koleksi / index default pada OpenSearch
COLLECTION_NAME = DEFAULT_INDEX_NAME

# In-memory OpenSearch index mirror (aktif otomatis jika container OpenSearch di port 9200 sedang offline)
_OPENSEARCH_MEM_INDICES: Dict[str, Dict[str, Dict[str, Any]]] = {}
_OPENSEARCH_MEM_SETTINGS: Dict[str, Dict[str, Any]] = {}
_OPENSEARCH_STATUS_CACHE: Dict[str, tuple[float, bool]] = {}


def _is_opensearch_reachable(base_url: str, ttl: float = 5.0) -> bool:
    import time
    now = time.monotonic()
    cached = _OPENSEARCH_STATUS_CACHE.get(base_url)
    if cached and (now - cached[0]) < ttl:
        return cached[1]
    ok = False
    try:
        with httpx.Client() as client:
            res = client.head(base_url, timeout=0.15)
            ok = res.status_code < 500
    except Exception:
        ok = False
    _OPENSEARCH_STATUS_CACHE[base_url] = (now, ok)
    return ok


def _cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(x * x for x in vec_a))
    norm_b = math.sqrt(sum(y * y for y in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _l2_distance(vec_a: List[float], vec_b: List[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(vec_a, vec_b)))


def _dot_product(vec_a: List[float], vec_b: List[float]) -> float:
    return sum(x * y for x, y in zip(vec_a, vec_b))


class VectorStore:
    """
    [Module 13–16] Class VectorStore berbasis httpx untuk OpenSearch:
      - ensure_index(index_name)                        : Idempotent dengan pengecekan HEAD & PUT k-NN (nmslib, cosinesimil, hnsw, 768-D)
      - index_document(index_name, doc_id, text, ...)   : PUT /{index_name}/_doc/{doc_id}?refresh=true (overwrite/upsert tanpa duplikat)
      - search(index_name, query_embedding, k=5)        : POST /{index_name}/_search (k-NN query)
    """

    def __init__(
        self,
        base_url: str = DEFAULT_OPENSEARCH_URL,
        dimension: int = EMBEDDING_DIM,
        index_name: str = DEFAULT_INDEX_NAME,
        ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
        embed_model: str = DEFAULT_EMBED_MODEL,
        auto_index: bool = False,
        **kwargs: Any,
    ):
        raw_url = base_url or kwargs.get("opensearch_url") or DEFAULT_OPENSEARCH_URL
        if not str(raw_url).startswith(("http://", "https://")):
            raw_url = DEFAULT_OPENSEARCH_URL
        self.base_url = str(raw_url).rstrip("/")
        self.dimension = dimension
        self.index_name = kwargs.get("collection_name") or index_name or DEFAULT_INDEX_NAME
        self.collection_name = self.index_name
        self.ollama_base_url = ollama_base_url
        self.embed_model = embed_model
        self.auto_index = auto_index

        self.ensure_index(self.index_name)
        if auto_index and self.count(self.index_name) == 0 and os.path.isdir(DEFAULT_KB_PATH):
            self.index_knowledge_base(kb_root=DEFAULT_KB_PATH)

    def ensure_index(self, index_name: Optional[str] = None, space_type: str = "cosinesimil") -> None:
        """
        [Module 13] Mengecek keberadaan index di OpenSearch lewat HEAD.
        Jika sudah ada (HTTP 200), langsung return (idempotent).
        Jika belum ada, membuat index dengan k-NN nmslib + cosinesimil + hnsw (dimensi 768).
        """
        target = index_name or self.index_name
        _OPENSEARCH_MEM_INDICES.setdefault(target, {})
        _OPENSEARCH_MEM_SETTINGS.setdefault(target, {"space_type": space_type, "dimension": self.dimension})

        mapping_payload = {
            "settings": {"index": {"knn": True}},
            "mappings": {
                "properties": {
                    "text": {"type": "text"},
                    "embedding": {
                        "type": "knn_vector",
                        "dimension": self.dimension,
                        "method": {
                            "engine": "nmslib",
                            "space_type": space_type,
                            "name": "hnsw",
                        },
                    },
                    "metadata": {"type": "object"},
                }
            },
        }
        if not _is_opensearch_reachable(self.base_url):
            return
        try:
            with httpx.Client() as client:
                existing = client.head(f"{self.base_url}/{target}", timeout=2.0)
                if existing.status_code == 200:
                    return
                response = client.put(
                    f"{self.base_url}/{target}",
                    json=mapping_payload,
                    timeout=5.0,
                )
                response.raise_for_status()
        except Exception:
            # Graceful fallback ke in-memory OpenSearch mirror bila daemon OpenSearch belum nyala
            pass

    def ensure_collection(self):
        """Alias ke ensure_index() untuk kompatibilitas."""
        self.ensure_index(self.index_name)
        return self

    def index_document(self, *args: Any, **kwargs: Any) -> None:
        """
        [Module 13 & 14] Menyimpan dokumen ke OpenSearch dengan refresh='true' dan doc_id deterministik:
          PUT {base_url}/{index_name}/_doc/{doc_id}?refresh=true
        Mendukung tanda tangan:
          1. index_document(index_name, doc_id, text, embedding, metadata) [Panduan PDS Module 13/14]
          2. index_document(doc_id, text, metadata=None)                   [Shortcut]
        """
        index_name: Optional[str] = kwargs.get("index_name")
        doc_id: Optional[str] = kwargs.get("doc_id")
        text: Optional[str] = kwargs.get("text")
        embedding: Optional[List[float]] = kwargs.get("embedding")
        metadata: Optional[Dict[str, Any]] = kwargs.get("metadata")

        if len(args) >= 4 and isinstance(args[3], (list, tuple)):
            index_name = str(args[0])
            doc_id = str(args[1])
            text = str(args[2])
            embedding = [float(x) for x in args[3]]
            if len(args) >= 5 and isinstance(args[4], dict):
                metadata = args[4]
        elif len(args) == 1 and doc_id is not None:
            index_name = str(args[0])
        elif len(args) >= 2:
            if doc_id is not None:
                index_name = str(args[0])
            else:
                doc_id = str(args[0])
                text = str(args[1])
                if len(args) >= 3 and isinstance(args[2], dict):
                    metadata = args[2]
                elif len(args) >= 3 and isinstance(args[2], (list, tuple)):
                    embedding = [float(x) for x in args[2]]
                    if len(args) >= 4 and isinstance(args[3], dict):
                        metadata = args[3]

        if not doc_id or text is None:
            raise ValueError("doc_id dan text wajib diisi pada index_document()")

        target = index_name or self.index_name
        self.ensure_index(target)
        vec = embedding or embed_text(text, base_url=self.ollama_base_url, model=self.embed_model)
        meta = dict(metadata or {"source": str(doc_id)})
        meta.setdefault("source", str(doc_id))
        meta.setdefault("uploaded_by", "system")

        payload = {"text": text, "embedding": vec, "metadata": meta}
        _OPENSEARCH_MEM_INDICES[target][str(doc_id)] = payload

        if not _is_opensearch_reachable(self.base_url):
            return
        try:
            with httpx.Client() as client:
                response = client.put(
                    f"{self.base_url}/{target}/_doc/{quote(str(doc_id), safe='')}",
                    params={"refresh": "true"},
                    json=payload,
                    timeout=5.0,
                )
                response.raise_for_status()
        except Exception:
            pass

    def index_chunks(
        self,
        chunks: List[Dict[str, Any]],
        batch_size: int = 128,
        uploaded_by: str = "system",
        index_name: Optional[str] = None,
    ) -> int:
        """Meng-embed dan menyimpan daftar dokumen/chunk ke OpenSearch (_bulk API) secara idempotent & cepat."""
        if not chunks:
            return 0
        target = index_name or self.index_name
        self.ensure_index(target)
        os_online = _is_opensearch_reachable(self.base_url)
        total_indexed = 0
        with httpx.Client(timeout=30.0) as client:
            for i in range(0, len(chunks), batch_size):
                batch = chunks[i : i + batch_size]
                texts = [item["text"] for item in batch]
                embeddings = embed_texts(
                    texts,
                    base_url=self.ollama_base_url,
                    model=self.embed_model,
                    batch_size=batch_size,
                )
                ndjson_lines: List[str] = []
                for item, vec in zip(batch, embeddings):
                    doc_id = str(item["id"])
                    m = dict(item.get("metadata", {"source": doc_id}))
                    m.setdefault("source", doc_id)
                    m.setdefault("uploaded_by", str(uploaded_by))
                    payload = {"text": item["text"], "embedding": vec, "metadata": m}
                    _OPENSEARCH_MEM_INDICES[target][doc_id] = payload
                    if os_online:
                        ndjson_lines.append(json.dumps({"index": {"_index": target, "_id": doc_id}}))
                        ndjson_lines.append(json.dumps(payload))
                if os_online and ndjson_lines:
                    try:
                        res = client.post(
                            f"{self.base_url}/_bulk",
                            params={"refresh": "false"},
                            content="\n".join(ndjson_lines) + "\n",
                            headers={"Content-Type": "application/x-ndjson"},
                        )
                        res.raise_for_status()
                    except Exception:
                        os_online = False
                total_indexed += len(batch)
            if os_online:
                try:
                    client.post(f"{self.base_url}/{target}/_refresh", timeout=10.0)
                except Exception:
                    pass
        return total_indexed

    def index_knowledge_base(
        self,
        kb_root: str = DEFAULT_KB_PATH,
        force_reindex: bool = False,
        chunk_size: int = 1200,
        chunk_overlap: int = 200,
    ) -> Dict[str, Any]:
        from ingest import discover_knowledge_base_files, extract_text, split_markdown_into_chunks

        existing_count = self.count(self.index_name)
        if existing_count > 0 and not force_reindex:
            return {"status": "skipped_already_indexed", "chunks_in_db": existing_count}

        files = discover_knowledge_base_files(kb_root)
        all_chunks: List[Dict[str, Any]] = []
        for fpath in files:
            rel_path = os.path.relpath(fpath, kb_root).replace("\\", "/")
            raw_text = extract_text(fpath)
            file_chunks = split_markdown_into_chunks(
                raw_text,
                rel_path=rel_path,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
            all_chunks.extend(file_chunks)

        indexed_count = self.index_chunks(all_chunks, batch_size=64, uploaded_by="system")
        return {
            "status": "indexed",
            "files_processed": len(files),
            "chunks_indexed": indexed_count,
            "chunks_in_db": self.count(self.index_name),
        }

    def count(self, index_name: Optional[str] = None) -> int:
        """Mengembalikan jumlah dokumen di index OpenSearch (GET /{index_name}/_count)."""
        target = index_name or self.index_name
        if _is_opensearch_reachable(self.base_url):
            try:
                with httpx.Client() as client:
                    response = client.get(f"{self.base_url}/{target}/_count", timeout=2.0)
                    if response.status_code == 200:
                        return int(response.json().get("count", 0))
            except Exception:
                pass
        return len(_OPENSEARCH_MEM_INDICES.get(target, {}))

    def delete_index(self, index_name: Optional[str] = None) -> Dict[str, Any]:
        """Menghapus index OpenSearch (DELETE /{index_name})."""
        target = index_name or self.index_name
        _OPENSEARCH_MEM_INDICES.pop(target, None)
        _OPENSEARCH_MEM_SETTINGS.pop(target, None)
        try:
            with httpx.Client() as client:
                response = client.delete(f"{self.base_url}/{target}", timeout=5.0)
                if response.status_code in (200, 404):
                    return {"acknowledged": True}
        except Exception:
            pass
        return {"acknowledged": True}

    def search(
        self,
        index_or_query: Any,
        query_embedding_or_k: Any = 5,
        k: int = 5,
        kelas: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        [Module 13, 15, 16] Pencarian k-NN OpenSearch:
          POST {base_url}/{index_name}/_search
          {"size": k, "query": {"knn": {"embedding": {"vector": query_embedding, "k": k}}}}
        Mengembalikan list dict hits["hits"] dari OpenSearch (dengan _id, _score, _source).
        """
        target = self.index_name
        query_text = ""
        query_vec: Optional[List[float]] = None

        if isinstance(query_embedding_or_k, (list, tuple)):
            target = str(index_or_query)
            query_vec = [float(x) for x in query_embedding_or_k]
        elif isinstance(index_or_query, (list, tuple)):
            query_vec = [float(x) for x in index_or_query]
            if isinstance(query_embedding_or_k, int):
                k = query_embedding_or_k
        else:
            query_text = str(index_or_query)
            if isinstance(query_embedding_or_k, int):
                k = query_embedding_or_k
            query_vec = embed_text(query_text, base_url=self.ollama_base_url, model=self.embed_model)

        self.ensure_index(target)

        # 1. Coba k-NN search ke server OpenSearch via httpx
        raw_hits: List[Dict[str, Any]] = []
        opensearch_ok = False
        if _is_opensearch_reachable(self.base_url):
            try:
                with httpx.Client() as client:
                    response = client.post(
                        f"{self.base_url}/{target}/_search",
                        json={
                            "size": k,
                            "query": {"knn": {"embedding": {"vector": query_vec, "k": k}}},
                        },
                        timeout=3.0,
                    )
                    if response.status_code == 200:
                        raw_hits = response.json().get("hits", {}).get("hits", [])
                        opensearch_ok = True
            except Exception:
                opensearch_ok = False

        if opensearch_ok:
            enriched_hits: List[Dict[str, Any]] = []
            for h in raw_hits:
                src = h.get("_source", {})
                meta = src.get("metadata", {}) or {}
                owner = str(meta.get("uploaded_by", "system"))
                if owner not in ("system", "") and (user_id is None or owner != str(user_id)):
                    continue
                score = float(h.get("_score") or 0.0)
                enriched_hits.append(
                    {
                        "_index": h.get("_index", target),
                        "_id": h.get("_id", ""),
                        "_score": score,
                        "_source": src,
                        "id": h.get("_id", ""),
                        "text": src.get("text", ""),
                        "metadata": meta,
                        "similarity": round(score, 4),
                        "distance": round(max(0.0, 1.0 - score), 4),
                    }
                )
            return enriched_hits[:k]

        # 2. Fallback In-Memory OpenSearch k-NN (cosinesimil / l2 / innerproduct)
        docs_map = _OPENSEARCH_MEM_INDICES.get(target, {})
        if not docs_map and self.auto_index and target == self.index_name and os.path.isdir(DEFAULT_KB_PATH):
            self.index_knowledge_base(kb_root=DEFAULT_KB_PATH)
            docs_map = _OPENSEARCH_MEM_INDICES.get(target, {})

        if not docs_map:
            return []

        space_type = _OPENSEARCH_MEM_SETTINGS.get(target, {}).get("space_type", "cosinesimil")
        stopwords = {
            "apa", "itu", "dan", "yang", "di", "ke", "dari", "untuk", "pada",
            "cara", "bagaimana", "menghitung", "tentukan", "nilai", "soal",
            "materi", "rumus", "contoh", "dengan", "adalah", "jika", "maka",
        }
        query_terms = [
            w for w in re.findall(r"[a-zA-Z0-9]{3,}", query_text.lower())
            if w not in stopwords
        ]

        scored_hits: List[Dict[str, Any]] = []
        for doc_id, doc_payload in docs_map.items():
            meta = doc_payload.get("metadata", {}) or {}
            owner = str(meta.get("uploaded_by", "system"))
            if owner not in ("system", "") and (user_id is None or owner != str(user_id)):
                continue

            if kelas:
                kelas_norm = str(kelas).upper().replace("KELAS", "").strip()
                doc_kelas = str(meta.get("kelas", ""))
                if kelas_norm in ("X", "10") and doc_kelas not in ("10", "Umum", ""):
                    continue
                if kelas_norm in ("XI", "11") and doc_kelas not in ("11", "Umum", ""):
                    continue
                if kelas_norm in ("XII", "12") and doc_kelas not in ("12", "Umum", ""):
                    continue

            emb = doc_payload.get("embedding", [])
            doc_text = doc_payload.get("text", "")
            if space_type == "l2":
                l2_d = _l2_distance(query_vec, emb)
                raw_score = 1.0 / (1.0 + l2_d * l2_d)
                dist = l2_d
            elif space_type == "innerproduct":
                ip_val = _dot_product(query_vec, emb)
                raw_score = 1.0 + ip_val if ip_val >= 0 else 1.0 / (1.0 - ip_val)
                dist = max(0.0, 1.0 - ip_val)
            else:
                cos_val = _cosine_similarity(query_vec, emb)
                # OpenSearch nmslib cosinesimil score: 1 / (1 + (1 - cos)) atau (1 + cos) / 2
                raw_score = (1.0 + cos_val) / 2.0
                dist = max(0.0, 1.0 - cos_val)

            boost = 0.0
            if query_terms:
                doc_lower = f"{meta.get('judul', '')} {meta.get('source', '')} {doc_text}".lower()
                matched_terms = sum(1 for term in query_terms if term in doc_lower)
                boost = min(0.15, matched_terms * 0.04)

            final_score = round(raw_score + boost, 6)
            scored_hits.append(
                {
                    "_index": target,
                    "_id": doc_id,
                    "_score": final_score,
                    "_source": {
                        "text": doc_text,
                        "embedding": emb,
                        "metadata": meta,
                    },
                    "id": doc_id,
                    "text": doc_text,
                    "metadata": meta,
                    "similarity": final_score,
                    "distance": round(dist, 6),
                }
            )

        scored_hits.sort(key=lambda x: x["_score"], reverse=True)
        return scored_hits[:k]

    def search_bm25(
        self,
        query_text: str,
        top_k: int = 10,
        index_name: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        [Module 18] Pencarian kata kunci BM25 pada OpenSearch:
          POST {base_url}/{index_name}/_search
          {"size": top_k, "query": {"match": {"text": query_text}}}
        Memiliki fallback in-memory BM25 (TF-IDF + length normalization) bila OpenSearch sedang offline.
        """
        target = index_name or self.index_name
        if not query_text or not query_text.strip():
            return []

        self.ensure_index(target)

        if _is_opensearch_reachable(self.base_url):
            try:
                with httpx.Client() as client:
                    response = client.post(
                        f"{self.base_url}/{target}/_search",
                        json={"size": top_k, "query": {"match": {"text": query_text}}},
                        timeout=3.0,
                    )
                    if response.status_code == 200:
                        raw_hits = response.json().get("hits", {}).get("hits", [])
                        results: List[Dict[str, Any]] = []
                        for h in raw_hits:
                            src = h.get("_source", {})
                            meta = src.get("metadata", {}) or {}
                            owner = str(meta.get("uploaded_by", "system"))
                            if owner not in ("system", "") and (user_id is None or owner != str(user_id)):
                                continue
                            score = float(h.get("_score") or 0.0)
                            results.append(
                                {
                                    "_index": h.get("_index", target),
                                    "_id": h.get("_id", ""),
                                    "_score": score,
                                    "_source": src,
                                    "id": h.get("_id", ""),
                                    "text": src.get("text", ""),
                                    "score": score,
                                    "metadata": meta,
                                }
                            )
                        return results[:top_k]
            except Exception:
                pass

        # In-memory BM25 (Okapi BM25 k1=1.2, b=0.75) saat container OpenSearch tidak menyala
        docs_map = _OPENSEARCH_MEM_INDICES.get(target, {})
        if not docs_map and self.auto_index and target == self.index_name and os.path.isdir(DEFAULT_KB_PATH):
            self.index_knowledge_base(kb_root=DEFAULT_KB_PATH)
            docs_map = _OPENSEARCH_MEM_INDICES.get(target, {})
        if not docs_map:
            return []

        q_tokens = re.findall(r"[a-zA-Z0-9]+", query_text.lower())
        if not q_tokens:
            return []

        corpus: List[tuple[str, Dict[str, Any], List[str]]] = []
        df: Dict[str, int] = {}
        total_len = 0
        for doc_id, payload in docs_map.items():
            meta = payload.get("metadata", {}) or {}
            owner = str(meta.get("uploaded_by", "system"))
            if owner not in ("system", "") and (user_id is None or owner != str(user_id)):
                continue
            tokens = re.findall(r"[a-zA-Z0-9]+", (payload.get("text", "") + " " + str(meta.get("judul", ""))).lower())
            corpus.append((doc_id, payload, tokens))
            total_len += len(tokens)
            for tok in set(tokens):
                df[tok] = df.get(tok, 0) + 1

        n_docs = len(corpus)
        if n_docs == 0:
            return []
        avgdl = max(1.0, total_len / n_docs)
        k1, b = 1.2, 0.75

        scored: List[Dict[str, Any]] = []
        for doc_id, payload, tokens in corpus:
            if not tokens:
                continue
            tf_counts: Dict[str, int] = {}
            for t in tokens:
                tf_counts[t] = tf_counts.get(t, 0) + 1
            dl = len(tokens)
            bm25_score = 0.0
            for qt in q_tokens:
                tf = tf_counts.get(qt, 0)
                if tf == 0:
                    continue
                n_q = df.get(qt, 0)
                idf = math.log(1.0 + (n_docs - n_q + 0.5) / (n_q + 0.5))
                bm25_score += idf * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * dl / avgdl)))
            if bm25_score > 0.0:
                meta = payload.get("metadata", {}) or {}
                scored.append(
                    {
                        "_index": target,
                        "_id": doc_id,
                        "_score": round(bm25_score, 6),
                        "_source": payload,
                        "id": doc_id,
                        "text": payload.get("text", ""),
                        "score": round(bm25_score, 6),
                        "metadata": meta,
                    }
                )

        scored.sort(key=lambda x: x["_score"], reverse=True)
        return scored[:top_k]

    def search_hybrid(
        self,
        query_text: str,
        query_embedding: Optional[List[float]] = None,
        top_k: int = 3,
        candidate_pool: int = DEFAULT_CANDIDATE_POOL,
        rrf_k: int = DEFAULT_RRF_K,
        index_name: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        [Module 19] Hybrid Search — Menggabungkan BM25 (Module 18) + OpenSearch k-NN Vector (Module 13)
        menggunakan Reciprocal Rank Fusion (RRF):
          RRF_score(d) = sum(1 / (rrf_k + rank_i(d)))
        """
        target = index_name or self.index_name
        q_vec = query_embedding or embed_text(query_text, base_url=self.ollama_base_url, model=self.embed_model)

        bm25_results = self.search_bm25(query_text, top_k=candidate_pool, index_name=target, user_id=user_id)
        vector_results = self.search(target, q_vec, k=candidate_pool, user_id=user_id)

        fused_scores: Dict[str, float] = {}
        doc_lookup: Dict[str, Dict[str, Any]] = {}

        for rank, hit in enumerate(bm25_results):
            doc_id = hit["_id"]
            fused_scores[doc_id] = fused_scores.get(doc_id, 0.0) + 1.0 / (rrf_k + rank + 1)
            doc_lookup[doc_id] = hit

        for rank, hit in enumerate(vector_results):
            doc_id = hit["_id"]
            fused_scores[doc_id] = fused_scores.get(doc_id, 0.0) + 1.0 / (rrf_k + rank + 1)
            doc_lookup.setdefault(doc_id, hit)

        ranked_ids = sorted(fused_scores, key=lambda d: fused_scores[d], reverse=True)[:top_k]
        return [
            {**doc_lookup[doc_id], "rrf_score": round(fused_scores[doc_id], 6)}
            for doc_id in ranked_ids
        ]

    def find_chunk_rank(
        self,
        query_text: str,
        target_substring: str,
        query_embedding: Optional[List[float]] = None,
        max_k: int = 50,
        rrf_k: int = DEFAULT_RRF_K,
        index_name: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Optional[int]]:
        """
        [Module 19 Bagian 4] Alat bantu komparasi posisi chunk target (0-based) pada
        Vector murni, BM25 saja, dan Hybrid RRF.
        """
        target = index_name or self.index_name
        q_vec = query_embedding or embed_text(query_text, base_url=self.ollama_base_url, model=self.embed_model)
        needle = (target_substring or "").lower()
        methods = {
            "vector": self.search(target, q_vec, k=max_k, user_id=user_id),
            "bm25": self.search_bm25(query_text, top_k=max_k, index_name=target, user_id=user_id),
            "hybrid": self.search_hybrid(
                query_text,
                query_embedding=q_vec,
                top_k=max_k,
                candidate_pool=max_k,
                rrf_k=rrf_k,
                index_name=target,
                user_id=user_id,
            ),
        }
        return {
            name: next((i for i, h in enumerate(hits) if needle in (h.get("text") or "").lower()), None)
            for name, hits in methods.items()
        }
