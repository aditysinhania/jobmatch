"""python -m backend.app.transform.cli --help"""
from __future__ import annotations

import argparse
import json
import sys

from backend.app.database.db import SessionLocal, init_db
from backend.app.transform import dedup, quality, reprocess


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="transform")
    commands = parser.add_subparsers(dest="command", required=True)
    again = commands.add_parser("reprocess", help="apply current rules to stored jobs (dry run)")
    again.add_argument("--source")
    again.add_argument("--apply", action="store_true")
    commands.add_parser("dedup", help="report cross-source duplicates (dry run)").add_argument("--apply", action="store_true")
    report = commands.add_parser("quality", help="quality report: stored values against current rules")
    report.add_argument("--json", action="store_true")
    commands.add_parser("audit", help="evidence behind work mode, employment type and skill changes (read only)")
    commands.add_parser("restore", help="undo normalization on all jobs")
    args = parser.parse_args(argv)
    init_db()
    with SessionLocal() as db:
        if args.command == "reprocess":
            result = reprocess.reprocess(db, args.source, args.apply)
        elif args.command == "dedup":
            result = dedup.find(db, args.apply)
        elif args.command == "quality":
            data = quality.report(db)
            print(json.dumps(data, indent=2) if args.json else quality.as_markdown(data))
            return 0
        elif args.command == "audit":
            result = quality.audit(db)
        else:
            result = {"restored": reprocess.restore(db)}
        print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
