"""SLA engine: risk factors, pause bookkeeping, escalation

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07 15:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('sla_risk_factors', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False))
    op.add_column('tickets', sa.Column('sla_paused_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('tickets', sa.Column('sla_paused_minutes', sa.Integer(), server_default='0', nullable=False))
    op.add_column('tickets', sa.Column('sla_escalated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('tickets', sa.Column('sla_checked_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for col in ('sla_checked_at', 'sla_escalated_at', 'sla_paused_minutes', 'sla_paused_at', 'sla_risk_factors'):
        op.drop_column('tickets', col)
