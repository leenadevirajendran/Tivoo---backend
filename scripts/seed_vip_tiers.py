"""Seed the MySQL `vip_level_configs` table with Tivoo's 19 Gifter Level tiers.

Matches the 19 milestone levels (1..50), tier names, brackets, badge colors,
thresholds, and perks displayed in `lib/features/gifter_level/`.

Safe to run multiple times: existing rows (matched by primary key `level`) are
updated in place without duplicating records.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

from sqlalchemy.orm import Session

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.db.session import SessionLocal, init_db
from app.modules.leaderboards_vip.models import VipLevelConfig


@dataclass(frozen=True)
class SeedVipTierSpec:
    level: int
    name: str
    tier_bracket: str
    min_coins_spent: int
    badge_color_hex: str
    perks: tuple[str, ...]


VIP_TIERS_SEED: tuple[SeedVipTierSpec, ...] = (
    SeedVipTierSpec(1, "Basic Gifter", "basic", 100, "#9E9E9E", ("Basic Profile Frame",)),
    SeedVipTierSpec(5, "Bronze Gifter", "bronze", 1500, "#CD7F32", ("Bronze Profile Frame",)),
    SeedVipTierSpec(10, "Silver Gifter", "silver", 6000, "#D6DBDF", ("Silver Profile Frame",)),
    SeedVipTierSpec(
        15,
        "Gold Gifter",
        "gold",
        15000,
        "#FFD700",
        ("Gold Profile Frame", "Gold Level Badge", "Special Profile Effect"),
    ),
    SeedVipTierSpec(
        20,
        "Premium Gold Gifter",
        "premiumGold",
        30000,
        "#FFC928",
        ("Premium Gold Profile Frame", "Animated Level Badge", "Exclusive Gifter Entrance Effect"),
    ),
    SeedVipTierSpec(
        25,
        "Platinum Gifter",
        "platinum",
        60000,
        "#A4C2F4",
        ("Platinum Profile Frame", "Platinum Level Badge", "Premium Chat Recognition"),
    ),
    SeedVipTierSpec(
        30,
        "Diamond Gifter",
        "diamond",
        120000,
        "#00E5FF",
        ("Diamond Profile Frame", "Animated Diamond Badge", "Special Live Room Entrance Effect"),
    ),
    SeedVipTierSpec(
        35,
        "Royal Gifter",
        "royal",
        250000,
        "#E040FB",
        (
            "Royal Profile Frame",
            "Royal Level Badge",
            "Exclusive Profile Animation",
            "Special Gifter Recognition in Live Rooms",
        ),
    ),
    SeedVipTierSpec(
        40,
        "Elite Gifter",
        "elite",
        500000,
        "#FF6D00",
        (
            "Elite Profile Frame",
            "Elite Animated Badge",
            "Exclusive Live Room Entrance Effect",
            "Special Gifter Title",
        ),
    ),
    SeedVipTierSpec(
        41,
        "Elite Plus Gifter",
        "elitePlus",
        700000,
        "#FF3D00",
        ("Elite Plus Profile Frame", "Special Animated Badge", "Premium Profile Effect"),
    ),
    SeedVipTierSpec(
        42,
        "Royal Elite Gifter",
        "royalElite",
        950000,
        "#9C27B0",
        ("Royal Elite Profile Frame", "Exclusive Royal Badge", "Special Entrance Animation"),
    ),
    SeedVipTierSpec(
        43,
        "Legendary Gifter",
        "legendary",
        1300000,
        "#FF1744",
        ("Legendary Profile Frame", "Legendary Animated Badge", "Exclusive Live Room Entrance Effect"),
    ),
    SeedVipTierSpec(
        44,
        "Legendary Plus Gifter",
        "legendaryPlus",
        1800000,
        "#FF0055",
        ("Legendary Plus Profile Frame", "Premium Animated Badge", "Exclusive Profile Decoration"),
    ),
    SeedVipTierSpec(
        45,
        "Master Gifter",
        "master",
        2500000,
        "#7C4DFF",
        ("Master Profile Frame", "Master Gifter Badge", "Special Live Room Recognition"),
    ),
    SeedVipTierSpec(
        46,
        "Grand Master Gifter",
        "grandMaster",
        3500000,
        "#651FFF",
        ("Grand Master Profile Frame", "Exclusive Animated Badge", "Premium Entrance Effect"),
    ),
    SeedVipTierSpec(
        47,
        "Supreme Gifter",
        "supreme",
        5000000,
        "#FF007F",
        ("Supreme Profile Frame", "Supreme Gifter Badge", "Exclusive Profile Animation"),
    ),
    SeedVipTierSpec(
        48,
        "Royal Supreme Gifter",
        "royalSupreme",
        7000000,
        "#AB47BC",
        ("Royal Supreme Profile Frame", "Special Royal Animated Badge", "Exclusive Live Room Entrance Effect"),
    ),
    SeedVipTierSpec(
        49,
        "Mythical Gifter",
        "mythical",
        10000000,
        "#FF5252",
        ("Mythical Profile Frame", "Mythical Animated Badge", "Premium Entrance Animation"),
    ),
    SeedVipTierSpec(
        50,
        "Ultimate Legend",
        "ultimateLegend",
        15000000,
        "#FFD700",
        (
            "Ultimate Legend Profile Frame",
            "Exclusive Level 50 Animated Badge",
            "Special Full Entrance Animation",
            "Exclusive Profile Effects",
            "Top-Level Gifter Recognition",
            "Special Level 50 Achievement Reward",
        ),
    ),
)


def seed_vip_tiers(db: Session) -> tuple[int, int]:
    """Insert or update all 19 Gifter Level tiers idempotently."""
    inserted = 0
    updated = 0
    for spec in VIP_TIERS_SEED:
        existing = db.get(VipLevelConfig, spec.level)
        perks_list = list(spec.perks)
        if existing is None:
            db.add(
                VipLevelConfig(
                    level=spec.level,
                    name=spec.name,
                    tier_bracket=spec.tier_bracket,
                    min_coins_spent=spec.min_coins_spent,
                    badge_color_hex=spec.badge_color_hex,
                    frame_url="",
                    perks=perks_list,
                    is_active=True,
                )
            )
            inserted += 1
        else:
            changed = (
                existing.name != spec.name
                or existing.tier_bracket != spec.tier_bracket
                or existing.min_coins_spent != spec.min_coins_spent
                or existing.badge_color_hex != spec.badge_color_hex
                or list(existing.perks or []) != perks_list
                or not existing.is_active
            )
            if changed:
                existing.name = spec.name
                existing.tier_bracket = spec.tier_bracket
                existing.min_coins_spent = spec.min_coins_spent
                existing.badge_color_hex = spec.badge_color_hex
                existing.perks = perks_list
                existing.is_active = True
                updated += 1
    db.commit()
    return inserted, updated


def main() -> None:
    settings = get_settings()
    init_db()
    with SessionLocal() as db:
        inserted, updated = seed_vip_tiers(db)
    print(
        f"VIP tiers seed complete for '{settings.db_name}': "
        f"inserted={inserted}, updated={updated}, total={len(VIP_TIERS_SEED)}"
    )


if __name__ == "__main__":
    main()
