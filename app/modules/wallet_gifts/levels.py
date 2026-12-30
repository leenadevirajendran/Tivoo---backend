"""Gifter level shown next to a person (profile, live chat, live host).

The level is `user_wallets.vip_level`, which the server recomputes from total coins spent on
gifts every time a gift is sent (see wallet_gifts.service and the tiers in vip_level_configs).
Read-only: nothing here changes a wallet.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.models.user import User
from app.modules.wallet_gifts.models import UserWallet


def gifter_level(db: Session | None, user: User | None) -> int:
    if user is None:
        return 0
    session = db or object_session(user)
    if session is None:
        return 0
    wallet = session.get(UserWallet, user.id)
    return int(wallet.vip_level or 0) if wallet else 0


def gifter_levels(db: Session, user_ids: set[str]) -> dict[str, int]:
    if not user_ids:
        return {}
    rows = db.execute(
        select(UserWallet.user_id, UserWallet.vip_level).where(UserWallet.user_id.in_(user_ids))
    ).all()
    return {uid: int(level or 0) for uid, level in rows}
