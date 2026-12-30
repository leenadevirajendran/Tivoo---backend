"""home banners

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-30 15:21:15.972760
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('home_banners',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('image_url', sa.String(length=512), nullable=False),
    sa.Column('image_key', sa.String(length=512), nullable=False),
    sa.Column('tag', sa.String(length=24), nullable=False),
    sa.Column('title', sa.String(length=40), nullable=False),
    sa.Column('highlight', sa.String(length=40), nullable=False),
    sa.Column('subtitle', sa.String(length=80), nullable=False),
    sa.Column('cta_text', sa.String(length=20), nullable=False),
    sa.Column('link_type', sa.String(length=16), nullable=False),
    sa.Column('link_value', sa.String(length=500), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('starts_at', sa.DateTime(), nullable=True),
    sa.Column('ends_at', sa.DateTime(), nullable=True),
    sa.Column('created_by', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_unicode_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_home_banners_active_sort', 'home_banners', ['is_active', 'sort_order'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_home_banners_active_sort', table_name='home_banners')
    op.drop_table('home_banners')
