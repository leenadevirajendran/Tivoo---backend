"""Seed the MySQL `gift_catalog` table with Tivoo's virtual gifts.

Matches the gift codes, names, coin prices (`coin_cost`), categories, icons,
taglines, and Flutter image/animation asset paths defined in
`lib/features/gift/gift_options.dart` and `lib/core/constants/app_assets.dart`.
Safe to run multiple times: existing rows (matched by unique `code`) are
updated in place if changed or skipped if identical, never duplicated.

How to run (against Hostinger MySQL from Render Shell without secrets in code):
1. Confirm `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, and
   `JWT_SECRET_KEY` are configured under Render Dashboard -> Environment.
   Render injects those environment variables automatically; never put
   passwords in this file or commit `.env`.
2. Open Render Dashboard -> your backend Web Service -> **Shell**.
3. Run:
       python scripts/seed_gifts.py
4. Re-run to verify idempotency (second run reports `inserted=0, updated=0, skipped=22`)
   and check `GET /api/gifts` to confirm all items are live.

Local run (from `/backend` using `.env`):
    .venv/bin/python scripts/seed_gifts.py
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.db.session import SessionLocal, init_db
from app.modules.wallet_gifts.models import GiftCatalog


@dataclass(frozen=True)
class SeedGiftSpec:
    code: str
    name: str
    category: str
    icon: str
    coin_cost: int
    animation_url: str
    tagline: str
    sort_order: int


GIFT_CATALOG_SEED: tuple[SeedGiftSpec, ...] = (
    SeedGiftSpec(
        code="gift_search_ufo",
        name="Search UFO",
        category="Popular",
        icon="🛸",
        coin_cost=2000,
        animation_url="assets/new gift/search.lottie",
        tagline="Cosmic Alien Beam & Interstellar Search",
        sort_order=1,
    ),
    SeedGiftSpec(
        code="gift_video_fox",
        name="Kitsune Fox",
        category="Luxury",
        icon="🦊",
        coin_cost=8000,
        animation_url="assets/gifts/video1_fox.mp4",
        tagline="Nine-Tailed Celestial Kitsune Awakening",
        sort_order=2,
    ),
    SeedGiftSpec(
        code="gift_video_dragon",
        name="Celestial Dragon",
        category="Luxury",
        icon="🐉",
        coin_cost=12000,
        animation_url="assets/gifts/video2_dragon.mp4",
        tagline="Mythic White Dragon of Fortune & Power",
        sort_order=3,
    ),
    SeedGiftSpec(
        code="gift_video_bunny",
        name="Love Bunny",
        category="Love",
        icon="🐰",
        coin_cost=1500,
        animation_url="assets/gifts/video3_bunny.mp4",
        tagline="Heartfelt Melody & Sweet Kisses",
        sort_order=4,
    ),
    SeedGiftSpec(
        code="gift_video_target",
        name="Cupid Target",
        category="Love",
        icon="🎯",
        coin_cost=800,
        animation_url="assets/gifts/video4_target.mp4",
        tagline="Love Arrow Direct Hit to the Heart",
        sort_order=5,
    ),
    SeedGiftSpec(
        code="gift_ani7_crown",
        name="Royal Crown",
        category="Luxury",
        icon="👑",
        coin_cost=50000,
        animation_url="assets/Ani7.png",
        tagline="Grand Coronation & Sovereign Glory",
        sort_order=6,
    ),
    SeedGiftSpec(
        code="gift_ani3_vehicle",
        name="Angel Vehicle",
        category="Luxury",
        icon="🕊️",
        coin_cost=35000,
        animation_url="assets/Ani3.png",
        tagline="Celestial Chariot of Divine Blessings",
        sort_order=7,
    ),
    SeedGiftSpec(
        code="gift_ani2_horse",
        name="Golden Horse",
        category="Popular",
        icon="🐎",
        coin_cost=25000,
        animation_url="assets/Ani2.png",
        tagline="Majestic Golden Steed of Triumph",
        sort_order=8,
    ),
    SeedGiftSpec(
        code="gift_ani5_castle",
        name="Love Castle",
        category="Love",
        icon="🏰",
        coin_cost=100000,
        animation_url="assets/gifts/love_castle_actor.png",
        tagline="Fairytale Kingdom of Everlasting Love",
        sort_order=9,
    ),
    SeedGiftSpec(
        code="gift_rocket",
        name="Galaxy Rocket",
        category="Popular",
        icon="🚀",
        coin_cost=1000,
        animation_url="assets/gifts/galaxy_rocket_hero.png",
        tagline="Cosmic Ascent Across the Stars",
        sort_order=10,
    ),
    SeedGiftSpec(
        code="gift_golden_lion",
        name="Golden Lion",
        category="Special",
        icon="🦁",
        coin_cost=5000,
        animation_url="assets/gifts/golden_lion_hero.png",
        tagline="Courage, Power and Untamed Royalty",
        sort_order=11,
    ),
    SeedGiftSpec(
        code="gift_ani6_car",
        name="Luxury Car",
        category="Popular",
        icon="🏎️",
        coin_cost=500,
        animation_url="assets/Ani6.png",
        tagline="High Speed Cyber Supercar Rush",
        sort_order=12,
    ),
    SeedGiftSpec(
        code="gift_flowers",
        name="Flowers",
        category="Popular",
        icon="💐",
        coin_cost=200,
        animation_url="assets/gift_flowers.png",
        tagline="Fresh Floral Bouquet of Joy",
        sort_order=13,
    ),
    SeedGiftSpec(
        code="gift_super_car",
        name="Super Car",
        category="Popular",
        icon="🏎️",
        coin_cost=500,
        animation_url="assets/gift_super_car.png",
        tagline="Turbocharged Moving Supercar",
        sort_order=14,
    ),
    SeedGiftSpec(
        code="gift_yacht",
        name="Luxury Yacht",
        category="Luxury",
        icon="🛥️",
        coin_cost=5000,
        animation_url="assets/gifts/luxury_yacht_actor.png",
        tagline="Ocean Sunset Cruise of Extravagance",
        sort_order=15,
    ),
    SeedGiftSpec(
        code="gift_diamond_wings",
        name="Diamond Wings",
        category="Love",
        icon="💎",
        coin_cost=10000,
        animation_url="assets/gifts/diamond_wings_hero.png",
        tagline="Prismatic Luminous Wings of Glory",
        sort_order=16,
    ),
    SeedGiftSpec(
        code="gift_ani4_throne",
        name="Star Throne",
        category="Special",
        icon="👑",
        coin_cost=5000,
        animation_url="assets/gifts/star_throne_actor.png",
        tagline="Throne of Stars & Sovereign Rule",
        sort_order=17,
    ),
    SeedGiftSpec(
        code="gift_ani10_roses",
        name="Roses",
        category="Romantic",
        icon="🌹",
        coin_cost=100000,
        animation_url="assets/gifts/roses_stream_hero.jpg",
        tagline="Bloom, Spread, Touch Hearts",
        sort_order=18,
    ),
    SeedGiftSpec(
        code="gift_ani1_whale",
        name="Ocean Dolphin",
        category="Special",
        icon="🐬",
        coin_cost=10000,
        animation_url="assets/gifts/ocean_dolphin_hero.jpg",
        tagline="Freedom, Peace, New Beginnings",
        sort_order=19,
    ),
    SeedGiftSpec(
        code="gift_rose",
        name="Rose",
        category="Popular",
        icon="🌹",
        coin_cost=10,
        animation_url="assets/gift_rose.png",
        tagline="A Single Blossom of Affection",
        sort_order=20,
    ),
    SeedGiftSpec(
        code="gift_love",
        name="Heart",
        category="Love",
        icon="💖",
        coin_cost=50,
        animation_url="assets/gift_love.png",
        tagline="Pure Warm Love",
        sort_order=21,
    ),
    SeedGiftSpec(
        code="gift_diamond",
        name="Diamond",
        category="Luxury",
        icon="💎",
        coin_cost=500,
        animation_url="assets/gift_diamond.png",
        tagline="Sparkling Brilliant Gem",
        sort_order=22,
    ),
)


def seed_gifts(db: Session) -> tuple[int, int, int]:
    """Insert missing gifts or update changed rows in `gift_catalog`."""
    settings = get_settings()
    rate = settings.gift_coin_to_diamond_rate
    inserted = 0
    updated = 0
    skipped = 0

    for item in GIFT_CATALOG_SEED:
        diamond_value = max(1, int(round(item.coin_cost * rate)))
        existing = db.scalar(select(GiftCatalog).where(GiftCatalog.code == item.code))

        if existing is None:
            db.add(
                GiftCatalog(
                    code=item.code,
                    name=item.name,
                    category=item.category,
                    icon=item.icon,
                    animation_url=item.animation_url,
                    coin_cost=item.coin_cost,
                    diamond_value=diamond_value,
                    tagline=item.tagline,
                    sort_order=item.sort_order,
                    is_active=True,
                )
            )
            inserted += 1
            continue

        desired = {
            "name": item.name,
            "category": item.category,
            "icon": item.icon,
            "animation_url": item.animation_url,
            "coin_cost": item.coin_cost,
            "diamond_value": diamond_value,
            "tagline": item.tagline,
            "sort_order": item.sort_order,
            "is_active": True,
        }
        changed = False
        for field, value in desired.items():
            if getattr(existing, field) != value:
                setattr(existing, field, value)
                changed = True

        if changed:
            updated += 1
        else:
            skipped += 1

    db.commit()
    return inserted, updated, skipped


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        inserted, updated, skipped = seed_gifts(db)
        print(
            f"[seed_gifts] Gift catalog synced: inserted={inserted}, "
            f"updated={updated}, skipped={skipped}, total={len(GIFT_CATALOG_SEED)}"
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
