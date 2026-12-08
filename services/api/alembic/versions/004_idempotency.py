"""Durable tenant/actor-scoped operation admission and receipts."""

from app.migration_source import alembic_upgrade

revision = "004_idempotency"
down_revision = "003_platform"
branch_labels = None
depends_on = None


def upgrade() -> None:
    alembic_upgrade(revision)


def downgrade() -> None:
    raise RuntimeError(
        "Use a reviewed recovery migration; operation tombstones must not be discarded."
    )
