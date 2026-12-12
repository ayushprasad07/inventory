"""
Per-store FAISS vector store (IndexFlatIP).

Indices are strictly isolated per store:
  backend/data/faiss/{store_id}.index
  backend/data/faiss/{store_id}.meta.json
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from app.rag.embeddings import EMBEDDING_DIM, embed_texts

FAISS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "faiss"
FAISS_DIR.mkdir(parents=True, exist_ok=True)


def _paths(store_id: str, base_dir: Path | None = None) -> tuple[Path, Path]:
    root = base_dir or FAISS_DIR
    root.mkdir(parents=True, exist_ok=True)
    sid = str(store_id)
    return root / f"{sid}.index", root / f"{sid}.meta.json"


def load_store_index(
    store_id: str,
    base_dir: Path | None = None,
) -> tuple[faiss.IndexFlatIP, list[dict[str, Any]]]:
    idx_path, meta_path = _paths(store_id, base_dir)
    if idx_path.exists() and meta_path.exists():
        index = faiss.read_index(str(idx_path))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return index, meta
    return faiss.IndexFlatIP(EMBEDDING_DIM), []


def save_store_index(
    store_id: str,
    index: faiss.IndexFlatIP,
    meta: list[dict[str, Any]],
    base_dir: Path | None = None,
) -> None:
    idx_path, meta_path = _paths(store_id, base_dir)
    faiss.write_index(index, str(idx_path))
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def add_document_chunks(
    store_id: str,
    chunks: list[str],
    doc_id: str | None = None,
    supplier_id: str | None = None,
    filename: str | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Embed chunks and append to the store-isolated FAISS index."""
    if not chunks:
        return {"doc_id": doc_id or str(uuid.uuid4()), "chunks_added": 0}

    did = doc_id or str(uuid.uuid4())
    index, meta = load_store_index(store_id, base_dir)
    vectors = embed_texts(chunks)
    if vectors.shape[0] > 0:
        index.add(np.asarray(vectors, dtype=np.float32))

    start_chunk_id = len(meta)
    for i, txt in enumerate(chunks):
        meta.append({
            "doc_id": did,
            "store_id": str(store_id),
            "supplier_id": str(supplier_id) if supplier_id else None,
            "filename": filename,
            "chunk_id": start_chunk_id + i,
            "text": txt,
        })

    save_store_index(store_id, index, meta, base_dir)
    return {"doc_id": did, "chunks_added": len(chunks)}


def list_store_documents(
    store_id: str,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    _, meta = load_store_index(store_id, base_dir)
    docs: dict[str, dict[str, Any]] = {}
    for m in meta:
        if m.get("store_id") != str(store_id):
            continue
        did = m["doc_id"]
        if did not in docs:
            docs[did] = {
                "doc_id": did,
                "filename": m.get("filename"),
                "supplier_id": m.get("supplier_id"),
                "chunks": 0,
            }
        docs[did]["chunks"] += 1
    return list(docs.values())
