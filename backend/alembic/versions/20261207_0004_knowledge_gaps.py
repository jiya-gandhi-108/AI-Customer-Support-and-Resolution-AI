"""knowledge gap events and draft review fields

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07 14:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNALS = ('no_retrieval', 'low_confidence', 'repeated_clarification', 'escalated_topic', 'unresolved', 'contradictory_docs')


def upgrade() -> None:
    op.add_column('knowledge_gap_records', sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False))
    op.add_column('knowledge_gap_records', sa.Column('draft_title', sa.String(length=300), nullable=True))
    op.add_column('knowledge_gap_records', sa.Column('draft_content', sa.Text(), nullable=True))
    op.add_column('knowledge_gap_records', sa.Column('draft_origin', sa.String(length=20), nullable=True))
    op.add_column('knowledge_gap_records', sa.Column('draft_updated_by_id', sa.UUID(), nullable=True))
    op.add_column('knowledge_gap_records', sa.Column('published_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(op.f('fk_knowledge_gap_records_draft_updated_by_id_users'), 'knowledge_gap_records', 'users', ['draft_updated_by_id'], ['id'], ondelete='SET NULL')
    op.create_table('knowledge_gap_events',
    sa.Column('gap_id', sa.UUID(), nullable=False),
    sa.Column('conversation_id', sa.UUID(), nullable=True),
    sa.Column('message_id', sa.UUID(), nullable=True),
    sa.Column('execution_id', sa.UUID(), nullable=True),
    sa.Column('signal', sa.Enum(*SIGNALS, name='gap_signal', native_enum=False, create_constraint=True, length=40), nullable=False),
    sa.Column('question', sa.Text(), nullable=False),
    sa.Column('language', sa.String(length=10), nullable=True),
    sa.Column('intent', sa.String(length=60), nullable=True),
    sa.Column('retrieval_score', sa.Float(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], name=op.f('fk_knowledge_gap_events_conversation_id_conversations'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gap_id'], ['knowledge_gap_records.id'], name=op.f('fk_knowledge_gap_events_gap_id_knowledge_gap_records'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_knowledge_gap_events_organization_id_organizations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_gap_events'))
    )
    op.create_index('ix_gap_events_gap_created', 'knowledge_gap_events', ['gap_id', 'created_at'], unique=False)
    op.create_index('ix_gap_events_org_created', 'knowledge_gap_events', ['organization_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_knowledge_gap_events_organization_id'), 'knowledge_gap_events', ['organization_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_knowledge_gap_events_organization_id'), table_name='knowledge_gap_events')
    op.drop_index('ix_gap_events_org_created', table_name='knowledge_gap_events')
    op.drop_index('ix_gap_events_gap_created', table_name='knowledge_gap_events')
    op.drop_table('knowledge_gap_events')
    op.drop_constraint(op.f('fk_knowledge_gap_records_draft_updated_by_id_users'), 'knowledge_gap_records', type_='foreignkey')
    for col in ('published_at', 'draft_updated_by_id', 'draft_origin', 'draft_content', 'draft_title', 'evidence'):
        op.drop_column('knowledge_gap_records', col)
