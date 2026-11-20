"""Embeddings search over the notes corpus and repo handles, stored in SQLite."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable

from .store import Store

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]


def chunk_text(text: str, size: int = 1500, overlap: int = 200) -> list[tuple[int, str]]:
    """Chunks of about `size` characters, broken at line ends where possible."""
    text = text.strip()
    if not text:
        return []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            nl = text.rfind("\n", start + size // 2, end)
            end = nl + 1 if nl > start else end
        out.append((start, text[start:end]))
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return out


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class SearchIndex:
    def __init__(self, store: Store, batch: int = 16):
        self.store = store
        self.batch = batch

    async def index(self, embed: Embed, corpus: str, source: str, text: str,
                    header: str = "") -> int:
        chunks = chunk_text(text)
        if header:
            chunks = [(-1, header)] + chunks
        vecs: list[list[float]] = []
        for i in range(0, len(chunks), self.batch):
            vecs += await embed([c for _, c in chunks[i:i + self.batch]])
        self.store.replace_chunks(corpus, source, [(s, t, v) for (s, t), v in
                                                   zip(chunks, vecs, strict=True)])
        return len(chunks)

    async def query(self, embed: Embed, corpus: str, q: str, k: int = 5) -> list[dict]:
        rows = self.store.corpus_chunks(corpus)
        if not rows:
            return []
        qv = (await embed([q]))[0]
        scored = sorted(rows, key=lambda r: cosine(qv, r["vec"]), reverse=True)[:k]
        return [{"source": r["source"], "start": r["start"], "score":
                 round(cosine(qv, r["vec"]), 4), "text": r["text"]} for r in scored]
