"""Print the closest active jobs for a few queries, to choose SEARCH_MIN_SIMILARITY on real data.

    docker compose exec api python -m evals.similarity_probe "python backend" "underwater basket weaving"

Set the threshold below the scores of results you consider relevant and above those of the rest.
"""
import sys

from sqlalchemy import select

from backend.app.database.db import IS_POSTGRES, Job, SessionLocal
from backend.app.retrieval.embeddings import embed_text

if __name__ == "__main__":
    if not IS_POSTGRES or len(sys.argv) < 2:
        sys.exit("usage (PostgreSQL): python -m evals.similarity_probe QUERY [QUERY ...]")
    with SessionLocal() as db:
        for query in sys.argv[1:]:
            distance = Job.embedding_vector.cosine_distance(embed_text(query))
            rows = db.execute(select(Job.title, distance).where(Job.active.is_(True), Job.embedding_vector.is_not(None))
                              .order_by(distance + 0).limit(30)).all()
            print(f"\n{query}")
            for rank, (title, value) in enumerate(rows, 1):
                if rank <= 5 or rank % 5 == 0:
                    print(f"  {rank:>2}  {1 - value:.3f}  {title[:80]}")
