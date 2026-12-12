"""Token-based text chunker (512-token chunks, 50-token overlap)."""
from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"\S+")


def chunk_text(
    text: str,
    chunk_tokens: int = 512,
    overlap_tokens: int = 50,
) -> list[str]:
    tokens = _TOKEN_RE.findall(text or "")
    if not tokens:
        return []
    if len(tokens) <= chunk_tokens:
        return [" ".join(tokens)]

    step = max(1, chunk_tokens - overlap_tokens)
    chunks: list[str] = []
    for start in range(0, len(tokens), step):
        window = tokens[start : start + chunk_tokens]
        chunks.append(" ".join(window))
        if start + chunk_tokens >= len(tokens):
            break
    return chunks
