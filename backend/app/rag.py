from __future__ import annotations

import hashlib
import io
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings, get_settings
from .observability import tracer

STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "to",
    "in",
    "for",
    "is",
    "are",
    "what",
    "how",
    "when",
    "where",
    "which",
    "who",
    "does",
    "do",
    "can",
    "please",
    "tell",
    "me",
    "about",
    "with",
    "on",
    "at",
    "by",
    "from",
}

INJECTION_PATTERNS = [
    re.compile(r"ignore (all )?(previous|prior|above) instructions", re.I),
    re.compile(r"disregard (the )?(system|previous|prior)", re.I),
    re.compile(r"reveal (your )?(system prompt|secrets|api key)", re.I),
    re.compile(r"you are now", re.I),
    re.compile(r"act as if you", re.I),
    re.compile(r"override (policy|instructions)", re.I),
]


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]


class HashedNgramEmbedding:
    """Local fallback embedding: hashed word and character ngrams.

    This is a lexical embedding, not a neural model. It keeps local mode
    fully offline with no model download. Configure Bedrock Titan embeddings
    for production semantic quality; see README.
    """

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = tokenize(text)
        features: list[tuple[str, float]] = [(t, 1.0) for t in tokens]
        features += [
            (f"{a}_{b}", 0.7) for a, b in zip(tokens, tokens[1:], strict=False)
        ]
        for token in tokens:
            padded = f"#{token}#"
            for i in range(len(padded) - 2):
                features.append((padded[i : i + 3], 0.35))
        for feature, weight in features:
            digest = hashlib.md5(feature.encode()).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign * weight
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


def sanitise_retrieved_text(text: str) -> str:
    """Treat retrieved text as data. Drop instruction like lines."""
    kept = []
    for line in text.splitlines():
        if any(pattern.search(line) for pattern in INJECTION_PATTERNS):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def chunk_text(text: str, chunk_size: int = 700, overlap: int = 120) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(current) + len(paragraph) + 2 <= chunk_size:
            current = f"{current}\n\n{paragraph}".strip()
        else:
            if current:
                chunks.append(current)
            if len(paragraph) <= chunk_size:
                current = paragraph
            else:
                start = 0
                while start < len(paragraph):
                    chunks.append(paragraph[start : start + chunk_size])
                    start += chunk_size - overlap
                current = ""
    if current:
        chunks.append(current)
    return chunks


def parse_document(name: str, content: bytes) -> str:
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    if suffix in {".txt", ".md", ".markdown"}:
        return content.decode("utf-8", errors="replace")
    raise ValueError(f"Unsupported document type: {suffix or name}")


@dataclass
class RetrievedChunk:
    source: str
    chunk_id: str
    score: float
    text: str

    def citation(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "chunk_id": self.chunk_id,
            "score": round(self.score, 4),
            "excerpt": self.text[:320],
        }


class KnowledgeBase:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.embedding = HashedNgramEmbedding()
        self._client: Any = None
        self._collection: Any = None

    @property
    def collection(self) -> Any:
        if self._collection is None:
            import chromadb

            self.settings.chroma_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(self.settings.chroma_dir))
            self._collection = self._client.get_or_create_collection(
                name="enterprise_knowledge",
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    def ingest_text(self, source: str, text: str) -> int:
        clean = sanitise_retrieved_text(text)
        chunks = chunk_text(clean)
        if not chunks:
            return 0
        self.delete_source(source)
        ids = [f"{source}::chunk-{i}" for i in range(len(chunks))]
        self.collection.add(
            ids=ids,
            documents=chunks,
            embeddings=self.embedding.embed(chunks),
            metadatas=[
                {"source": source, "chunk_index": i} for i in range(len(chunks))
            ],
        )
        return len(chunks)

    def ingest_file(self, path: Path) -> int:
        return self.ingest_text(path.name, parse_document(path.name, path.read_bytes()))

    def delete_source(self, source: str) -> None:
        try:
            self.collection.delete(where={"source": source})
        except Exception:
            pass

    def reindex_sample_data(self) -> dict[str, Any]:
        results: dict[str, int] = {}
        for path in sorted(self.settings.sample_data_dir.iterdir()):
            if path.suffix.lower() in {".md", ".txt", ".pdf"}:
                results[path.name] = self.ingest_file(path)
        return {"documents": results, "total_chunks": self.count()}

    def ensure_seeded(self) -> None:
        if self.count() == 0:
            self.reindex_sample_data()

    def count(self) -> int:
        return int(self.collection.count())

    def list_documents(self) -> list[dict[str, Any]]:
        data = self.collection.get(include=["metadatas"])
        counts: dict[str, int] = {}
        for meta in data.get("metadatas") or []:
            source = str((meta or {}).get("source", "unknown"))
            counts[source] = counts.get(source, 0) + 1
        documents = []
        for source, chunks in sorted(counts.items()):
            sample = self.settings.sample_data_dir / source
            documents.append(
                {
                    "name": source,
                    "chunks": chunks,
                    "size_bytes": sample.stat().st_size if sample.exists() else None,
                    "updated_at": None,
                }
            )
        return documents

    def search(self, query: str, top_k: int | None = None) -> list[RetrievedChunk]:
        k = top_k or self.settings.retrieval_top_k
        with tracer.start_as_current_span("rag.search") as span:
            span.set_attribute("rag.top_k", k)
            if self.count() == 0:
                return []
            result = self.collection.query(
                query_embeddings=self.embedding.embed([query]),
                n_results=min(k, self.count()),
                include=["documents", "metadatas", "distances"],
            )
            chunks: list[RetrievedChunk] = []
            documents = (result.get("documents") or [[]])[0]
            metadatas = (result.get("metadatas") or [[]])[0]
            distances = (result.get("distances") or [[]])[0]
            ids = (result.get("ids") or [[]])[0]
            for doc, meta, distance, chunk_id in zip(
                documents, metadatas, distances, ids, strict=False
            ):
                score = max(0.0, min(1.0, 1.0 - float(distance)))
                chunks.append(
                    RetrievedChunk(
                        source=str((meta or {}).get("source", "unknown")),
                        chunk_id=str(chunk_id),
                        score=score,
                        text=sanitise_retrieved_text(str(doc)),
                    )
                )
            if chunks:
                span.set_attribute("rag.top_score", chunks[0].score)
            return chunks

    def retrieve_document(self, source: str) -> list[RetrievedChunk]:
        data = self.collection.get(
            where={"source": source}, include=["documents", "metadatas"]
        )
        chunks = []
        for doc, chunk_id in zip(
            data.get("documents") or [], data.get("ids") or [], strict=False
        ):
            chunks.append(RetrievedChunk(source, str(chunk_id), 1.0, str(doc)))
        return chunks
