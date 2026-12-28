"""Show the closest active jobs for some queries and whether search would keep them.

    docker compose exec api python -m evals.similarity_probe "python backend intern" "pastry chef"

"keep" means the semantic path admits the job; keyword matches are included separately.
"""
import sys

from sqlalchemy import select

from backend.app.database.db import IS_POSTGRES, Job, SessionLocal
from backend.app.retrieval.search import Matcher

if __name__ == "__main__":
    if not IS_POSTGRES or len(sys.argv) < 2:
        sys.exit("usage (PostgreSQL): python -m evals.similarity_probe QUERY [QUERY ...]")
    with SessionLocal() as db:
        for query in sys.argv[1:]:
            matcher = Matcher.for_query(query)
            if not matcher.vector:
                sys.exit("query embedding failed")
            vector = matcher.vector
            matcher.weigh(db)
            words = ", ".join(f"{c[0]}={w:.1f}" for c, w in zip(matcher.evidence, matcher.weights))
            print(f"\n{query}  [word weights: {words or 'none'}]")
            distance = Job.embedding_vector.cosine_distance(vector)
            kept = set(db.scalars(select(Job.id).where(Job.active.is_(True), Job.embedding_vector.is_not(None), matcher.semantic_clause())))
            rows = db.execute(select(Job.id, Job.title, distance).where(Job.active.is_(True), Job.embedding_vector.is_not(None))
                              .order_by(distance + 0).limit(30)).all()
            print(f"  semantic matches kept in total: {len(kept)}")
            for rank, (job_id, title, value) in enumerate(rows, 1):
                if rank <= 10 or rank % 5 == 0:
                    print(f"  {rank:>2}  {1 - value:.3f}  {'keep' if job_id in kept else 'drop'}  {title[:70]}")
