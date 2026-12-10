"""Durable ingestion jobs with structurally separated admission and worker roles."""

from app.migration_source import alembic_upgrade

revision = "005_ingestion"
down_revision = "004_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    alembic_upgrade(revision)


def downgrade() -> None:
    raise RuntimeError(
        "Ingestion evidence requires an explicit retention-aware migration"
    )
