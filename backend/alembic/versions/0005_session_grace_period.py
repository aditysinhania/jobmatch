"""Give existing sessions one full lifetime, because expiry was not enforced until now.

Revision ID: 0005_session_grace_period
"""
from datetime import datetime, timedelta, timezone

from alembic import op
import sqlalchemy as sa

from backend.app.core.config import settings

revision = "0005_session_grace_period"
down_revision = "0004_remove_demo_jobs"
branch_labels = None
depends_on = None


def upgrade():
    sessions = sa.table("sessions", sa.column("expires_at", sa.DateTime(timezone=True)))
    until = datetime.now(timezone.utc) + timedelta(hours=settings.session_ttl_hours)
    op.execute(sessions.update().where(sessions.c.expires_at < until).values(expires_at=until))


def downgrade():
    # The previous expiry times are not needed: nothing enforced them.
    pass
