"""Per-store document chunk retriever."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from app.rag.embeddings import embed_query
from app.rag.vector_store import load_store_index


def retrieve(
    query: str,
    store_id: str,
    top_k: int = 5,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Load the per-store FAISS index, embed query, and return top-k scoped chunks."""
    index, meta = load_store_index(str(store_id), base_dir)
    if index.ntotal == 0 or not meta:
        return []

    q_vec = embed_query(query).reshape(1, -1).astype(np.float32)
    k = min(int(top_k), index.ntotal)
    scores, indices = index.search(q_vec, k)

    results: list[dict[str, Any]] = []
    for score, idx in zip(scores[0], indices[0]):
        if idx < 0 or idx >= len(meta):
            continue
        item = meta[idx]
        if item.get("store_id") != str(store_id):
            continue
        results.append({
            "text": item["text"],
            "doc_id": item["doc_id"],
            "supplier_id": item.get("supplier_id"),
            "filename": item.get("filename"),
            "chunk_id": item["chunk_id"],
            "score": round(float(score), 4),
        })
    return results
