"""Baseline: every table that existed before Alembic (30 Dec 2026).

On the live database these tables already exist (made by the old create_all), so each one is
created only when missing and nothing existing is changed. On a new, empty database it
creates them all.

Revision ID: 0001
Revises: 
Create Date: 2026-12-30 15:01:42.572552
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def _has_table(bind, name: str) -> bool:
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_table(bind, "coin_packages"):
        op.create_table('coin_packages',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('code', sa.String(length=48), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('coins_amount', sa.Integer(), nullable=False),
        sa.Column('bonus_coins', sa.Integer(), nullable=False),
        sa.Column('price_cents', sa.Integer(), nullable=False),
        sa.Column('currency', sa.String(length=8), nullable=False),
        sa.Column('store_product_id', sa.String(length=120), nullable=True),
        sa.Column('is_popular', sa.Boolean(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
        sa.UniqueConstraint('store_product_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
    if not _has_table(bind, "gift_catalog"):
        op.create_table('gift_catalog',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('code', sa.String(length=48), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('icon', sa.String(length=16), nullable=False),
        sa.Column('animation_url', sa.String(length=512), nullable=False),
        sa.Column('coin_cost', sa.Integer(), nullable=False),
        sa.Column('diamond_value', sa.Integer(), nullable=False),
        sa.Column('tagline', sa.String(length=180), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_gift_catalog_active_sort', 'gift_catalog', ['is_active', 'sort_order'], unique=False)
    if not _has_table(bind, "music_tracks"):
        op.create_table('music_tracks',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('slug', sa.String(length=120), nullable=False),
        sa.Column('title', sa.String(length=150), nullable=False),
        sa.Column('artist', sa.String(length=120), nullable=False),
        sa.Column('mood', sa.String(length=40), nullable=False),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.Column('storage_key', sa.String(length=512), nullable=False),
        sa.Column('audio_url', sa.String(length=700), nullable=False),
        sa.Column('source', sa.String(length=40), nullable=False),
        sa.Column('source_url', sa.String(length=700), nullable=False),
        sa.Column('license_url', sa.String(length=300), nullable=False),
        sa.Column('credit', sa.Text(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('uses_count', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('slug'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_music_tracks_is_active'), 'music_tracks', ['is_active'], unique=False)
        op.create_index(op.f('ix_music_tracks_mood'), 'music_tracks', ['mood'], unique=False)
    if not _has_table(bind, "users"):
        op.create_table('users',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('username', sa.String(length=50), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=True),
        sa.Column('phone_number', sa.String(length=30), nullable=True),
        sa.Column('password_hash', sa.String(length=255), nullable=True),
        sa.Column('bio', sa.String(length=300), nullable=False),
        sa.Column('about_me', sa.Text(), nullable=False),
        sa.Column('links', sa.JSON(), nullable=True),
        sa.Column('gender', sa.String(length=32), nullable=False),
        sa.Column('date_of_birth', sa.Date(), nullable=True),
        sa.Column('category', sa.String(length=64), nullable=False),
        sa.Column('avatar_url', sa.String(length=512), nullable=False),
        sa.Column('cover_background_url', sa.String(length=512), nullable=False),
        sa.Column('roles', sa.JSON(), nullable=False),
        sa.Column('is_verified', sa.Boolean(), nullable=False),
        sa.Column('is_email_verified', sa.Boolean(), nullable=False),
        sa.Column('is_phone_verified', sa.Boolean(), nullable=False),
        sa.Column('is_private', sa.Boolean(), nullable=False),
        sa.Column('is_online', sa.Boolean(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('following_count', sa.Integer(), nullable=False),
        sa.Column('followers_count', sa.Integer(), nullable=False),
        sa.Column('likes_count', sa.Integer(), nullable=False),
        sa.Column('live_streams_count', sa.Integer(), nullable=False),
        sa.Column('total_views', sa.BigInteger(), nullable=False),
        sa.Column('last_login_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)
        op.create_index(op.f('ix_users_phone_number'), 'users', ['phone_number'], unique=True)
        op.create_index(op.f('ix_users_username'), 'users', ['username'], unique=True)
        op.create_index('ix_users_username_lower', 'users', ['username'], unique=False)
    if not _has_table(bind, "vip_level_configs"):
        op.create_table('vip_level_configs',
        sa.Column('level', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('tier_bracket', sa.String(length=40), nullable=False),
        sa.Column('min_coins_spent', sa.BigInteger(), nullable=False),
        sa.Column('badge_color_hex', sa.String(length=16), nullable=False),
        sa.Column('frame_url', sa.String(length=512), nullable=False),
        sa.Column('perks', sa.JSON(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('level'),
        sa.UniqueConstraint('min_coins_spent'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_vip_level_min_coins', 'vip_level_configs', ['min_coins_spent'], unique=False)
    if not _has_table(bind, "device_push_tokens"):
        op.create_table('device_push_tokens',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('platform', sa.String(length=16), nullable=False),
        sa.Column('fcm_token', sa.String(length=512), nullable=False),
        sa.Column('device_id', sa.String(length=128), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('fcm_token'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_device_push_tokens_user_id'), 'device_push_tokens', ['user_id'], unique=False)
        op.create_index('ix_device_tokens_user_active', 'device_push_tokens', ['user_id', 'is_active'], unique=False)
    if not _has_table(bind, "dm_conversations"):
        op.create_table('dm_conversations',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('participant_a_id', sa.String(length=36), nullable=False),
        sa.Column('participant_b_id', sa.String(length=36), nullable=False),
        sa.Column('last_message_text', sa.String(length=300), nullable=False),
        sa.Column('last_message_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['participant_a_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['participant_b_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('participant_a_id', 'participant_b_id', name='uq_dm_participant_pair'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_dm_conv_last_msg', 'dm_conversations', ['last_message_at'], unique=False)
        op.create_index(op.f('ix_dm_conversations_participant_a_id'), 'dm_conversations', ['participant_a_id'], unique=False)
        op.create_index(op.f('ix_dm_conversations_participant_b_id'), 'dm_conversations', ['participant_b_id'], unique=False)
    if not _has_table(bind, "follows"):
        op.create_table('follows',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('follower_id', sa.String(length=36), nullable=False),
        sa.Column('following_id', sa.String(length=36), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('is_close_friend', sa.Boolean(), nullable=False),
        sa.Column('is_muted', sa.Boolean(), nullable=False),
        sa.Column('requested_at', sa.DateTime(), nullable=True),
        sa.Column('followed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['follower_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['following_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('follower_id', 'following_id', name='uq_follow_pair'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_follows_follower_id'), 'follows', ['follower_id'], unique=False)
        op.create_index(op.f('ix_follows_following_id'), 'follows', ['following_id'], unique=False)
        op.create_index('ix_follows_following_status', 'follows', ['following_id', 'status'], unique=False)
    if not _has_table(bind, "live_rooms"):
        op.create_table('live_rooms',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('host_id', sa.String(length=36), nullable=False),
        sa.Column('room_key', sa.String(length=64), nullable=False),
        sa.Column('title', sa.String(length=180), nullable=False),
        sa.Column('category', sa.String(length=60), nullable=False),
        sa.Column('cover_url', sa.String(length=512), nullable=False),
        sa.Column('provider', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('stream_key_hash', sa.String(length=128), nullable=False),
        sa.Column('stream_key_masked', sa.String(length=32), nullable=False),
        sa.Column('rtmp_ingest_url', sa.String(length=512), nullable=False),
        sa.Column('playback_hls_url', sa.String(length=512), nullable=False),
        sa.Column('allow_chat', sa.Boolean(), nullable=False),
        sa.Column('allow_gifts', sa.Boolean(), nullable=False),
        sa.Column('allow_pk', sa.Boolean(), nullable=False),
        sa.Column('active_filter', sa.String(length=40), server_default='none', nullable=False),
        sa.Column('viewer_count', sa.Integer(), nullable=False),
        sa.Column('peak_viewers', sa.Integer(), nullable=False),
        sa.Column('likes_count', sa.Integer(), nullable=False),
        sa.Column('total_gifts_diamonds', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('ended_at', sa.DateTime(), nullable=True),
        sa.Column('last_heartbeat_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['host_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_live_rooms_host_id'), 'live_rooms', ['host_id'], unique=False)
        op.create_index('ix_live_rooms_host_status', 'live_rooms', ['host_id', 'status'], unique=False)
        op.create_index(op.f('ix_live_rooms_room_key'), 'live_rooms', ['room_key'], unique=True)
        op.create_index('ix_live_rooms_status_created', 'live_rooms', ['status', 'created_at'], unique=False)
    if not _has_table(bind, "otp_codes"):
        op.create_table('otp_codes',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=True),
        sa.Column('channel', sa.String(length=16), nullable=False),
        sa.Column('target', sa.String(length=255), nullable=False),
        sa.Column('purpose', sa.String(length=32), nullable=False),
        sa.Column('code_hash', sa.String(length=128), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('max_attempts', sa.Integer(), nullable=False),
        sa.Column('is_used', sa.Boolean(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_otp_codes_expires_at'), 'otp_codes', ['expires_at'], unique=False)
        op.create_index(op.f('ix_otp_codes_target'), 'otp_codes', ['target'], unique=False)
        op.create_index('ix_otp_target_channel', 'otp_codes', ['target', 'channel', 'purpose'], unique=False)
    if not _has_table(bind, "payment_orders"):
        op.create_table('payment_orders',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('package_id', sa.String(length=36), nullable=False),
        sa.Column('provider', sa.String(length=24), nullable=False),
        sa.Column('provider_order_id', sa.String(length=160), nullable=True),
        sa.Column('provider_event_id', sa.String(length=160), nullable=True),
        sa.Column('amount_cents', sa.Integer(), nullable=False),
        sa.Column('currency', sa.String(length=8), nullable=False),
        sa.Column('coins_credited', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('raw_payload', sa.JSON(), nullable=False),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['package_id'], ['coin_packages.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('provider_event_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_payment_orders_provider_order_id'), 'payment_orders', ['provider_order_id'], unique=False)
        op.create_index(op.f('ix_payment_orders_user_id'), 'payment_orders', ['user_id'], unique=False)
        op.create_index('ix_payment_orders_user_status', 'payment_orders', ['user_id', 'status'], unique=False)
    if not _has_table(bind, "payout_requests"):
        op.create_table('payout_requests',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('diamonds_amount', sa.BigInteger(), nullable=False),
        sa.Column('payout_amount', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('currency', sa.String(length=8), nullable=False),
        sa.Column('payout_method', sa.String(length=32), nullable=False),
        sa.Column('account_details', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('admin_note', sa.String(length=255), nullable=False),
        sa.Column('reviewed_by_id', sa.String(length=36), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['reviewed_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_payout_requests_user_id'), 'payout_requests', ['user_id'], unique=False)
        op.create_index('ix_payout_requests_user_status', 'payout_requests', ['user_id', 'status'], unique=False)
    if not _has_table(bind, "push_notifications"):
        op.create_table('push_notifications',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('actor_id', sa.String(length=36), nullable=True),
        sa.Column('notification_type', sa.String(length=40), nullable=False),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('body', sa.String(length=500), nullable=False),
        sa.Column('data_payload', sa.JSON(), nullable=False),
        sa.Column('fcm_status', sa.String(length=32), nullable=False),
        sa.Column('fcm_error', sa.Text(), nullable=True),
        sa.Column('is_read', sa.Boolean(), nullable=False),
        sa.Column('read_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_push_notifications_user_id'), 'push_notifications', ['user_id'], unique=False)
        op.create_index('ix_push_notifications_user_read_created', 'push_notifications', ['user_id', 'is_read', 'created_at'], unique=False)
    if not _has_table(bind, "refresh_tokens"):
        op.create_table('refresh_tokens',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('token_hash', sa.String(length=128), nullable=False),
        sa.Column('device_info', sa.String(length=255), nullable=False),
        sa.Column('is_revoked', sa.Boolean(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_refresh_tokens_expires_at'), 'refresh_tokens', ['expires_at'], unique=False)
        op.create_index(op.f('ix_refresh_tokens_user_id'), 'refresh_tokens', ['user_id'], unique=False)
    if not _has_table(bind, "user_presence"):
        op.create_table('user_presence',
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('last_active_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
    if not _has_table(bind, "user_settings"):
        op.create_table('user_settings',
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('preferences', sa.JSON(), nullable=False),
        sa.Column('tokens_valid_after', sa.DateTime(), nullable=True),
        sa.Column('deactivated_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
    if not _has_table(bind, "user_wallets"):
        op.create_table('user_wallets',
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('coins_balance', sa.BigInteger(), nullable=False),
        sa.Column('diamonds_balance', sa.BigInteger(), nullable=False),
        sa.Column('total_coins_spent', sa.BigInteger(), nullable=False),
        sa.Column('total_diamonds_earned', sa.BigInteger(), nullable=False),
        sa.Column('vip_level', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('coins_balance >= 0', name='ck_wallet_coins_nonnegative'),
        sa.CheckConstraint('diamonds_balance >= 0', name='ck_wallet_diamonds_nonnegative'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
    if not _has_table(bind, "videos"):
        op.create_table('videos',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('author_id', sa.String(length=36), nullable=False),
        sa.Column('caption', sa.Text(), nullable=False),
        sa.Column('category', sa.String(length=64), nullable=False),
        sa.Column('hashtags', sa.JSON(), nullable=False),
        sa.Column('audience', sa.String(length=32), nullable=False),
        sa.Column('allow_comments', sa.Boolean(), nullable=False),
        sa.Column('allow_downloads', sa.Boolean(), nullable=False),
        sa.Column('allow_share', sa.Boolean(), nullable=False),
        sa.Column('location', sa.String(length=150), nullable=True),
        sa.Column('music_title', sa.String(length=150), nullable=True),
        sa.Column('snap_lens_name', sa.String(length=100), nullable=True),
        sa.Column('storage_backend', sa.String(length=20), nullable=False),
        sa.Column('raw_storage_key', sa.String(length=512), nullable=False),
        sa.Column('video_storage_key', sa.String(length=512), nullable=False),
        sa.Column('hls_storage_prefix', sa.String(length=512), nullable=False),
        sa.Column('thumbnail_storage_key', sa.String(length=512), nullable=False),
        sa.Column('video_url', sa.String(length=700), nullable=False),
        sa.Column('hls_url', sa.String(length=700), nullable=True),
        sa.Column('thumbnail_url', sa.String(length=700), nullable=True),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.Column('width', sa.Integer(), nullable=False),
        sa.Column('height', sa.Integer(), nullable=False),
        sa.Column('file_size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('transcoding_status', sa.String(length=24), nullable=False),
        sa.Column('transcoding_error', sa.Text(), nullable=True),
        sa.Column('likes_count', sa.Integer(), nullable=False),
        sa.Column('comments_count', sa.Integer(), nullable=False),
        sa.Column('views_count', sa.Integer(), nullable=False),
        sa.Column('shares_count', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_videos_author_id'), 'videos', ['author_id'], unique=False)
        op.create_index(op.f('ix_videos_category'), 'videos', ['category'], unique=False)
        op.create_index(op.f('ix_videos_created_at'), 'videos', ['created_at'], unique=False)
        op.create_index('ix_videos_feed_sort', 'videos', ['transcoding_status', 'audience', 'created_at'], unique=False)
        op.create_index(op.f('ix_videos_transcoding_status'), 'videos', ['transcoding_status'], unique=False)
    if not _has_table(bind, "wallet_ledger_entries"):
        op.create_table('wallet_ledger_entries',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('entry_type', sa.String(length=36), nullable=False),
        sa.Column('currency', sa.String(length=16), nullable=False),
        sa.Column('delta_amount', sa.BigInteger(), nullable=False),
        sa.Column('balance_after', sa.BigInteger(), nullable=False),
        sa.Column('reference_type', sa.String(length=36), nullable=False),
        sa.Column('reference_id', sa.String(length=64), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_wallet_ledger_entries_user_id'), 'wallet_ledger_entries', ['user_id'], unique=False)
        op.create_index('ix_wallet_ledger_user_created', 'wallet_ledger_entries', ['user_id', 'created_at'], unique=False)
    if not _has_table(bind, "dm_conversation_clears"):
        op.create_table('dm_conversation_clears',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('conversation_id', sa.String(length=36), nullable=False),
        sa.Column('cleared_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['dm_conversations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'conversation_id', name='uq_dm_clear_user_conv'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_dm_conversation_clears_conversation_id'), 'dm_conversation_clears', ['conversation_id'], unique=False)
        op.create_index(op.f('ix_dm_conversation_clears_user_id'), 'dm_conversation_clears', ['user_id'], unique=False)
    if not _has_table(bind, "dm_messages"):
        op.create_table('dm_messages',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('conversation_id', sa.String(length=36), nullable=False),
        sa.Column('sender_id', sa.String(length=36), nullable=False),
        sa.Column('recipient_id', sa.String(length=36), nullable=False),
        sa.Column('message_type', sa.String(length=16), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('media_url', sa.String(length=512), nullable=True),
        sa.Column('is_read', sa.Boolean(), nullable=False),
        sa.Column('read_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['dm_conversations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['recipient_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_dm_messages_conv_created', 'dm_messages', ['conversation_id', 'created_at'], unique=False)
        op.create_index(op.f('ix_dm_messages_conversation_id'), 'dm_messages', ['conversation_id'], unique=False)
        op.create_index(op.f('ix_dm_messages_recipient_id'), 'dm_messages', ['recipient_id'], unique=False)
        op.create_index('ix_dm_messages_recipient_read', 'dm_messages', ['recipient_id', 'is_read'], unique=False)
        op.create_index(op.f('ix_dm_messages_sender_id'), 'dm_messages', ['sender_id'], unique=False)
    if not _has_table(bind, "live_chat_messages"):
        op.create_table('live_chat_messages',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('sender_id', sa.String(length=36), nullable=False),
        sa.Column('message_type', sa.String(length=20), nullable=False),
        sa.Column('content', sa.String(length=500), nullable=False),
        sa.Column('color_hex', sa.String(length=16), nullable=False),
        sa.Column('is_pinned', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_live_chat_messages_room_id'), 'live_chat_messages', ['room_id'], unique=False)
        op.create_index(op.f('ix_live_chat_messages_sender_id'), 'live_chat_messages', ['sender_id'], unique=False)
        op.create_index('ix_live_chat_room_created', 'live_chat_messages', ['room_id', 'created_at'], unique=False)
    if not _has_table(bind, "live_participants"):
        op.create_table('live_participants',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('role', sa.String(length=20), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('joined_at', sa.DateTime(), nullable=False),
        sa.Column('last_heartbeat_at', sa.DateTime(), nullable=False),
        sa.Column('left_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('room_id', 'user_id', name='uq_live_participant'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_live_participants_room_active', 'live_participants', ['room_id', 'is_active'], unique=False)
        op.create_index(op.f('ix_live_participants_room_id'), 'live_participants', ['room_id'], unique=False)
        op.create_index(op.f('ix_live_participants_user_id'), 'live_participants', ['user_id'], unique=False)
    if not _has_table(bind, "live_room_bans"):
        op.create_table('live_room_bans',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('banned_by', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['banned_by'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('room_id', 'user_id', name='uq_live_room_ban'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_live_room_bans_room_id'), 'live_room_bans', ['room_id'], unique=False)
        op.create_index(op.f('ix_live_room_bans_user_id'), 'live_room_bans', ['user_id'], unique=False)
    if not _has_table(bind, "live_room_mutes"):
        op.create_table('live_room_mutes',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('muted_by', sa.String(length=36), nullable=False),
        sa.Column('muted_until', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['muted_by'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('room_id', 'user_id', name='uq_live_room_mute'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_live_room_mutes_room_id'), 'live_room_mutes', ['room_id'], unique=False)
        op.create_index(op.f('ix_live_room_mutes_user_id'), 'live_room_mutes', ['user_id'], unique=False)
    if not _has_table(bind, "party_rooms"):
        op.create_table('party_rooms',
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('topic', sa.String(length=180), nullable=False),
        sa.Column('tag', sa.String(length=40), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('room_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
    if not _has_table(bind, "party_seat_requests"):
        op.create_table('party_seat_requests',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('seat_index', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_party_seat_requests_room_id'), 'party_seat_requests', ['room_id'], unique=False)
        op.create_index('ix_party_seat_requests_room_status', 'party_seat_requests', ['room_id', 'status'], unique=False)
        op.create_index(op.f('ix_party_seat_requests_user_id'), 'party_seat_requests', ['user_id'], unique=False)
    if not _has_table(bind, "party_seats"):
        op.create_table('party_seats',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('seat_index', sa.Integer(), nullable=False),
        sa.Column('mic_on', sa.Boolean(), nullable=False),
        sa.Column('joined_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('room_id', 'seat_index', name='uq_party_seat_index'),
        sa.UniqueConstraint('room_id', 'user_id', name='uq_party_seat_user'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_party_seats_room_id'), 'party_seats', ['room_id'], unique=False)
        op.create_index(op.f('ix_party_seats_user_id'), 'party_seats', ['user_id'], unique=False)
    if not _has_table(bind, "pk_battles"):
        op.create_table('pk_battles',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('host_a_id', sa.String(length=36), nullable=False),
        sa.Column('host_b_id', sa.String(length=36), nullable=False),
        sa.Column('room_a_id', sa.String(length=36), nullable=True),
        sa.Column('room_b_id', sa.String(length=36), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('duration_seconds', sa.Integer(), nullable=False),
        sa.Column('host_a_score', sa.BigInteger(), nullable=False),
        sa.Column('host_b_score', sa.BigInteger(), nullable=False),
        sa.Column('winner_id', sa.String(length=36), nullable=True),
        sa.Column('is_draw', sa.Boolean(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('ends_at', sa.DateTime(), nullable=True),
        sa.Column('ended_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['host_a_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['host_b_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['room_a_id'], ['live_rooms.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['room_b_id'], ['live_rooms.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['winner_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_pk_battles_host_a_id'), 'pk_battles', ['host_a_id'], unique=False)
        op.create_index(op.f('ix_pk_battles_host_b_id'), 'pk_battles', ['host_b_id'], unique=False)
        op.create_index('ix_pk_battles_hosts', 'pk_battles', ['host_a_id', 'host_b_id'], unique=False)
        op.create_index('ix_pk_battles_status_created', 'pk_battles', ['status', 'created_at'], unique=False)
    if not _has_table(bind, "pk_queue_entries"):
        op.create_table('pk_queue_entries',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('host_id', sa.String(length=36), nullable=False),
        sa.Column('room_id', sa.String(length=36), nullable=True),
        sa.Column('preferred_duration_seconds', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('matched_battle_id', sa.String(length=36), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['host_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['room_id'], ['live_rooms.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('host_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_pk_queue_status_created', 'pk_queue_entries', ['status', 'created_at'], unique=False)
    if not _has_table(bind, "video_comments"):
        op.create_table('video_comments',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('video_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('parent_comment_id', sa.String(length=36), nullable=True),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('likes_count', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['parent_comment_id'], ['video_comments.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['video_id'], ['videos.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_video_comments_user_id'), 'video_comments', ['user_id'], unique=False)
        op.create_index('ix_video_comments_video_created', 'video_comments', ['video_id', 'created_at'], unique=False)
        op.create_index(op.f('ix_video_comments_video_id'), 'video_comments', ['video_id'], unique=False)
    if not _has_table(bind, "video_likes"):
        op.create_table('video_likes',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('video_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['video_id'], ['videos.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('video_id', 'user_id', name='uq_video_like'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_video_likes_user_id'), 'video_likes', ['user_id'], unique=False)
        op.create_index(op.f('ix_video_likes_video_id'), 'video_likes', ['video_id'], unique=False)
    if not _has_table(bind, "video_music"):
        op.create_table('video_music',
        sa.Column('video_id', sa.String(length=36), nullable=False),
        sa.Column('track_id', sa.String(length=36), nullable=False),
        sa.Column('music_volume', sa.Float(), nullable=False),
        sa.Column('original_volume', sa.Float(), nullable=False),
        sa.Column('start_seconds', sa.Float(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['track_id'], ['music_tracks.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['video_id'], ['videos.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('video_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_video_music_track_id'), 'video_music', ['track_id'], unique=False)
    if not _has_table(bind, "comment_likes"):
        op.create_table('comment_likes',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('comment_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['comment_id'], ['video_comments.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('comment_id', 'user_id', name='uq_comment_like'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_comment_likes_comment_id'), 'comment_likes', ['comment_id'], unique=False)
        op.create_index(op.f('ix_comment_likes_user_id'), 'comment_likes', ['user_id'], unique=False)
    if not _has_table(bind, "dm_message_hides"):
        op.create_table('dm_message_hides',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('message_id', sa.String(length=36), nullable=False),
        sa.Column('conversation_id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['dm_conversations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['message_id'], ['dm_messages.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'message_id', name='uq_dm_hide_user_message'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_dm_hides_user_conv', 'dm_message_hides', ['user_id', 'conversation_id'], unique=False)
        op.create_index(op.f('ix_dm_message_hides_message_id'), 'dm_message_hides', ['message_id'], unique=False)
    if not _has_table(bind, "gift_transactions"):
        op.create_table('gift_transactions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('idempotency_key', sa.String(length=80), nullable=True),
        sa.Column('sender_id', sa.String(length=36), nullable=False),
        sa.Column('receiver_id', sa.String(length=36), nullable=False),
        sa.Column('gift_id', sa.String(length=36), nullable=False),
        sa.Column('live_room_id', sa.String(length=36), nullable=True),
        sa.Column('pk_battle_id', sa.String(length=36), nullable=True),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('total_coins', sa.BigInteger(), nullable=False),
        sa.Column('diamonds_credited', sa.BigInteger(), nullable=False),
        sa.Column('combo_streak', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['gift_id'], ['gift_catalog.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['live_room_id'], ['live_rooms.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['pk_battle_id'], ['pk_battles.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['receiver_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('idempotency_key'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index(op.f('ix_gift_transactions_live_room_id'), 'gift_transactions', ['live_room_id'], unique=False)
        op.create_index(op.f('ix_gift_transactions_pk_battle_id'), 'gift_transactions', ['pk_battle_id'], unique=False)
        op.create_index(op.f('ix_gift_transactions_receiver_id'), 'gift_transactions', ['receiver_id'], unique=False)
        op.create_index(op.f('ix_gift_transactions_sender_id'), 'gift_transactions', ['sender_id'], unique=False)
        op.create_index('ix_gift_tx_created_receiver', 'gift_transactions', ['created_at', 'receiver_id'], unique=False)
        op.create_index('ix_gift_tx_created_sender', 'gift_transactions', ['created_at', 'sender_id'], unique=False)
    if not _has_table(bind, "pk_score_events"):
        op.create_table('pk_score_events',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('battle_id', sa.String(length=36), nullable=False),
        sa.Column('target_host_id', sa.String(length=36), nullable=False),
        sa.Column('sender_id', sa.String(length=36), nullable=False),
        sa.Column('gift_transaction_id', sa.String(length=36), nullable=True),
        sa.Column('points_added', sa.BigInteger(), nullable=False),
        sa.Column('host_a_score_after', sa.BigInteger(), nullable=False),
        sa.Column('host_b_score_after', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['battle_id'], ['pk_battles.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['target_host_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_unicode_ci',
        mysql_engine='InnoDB'
        )
        op.create_index('ix_pk_score_events_battle_created', 'pk_score_events', ['battle_id', 'created_at'], unique=False)
        op.create_index(op.f('ix_pk_score_events_battle_id'), 'pk_score_events', ['battle_id'], unique=False)


def downgrade() -> None:
    raise RuntimeError("The baseline cannot be undone: it would drop every table.")
