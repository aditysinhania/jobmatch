from __future__ import annotations

from math import log2

QUERIES = [
    {"query": "Python backend developer with FastAPI", "relevant": ["preview-python-fastapi"]},
    {"query": "entry-level machine learning engineer", "relevant": ["preview-ml-starter"]},
    {"query": "React developer internship", "relevant": ["preview-react-product", "preview-design-intern"]},
    {"query": "remote data analyst", "relevant": ["preview-data-analyst"]},
    {"query": "Java developer with Spring Boot", "relevant": ["preview-java-spring"]},
]

def precision_at_k(retrieved, relevant, k=5):
    return sum(x in set(relevant) for x in retrieved[:k]) / max(1, k)

def recall_at_k(retrieved, relevant, k=5):
    return sum(x in set(relevant) for x in retrieved[:k]) / max(1, len(relevant))

def mrr(retrieved, relevant):
    relevant = set(relevant)
    for index, item in enumerate(retrieved, start=1):
        if item in relevant:
            return 1 / index
    return 0

def ndcg_at_k(retrieved, relevant, k=5):
    relevant = set(relevant)
    dcg = sum((1 / log2(index + 2)) for index, item in enumerate(retrieved[:k]) if item in relevant)
    ideal = sum((1 / log2(index + 2)) for index in range(min(k, len(relevant))))
    return dcg / ideal if ideal else 0
