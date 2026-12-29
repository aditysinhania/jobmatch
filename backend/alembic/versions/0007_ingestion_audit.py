"""Raw responses, quarantine, job versions, reconciliation audit and run metrics. Additive only.

Revision ID: 0007_ingestion_audit
"""
import sqlalchemy as sa
from alembic import op

revision = "0007_ingestion_audit"
down_revision = "0006_search_vector"
branch_labels = None
depends_on = None

_METRICS = ("valid_count", "duplicate_count", "unique_count", "proposed_count", "request_count",
            "request_failure_count", "duration_ms", "resumed_from_run_id", "replay_of_run_id")
_TABLES = ("reconciliation_items", "reconciliation_batches", "job_versions", "quarantined_records", "raw_pages", "raw_payloads")


def _id():
    return sa.Column("id", sa.Integer(), primary_key=True)


def _time(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _ref(name, target):
    return sa.Column(name, sa.Integer(), sa.ForeignKey(target, ondelete="CASCADE"), nullable=False)


def upgrade():
    inspector = None if op.get_context().as_sql else sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names()) if inspector else set()
    columns = {c["name"] for c in inspector.get_columns("ingestion_runs")} if inspector else set()
    for name in _METRICS:
        if name not in columns:
            op.add_column("ingestion_runs", sa.Column(name, sa.Integer(), nullable=True))
    for name in ("snapshot_verified", "resumable"):
        if name not in columns:
            op.add_column("ingestion_runs", sa.Column(name, sa.Boolean(), nullable=False, server_default="false"))

    if inspector is None or "missing_since" not in {c["name"] for c in inspector.get_columns("jobs")}:
        op.add_column("jobs", sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True))

    def create(table, *args, indexes=()):
        if table in existing:
            return
        op.create_table(table, *args)
        for column in indexes:
            op.create_index(f"ix_{table}_{column}", table, [column])

    create("raw_payloads", sa.Column("checksum", sa.String(64), primary_key=True), sa.Column("body", sa.LargeBinary()),
           sa.Column("byte_size", sa.Integer(), nullable=False), _time("last_referenced_at"), indexes=["last_referenced_at"])
    create("raw_pages", _id(), _ref("run_id", "ingestion_runs.id"), sa.Column("source_name", sa.String(50), nullable=False),
           sa.Column("page_number", sa.Integer(), nullable=False), sa.Column("url", sa.Text(), nullable=False),
           sa.Column("http_status", sa.Integer(), nullable=False), sa.Column("checksum", sa.String(64), nullable=False),
           sa.Column("item_count", sa.Integer()), sa.Column("next_url", sa.Text()), _time("fetched_at"),
           indexes=["run_id", "source_name"])
    create("quarantined_records", _id(), _ref("run_id", "ingestion_runs.id"), sa.Column("source_name", sa.String(50), nullable=False),
           sa.Column("source_job_id", sa.Text()), sa.Column("reason", sa.String(200), nullable=False),
           sa.Column("record", sa.Text(), nullable=False), _time("created_at"), indexes=["run_id"])
    create("job_versions", _id(), _ref("job_id", "jobs.id"), sa.Column("run_id", sa.Integer()),
           sa.Column("change", sa.String(20), nullable=False), sa.Column("content_hash", sa.String(64), nullable=False),
           sa.Column("changed_fields", sa.JSON(), nullable=False), sa.Column("snapshot", sa.JSON(), nullable=False),
           _time("recorded_at"), indexes=["job_id"])
    create("reconciliation_batches", _id(), sa.Column("run_id", sa.Integer(), nullable=False),
           sa.Column("source_name", sa.String(50), nullable=False), sa.Column("status", sa.String(20), nullable=False),
           sa.Column("automatic", sa.Boolean(), nullable=False), sa.Column("job_count", sa.Integer(), nullable=False),
           sa.Column("active_before", sa.Integer(), nullable=False), _time("created_at"), _time("decided_at", True),
           indexes=["source_name"])
    create("reconciliation_items", _id(), _ref("batch_id", "reconciliation_batches.id"), _ref("job_id", "jobs.id"),
           sa.Column("missed_snapshots", sa.Integer(), nullable=False), _time("last_seen_at"),
           sa.Column("deactivated", sa.Boolean(), nullable=False), indexes=["batch_id", "job_id"])


def downgrade():
    for table in _TABLES:
        op.drop_table(table)
    for name in (*_METRICS, "snapshot_verified", "resumable"):
        op.drop_column("ingestion_runs", name)
    op.drop_column("jobs", "missing_since")
