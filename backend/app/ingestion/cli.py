"""Operator commands.  python -m backend.app.ingestion.cli --help"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from sqlalchemy import func, select

from backend.app.database.db import (IngestionRun, Job, QuarantinedRecord, ReconciliationBatch, ReconciliationItem,
                                     SessionLocal, init_db)
from backend.app.ingestion import capture, reconcile
from backend.app.ingestion.boards import PROVIDERS
from backend.app.ingestion.ratelimit import acquire, block
from backend.app.ingestion.replay import replay


def _table(headers, rows):
    rows = [[("" if v is None else str(v)) for v in row] for row in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    for row in [headers, *rows]:
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())


def probe(db, board: str) -> None:
    """Fetch one board once and summarise it. Stores no jobs."""
    provider, _, token = board.partition(":")
    if provider not in PROVIDERS or not token:
        raise ValueError("use provider:token, for example lever:acme")
    adapter = PROVIDERS[provider](token)
    fetched = asyncio.run(adapter.fetch(lambda: acquire(db.get_bind(), adapter.rate_key, adapter.rate_limit)))
    if fetched.retry_at:
        block(db.get_bind(), adapter.rate_key, fetched.retry_at)
    if fetched.error:
        raise ValueError(fetched.error)
    items = [adapter.normalize(raw) for raw in fetched.records if isinstance(raw, dict)]
    places = ("india", "bengaluru", "bangalore")
    india = [i for i in items if any(p in i["location"].lower() for p in places)]
    early = [i for i in india if i["experience_level"] in {"internship", "entry"}]
    print(f"{board}: {len(items)} listings, {len(india)} in India/Bengaluru, {len(early)} of those internship or entry")
    for item in (early or india)[:10]:
        print(f"  {item['title']}  |  {item['location']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ingestion")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("runs", help="recent runs and their quality metrics")
    commands.add_parser("batches", help="reconciliation batches")
    for name in ("show", "apply", "reject", "revert"):
        commands.add_parser(name, help=f"{name} a reconciliation batch").add_argument("batch", type=int)
    commands.add_parser("quarantine", help="rejected records of a run").add_argument("run", type=int)
    again = commands.add_parser("replay", help="rebuild from stored responses (dry run)")
    again.add_argument("run", type=int)
    again.add_argument("--apply", action="store_true")
    commands.add_parser("probe", help="summarise a company board, e.g. lever:acme").add_argument("board")
    commands.add_parser("prune", help="drop raw bodies past retention")
    args = parser.parse_args(argv)
    init_db()
    with SessionLocal() as db:
        try:
            if args.command == "runs":
                columns = ["id", "source_name", "status", "fetched_count", "valid_count", "rejected_count", "duplicate_count",
                           "inserted_count", "updated_count", "unchanged_count", "deactivated_count", "proposed_count",
                           "request_failure_count", "duration_ms"]
                rows = db.execute(select(*(getattr(IngestionRun, c) for c in columns)).order_by(IngestionRun.id.desc()).limit(20))
                _table([c.replace("_count", "").replace("_name", "") for c in columns], rows.all())
            elif args.command == "batches":
                b = ReconciliationBatch
                _table(["id", "source", "status", "jobs", "active_before", "run", "created"],
                       db.execute(select(b.id, b.source_name, b.status, b.job_count, b.active_before, b.run_id, b.created_at)
                                  .order_by(b.id.desc()).limit(20)).all())
            elif args.command == "show":
                base = select(Job.id, Job.title, Job.company_name, ReconciliationItem.last_seen_at, Job.application_url).join(
                    ReconciliationItem, ReconciliationItem.job_id == Job.id).where(ReconciliationItem.batch_id == args.batch)
                total = db.scalar(select(func.count()).select_from(base.subquery()))
                print(f"{total} listings; a random sample of 20 to spot-check:")
                _table(["job", "title", "company", "last seen", "url"], db.execute(base.order_by(func.random()).limit(20)).all())
            elif args.command in {"apply", "reject", "revert"}:
                print(f"{args.command}: {reconcile.decide(db, args.batch, args.command)} jobs changed")
            elif args.command == "quarantine":
                q = QuarantinedRecord
                _table(["source job id", "reason", "record"],
                       [(a, b, c[:120]) for a, b, c in db.execute(select(q.source_job_id, q.reason, q.record)
                                                                  .where(q.run_id == args.run).limit(50))])
            elif args.command == "replay":
                print(json.dumps(replay(db, args.run, args.apply), indent=2))
            elif args.command == "probe":
                probe(db, args.board)
            else:
                print(f"pruned {capture.prune(db)} response bodies")
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
