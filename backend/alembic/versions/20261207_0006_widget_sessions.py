"""widget sessions link to their conversation; test conversations

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07 16:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0006'
down_revision: str | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('widget_sessions', sa.Column('conversation_id', sa.UUID(), nullable=True))
    op.add_column('widget_sessions', sa.Column('message_count', sa.Integer(), server_default='0', nullable=False))
    op.create_foreign_key(op.f('fk_widget_sessions_conversation_id_conversations'), 'widget_sessions', 'conversations', ['conversation_id'], ['id'], ondelete='SET NULL')
    op.add_column('conversations', sa.Column('is_test', sa.Boolean(), server_default='false', nullable=False))


def downgrade() -> None:
    op.drop_column('conversations', 'is_test')
    op.drop_constraint(op.f('fk_widget_sessions_conversation_id_conversations'), 'widget_sessions', type_='foreignkey')
    op.drop_column('widget_sessions', 'message_count')
    op.drop_column('widget_sessions', 'conversation_id')
