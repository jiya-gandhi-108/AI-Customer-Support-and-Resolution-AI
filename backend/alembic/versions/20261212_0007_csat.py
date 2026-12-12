"""customer satisfaction ratings collected from customers

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-12 09:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('conversations', sa.Column('csat_comment', sa.Text(), nullable=True))
    op.add_column('conversations', sa.Column('csat_submitted_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f('ck_conversations_csat_range'), 'conversations', 'csat_score IS NULL OR csat_score BETWEEN 1 AND 5')
    op.create_index('ix_conversations_org_csat', 'conversations', ['organization_id', 'csat_submitted_at'])


def downgrade() -> None:
    op.drop_index('ix_conversations_org_csat', table_name='conversations')
    op.drop_constraint(op.f('ck_conversations_csat_range'), 'conversations', type_='check')
    op.drop_column('conversations', 'csat_submitted_at')
    op.drop_column('conversations', 'csat_comment')
