import json
import math
import os
from pathlib import Path

from openai import OpenAI
from pypdf import PdfReader

KNOWLEDGE_BASE_DIR = Path(__file__).parent / "knowledge-base"
CHUNK_SIZE = 600
CHUNK_OVERLAP = 100

# In-memory index: list of (chunk_text, embedding)
_index: list[tuple[str, list[float]]] = []


def _openai():
    return OpenAI(api_key=os.environ["OPENAI_API_KEY"])


def _extract_pdf_text(path: Path) -> str:
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _chunk(text: str) -> list[str]:
    chunks, start = [], 0
    while start < len(text):
        chunks.append(text[start : start + CHUNK_SIZE].strip())
        start += CHUNK_SIZE - CHUNK_OVERLAP
    return [c for c in chunks if c]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def build_index():
    global _index
    client = _openai()

    docs = []
    for pdf in KNOWLEDGE_BASE_DIR.glob("*.pdf"):
        docs.extend(_chunk(_extract_pdf_text(pdf)))

    if not docs:
        print("No documents found in knowledge-base/", flush=True)
        return

    print(f"Embedding {len(docs)} chunks...", flush=True)
    embeddings = [
        item.embedding
        for item in client.embeddings.create(
            model="text-embedding-3-small", input=docs
        ).data
    ]

    _index = list(zip(docs, embeddings))
    print(f"Indexed {len(_index)} chunks in memory.", flush=True)


def retrieve(query: str, top_k: int = 4) -> list[str]:
    if not _index:
        return []

    client = _openai()
    query_embedding = (
        client.embeddings.create(model="text-embedding-3-small", input=[query])
        .data[0]
        .embedding
    )

    scored = sorted(
        _index,
        key=lambda item: _cosine_similarity(query_embedding, item[1]),
        reverse=True,
    )
    return [text for text, _ in scored[:top_k]]
