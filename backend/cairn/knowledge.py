"""Runbooks and resolved incidents in Qdrant. Raw logs are never embedded."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import uuid
from collections import Counter
from pathlib import Path

import yaml

log = logging.getLogger("cairn")
DIM = 768
STOP = set("the a an and or of to in on for is was were are be with from by at as it its this that not no after before then than into over under".split())


def _stem(w: str) -> str:
    for s in ("ations", "ation", "ings", "ing", "ies", "ied", "ed", "es", "s", "e"):
        if w.endswith(s) and len(w) - len(s) >= 4: return w[: -len(s)]
    return w


def hashed(text: str) -> list[float]:
    """Deterministic, offline text vector: stemmed words and word pairs hashed into DIM buckets."""
    words = [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and not (w.isdigit() and len(w) != 3)]
    v = [0.0] * DIM
    for tok, n in Counter(words + [f"{a}_{b}" for a, b in zip(words, words[1:])]).items():
        h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
        v[h % DIM] += (1 if h >> 63 else -1) * (1 + math.log(n)) * (.5 if "_" in tok else 1)
    norm = math.sqrt(sum(x * x for x in v)) or 1
    return [x / norm for x in v]


class Knowledge:
    def __init__(self, folder: Path, url: str = ""):
        from qdrant_client import QdrantClient
        self.q, self.name = QdrantClient(":memory:"), "Qdrant (in-process index)"
        if url:
            try:
                remote = QdrantClient(url=url, timeout=3, check_compatibility=False)
                remote.get_collections()
                self.q, self.name = remote, "Qdrant"
            except Exception as e:  # supporting context only, so its absence must not stop an investigation
                log.warning("Qdrant at %s is unreachable (%s); using the local index", url, type(e).__name__)
                self.name = "Qdrant (in-process index, server unreachable)"
        self.embedder = os.getenv("CAIRN_EMBEDDER", "hashed")
        if self.embedder == "fastembed":  # optional neural embeddings: pip install fastembed
            from fastembed import TextEmbedding
            model = TextEmbedding()
            self.embed = lambda t: list(map(float, next(iter(model.embed([t])))))
        else: self.embed = hashed
        self.load(folder)

    def load(self, folder: Path):
        docs = {"runbooks": [], "past_incidents": []}
        for f in sorted((folder / "runbooks").glob("*.md")):
            _, front, body = f.read_text().split("---", 2)
            meta = yaml.safe_load(front)
            docs["runbooks"].append((f"{meta['title']} {meta['signals']} {body}", {**meta, "summary": body.strip()}))
        for f in sorted((folder / "past_incidents").glob("*.json")):
            d = json.loads(f.read_text())
            docs["past_incidents"].append((f"{d['title']} {d['symptoms']} {d['root_cause']}", d))
        from qdrant_client import models as m
        for name, items in docs.items():
            if not items: continue
            vecs = [self.embed(t) for t, _ in items]
            if self.q.collection_exists(name): self.q.delete_collection(name)
            self.q.create_collection(name, vectors_config=m.VectorParams(size=len(vecs[0]), distance=m.Distance.COSINE))
            self.q.upsert(name, [m.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, d["id"])), vector=v, payload=d) for v, (_, d) in zip(vecs, items)])

    def search(self, collection: str, query: str, limit: int) -> list[tuple[float, dict]]:
        return [(round(p.score, 3), p.payload) for p in self.q.query_points(collection, query=self.embed(query), limit=limit).points]
