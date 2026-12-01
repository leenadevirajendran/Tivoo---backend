-- Seed Tivoo's `gift_catalog` table (22 virtual gifts matching `lib/features/gift/gift_options.dart`).
-- How to run: Open Hostinger phpMyAdmin -> select your `tivoo` database -> SQL tab -> paste and run.
-- Safe to run twice: uses `ON DUPLICATE KEY UPDATE` on the unique `code` column.

INSERT INTO `gift_catalog` (
    `id`,
    `code`,
    `name`,
    `category`,
    `icon`,
    `animation_url`,
    `coin_cost`,
    `diamond_value`,
    `tagline`,
    `sort_order`,
    `is_active`,
    `created_at`
)
VALUES
    (UUID(), 'gift_search_ufo', 'Search UFO', 'Popular', '🛸', 'assets/new gift/search.lottie', 2000, 1400, 'Cosmic Alien Beam & Interstellar Search', 1, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_video_fox', 'Kitsune Fox', 'Luxury', '🦊', 'assets/gifts/video1_fox.mp4', 8000, 5600, 'Nine-Tailed Celestial Kitsune Awakening', 2, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_video_dragon', 'Celestial Dragon', 'Luxury', '🐉', 'assets/gifts/video2_dragon.mp4', 12000, 8400, 'Mythic White Dragon of Fortune & Power', 3, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_video_bunny', 'Love Bunny', 'Love', '🐰', 'assets/gifts/video3_bunny.mp4', 1500, 1050, 'Heartfelt Melody & Sweet Kisses', 4, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_video_target', 'Cupid Target', 'Love', '🎯', 'assets/gifts/video4_target.mp4', 800, 560, 'Love Arrow Direct Hit to the Heart', 5, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani7_crown', 'Royal Crown', 'Luxury', '👑', 'assets/Ani7.png', 50000, 35000, 'Grand Coronation & Sovereign Glory', 6, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani3_vehicle', 'Angel Vehicle', 'Luxury', '🕊️', 'assets/Ani3.png', 35000, 24500, 'Celestial Chariot of Divine Blessings', 7, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani2_horse', 'Golden Horse', 'Popular', '🐎', 'assets/Ani2.png', 25000, 17500, 'Majestic Golden Steed of Triumph', 8, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani5_castle', 'Love Castle', 'Love', '🏰', 'assets/gifts/love_castle_actor.png', 100000, 70000, 'Fairytale Kingdom of Everlasting Love', 9, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_rocket', 'Galaxy Rocket', 'Popular', '🚀', 'assets/gifts/galaxy_rocket_hero.png', 1000, 700, 'Cosmic Ascent Across the Stars', 10, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_golden_lion', 'Golden Lion', 'Special', '🦁', 'assets/gifts/golden_lion_hero.png', 5000, 3500, 'Courage, Power and Untamed Royalty', 11, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani6_car', 'Luxury Car', 'Popular', '🏎️', 'assets/Ani6.png', 500, 350, 'High Speed Cyber Supercar Rush', 12, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_flowers', 'Flowers', 'Popular', '💐', 'assets/gift_flowers.png', 200, 140, 'Fresh Floral Bouquet of Joy', 13, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_super_car', 'Super Car', 'Popular', '🏎️', 'assets/gift_super_car.png', 800, 560, 'Turbocharged Moving Supercar', 14, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_yacht', 'Luxury Yacht', 'Luxury', '🛥️', 'assets/gifts/luxury_yacht_actor.png', 5000, 3500, 'Ocean Sunset Cruise of Extravagance', 15, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_diamond_wings', 'Diamond Wings', 'Love', '💎', 'assets/gifts/diamond_wings_hero.png', 10000, 7000, 'Prismatic Luminous Wings of Glory', 16, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani4_throne', 'Star Throne', 'Special', '👑', 'assets/gifts/star_throne_actor.png', 5000, 3500, 'Throne of Stars & Sovereign Rule', 17, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani10_roses', 'Roses', 'Love', '🌹', 'assets/gifts/roses_stream_hero.jpg', 1000, 700, 'Bloom, Spread, Touch Hearts', 18, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_ani1_whale', 'Ocean Dolphin', 'Special', '🐬', 'assets/gifts/ocean_dolphin_hero.jpg', 10000, 7000, 'Freedom, Peace, New Beginnings', 19, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_rose', 'Rose', 'Popular', '🌹', 'assets/gift_rose.png', 10, 7, 'A Single Blossom of Affection', 20, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_love', 'Heart', 'Love', '💖', 'assets/gift_love.png', 50, 35, 'Pure Warm Love', 21, 1, UTC_TIMESTAMP()),
    (UUID(), 'gift_diamond', 'Diamond', 'Luxury', '💎', 'assets/gift_diamond.png', 500, 350, 'Sparkling Brilliant Gem', 22, 1, UTC_TIMESTAMP())
ON DUPLICATE KEY UPDATE
    `name` = VALUES(`name`),
    `category` = VALUES(`category`),
    `icon` = VALUES(`icon`),
    `animation_url` = VALUES(`animation_url`),
    `coin_cost` = VALUES(`coin_cost`),
    `diamond_value` = VALUES(`diamond_value`),
    `tagline` = VALUES(`tagline`),
    `sort_order` = VALUES(`sort_order`),
    `is_active` = VALUES(`is_active`);
