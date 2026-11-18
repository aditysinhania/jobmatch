from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from backend.app.core.config import settings

EMBEDDING_DIMENSIONS = 384


@lru_cache(maxsize=1)
def _model():
    """Load the real FastEmbed model once per process."""
    from fastembed import TextEmbedding

    return TextEmbedding(
        model_name=settings.embedding_model,
        cache_dir=str(Path(settings.embedding_cache_dir)),
    )


def embed_texts(texts: Iterable[str]) -> list[list[float]]:
    values = [text or "" for text in texts]
    if not values:
        return []
    vectors = [list(map(float, vector)) for vector in _model().embed(values)]
    if any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
        raise ValueError(f"Expected {EMBEDDING_DIMENSIONS}-dimensional embeddings")
    return vectors


def embed_text(text: str) -> list[float]:
    return embed_texts([text])[0]


def embedding_text(*, title: str, company_name: str, description: str, required_skills: list[str] | None = None, location: str | None = None) -> str:
    skills = ", ".join(required_skills or [])
    return f"{title}. {company_name}. {description}. Skills: {skills}. Location: {location or ''}"


def embedding_hash(text: str) -> str:
    return hashlib.sha256(f"{settings.embedding_model}|{EMBEDDING_DIMENSIONS}|{text}".encode("utf-8")).hexdigest()


def cosine_similarity(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(a * a for a in left) ** 0.5
    right_norm = sum(b * b for b in right) ** 0.5
    return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0
