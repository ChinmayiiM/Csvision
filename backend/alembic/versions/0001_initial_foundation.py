"""Initial foundation baseline migration.

Revision ID: 0001_initial_foundation
Revises:
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

# revision identifiers, used by Alembic.
revision = "0001_initial_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Establish baseline Alembic revision tracking for Phase 1 foundation."""


def downgrade() -> None:
    """Revert baseline revision."""
