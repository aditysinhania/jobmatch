import os

import pytest

from backend.app.retrieval.embeddings import EMBEDDING_DIMENSIONS, cosine_similarity, embed_text


@pytest.mark.skipif(not os.getenv("RUN_MODEL_TESTS"), reason="downloads the model; set RUN_MODEL_TESTS=1")
def test_fastembed_minilm_returns_384_dimensions():
    vector = embed_text("Python backend engineer using FastAPI")
    assert len(vector) == EMBEDDING_DIMENSIONS
    assert abs(cosine_similarity(vector, vector) - 1.0) < 1e-5


def test_cosine_similarity_orders_related_vectors():
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) > cosine_similarity([1.0, 0.0], [0.0, 1.0])
