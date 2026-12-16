-- Seed the `vip_level_configs` table with Tivoo's 19 Gifter Level milestones.
-- Safe to re-run: updates existing rows matched by primary key `level`.

INSERT INTO vip_level_configs
  (level, name, tier_bracket, min_coins_spent, badge_color_hex, frame_url, perks, is_active, created_at)
VALUES
  (1, 'Basic Gifter', 'basic', 100, '#9E9E9E', '', '["Basic Profile Frame"]', 1, UTC_TIMESTAMP()),
  (5, 'Bronze Gifter', 'bronze', 1500, '#CD7F32', '', '["Bronze Profile Frame"]', 1, UTC_TIMESTAMP()),
  (10, 'Silver Gifter', 'silver', 6000, '#D6DBDF', '', '["Silver Profile Frame"]', 1, UTC_TIMESTAMP()),
  (15, 'Gold Gifter', 'gold', 15000, '#FFD700', '', '["Gold Profile Frame", "Gold Level Badge", "Special Profile Effect"]', 1, UTC_TIMESTAMP()),
  (20, 'Premium Gold Gifter', 'premiumGold', 30000, '#FFC928', '', '["Premium Gold Profile Frame", "Animated Level Badge", "Exclusive Gifter Entrance Effect"]', 1, UTC_TIMESTAMP()),
  (25, 'Platinum Gifter', 'platinum', 60000, '#A4C2F4', '', '["Platinum Profile Frame", "Platinum Level Badge", "Premium Chat Recognition"]', 1, UTC_TIMESTAMP()),
  (30, 'Diamond Gifter', 'diamond', 120000, '#00E5FF', '', '["Diamond Profile Frame", "Animated Diamond Badge", "Special Live Room Entrance Effect"]', 1, UTC_TIMESTAMP()),
  (35, 'Royal Gifter', 'royal', 250000, '#E040FB', '', '["Royal Profile Frame", "Royal Level Badge", "Exclusive Profile Animation", "Special Gifter Recognition in Live Rooms"]', 1, UTC_TIMESTAMP()),
  (40, 'Elite Gifter', 'elite', 500000, '#FF6D00', '', '["Elite Profile Frame", "Elite Animated Badge", "Exclusive Live Room Entrance Effect", "Special Gifter Title"]', 1, UTC_TIMESTAMP()),
  (41, 'Elite Plus Gifter', 'elitePlus', 700000, '#FF3D00', '', '["Elite Plus Profile Frame", "Special Animated Badge", "Premium Profile Effect"]', 1, UTC_TIMESTAMP()),
  (42, 'Royal Elite Gifter', 'royalElite', 950000, '#9C27B0', '', '["Royal Elite Profile Frame", "Exclusive Royal Badge", "Special Entrance Animation"]', 1, UTC_TIMESTAMP()),
  (43, 'Legendary Gifter', 'legendary', 1300000, '#FF1744', '', '["Legendary Profile Frame", "Legendary Animated Badge", "Exclusive Live Room Entrance Effect"]', 1, UTC_TIMESTAMP()),
  (44, 'Legendary Plus Gifter', 'legendaryPlus', 1800000, '#FF0055', '', '["Legendary Plus Profile Frame", "Premium Animated Badge", "Exclusive Profile Decoration"]', 1, UTC_TIMESTAMP()),
  (45, 'Master Gifter', 'master', 2500000, '#7C4DFF', '', '["Master Profile Frame", "Master Gifter Badge", "Special Live Room Recognition"]', 1, UTC_TIMESTAMP()),
  (46, 'Grand Master Gifter', 'grandMaster', 3500000, '#651FFF', '', '["Grand Master Profile Frame", "Exclusive Animated Badge", "Premium Entrance Effect"]', 1, UTC_TIMESTAMP()),
  (47, 'Supreme Gifter', 'supreme', 5000000, '#FF007F', '', '["Supreme Profile Frame", "Supreme Gifter Badge", "Exclusive Profile Animation"]', 1, UTC_TIMESTAMP()),
  (48, 'Royal Supreme Gifter', 'royalSupreme', 7000000, '#AB47BC', '', '["Royal Supreme Profile Frame", "Special Royal Animated Badge", "Exclusive Live Room Entrance Effect"]', 1, UTC_TIMESTAMP()),
  (49, 'Mythical Gifter', 'mythical', 10000000, '#FF5252', '', '["Mythical Profile Frame", "Mythical Animated Badge", "Premium Entrance Animation"]', 1, UTC_TIMESTAMP()),
  (50, 'Ultimate Legend', 'ultimateLegend', 15000000, '#FFD700', '', '["Ultimate Legend Profile Frame", "Exclusive Level 50 Animated Badge", "Special Full Entrance Animation", "Exclusive Profile Effects", "Top-Level Gifter Recognition", "Special Level 50 Achievement Reward"]', 1, UTC_TIMESTAMP())
ON DUPLICATE KEY UPDATE
  name = VALUES(name),
  tier_bracket = VALUES(tier_bracket),
  min_coins_spent = VALUES(min_coins_spent),
  badge_color_hex = VALUES(badge_color_hex),
  frame_url = VALUES(frame_url),
  perks = VALUES(perks),
  is_active = VALUES(is_active);
