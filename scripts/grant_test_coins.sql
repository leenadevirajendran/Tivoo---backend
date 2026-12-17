-- TEST ONLY - do not use in production
-- Grants 5,000 test coins to a single user identified by email by atomically
-- updating `user_wallets` and inserting a matching `wallet_ledger_entries` row.
-- Note: `wallet_ledger_entries` stores the unique idempotency key in `reference_id`
-- (with `reference_type = 'admin_grant'`), since `wallet_ledger_entries` has no separate
-- `idempotency_key` column in the SQLAlchemy model.
-- How to run: Open Hostinger phpMyAdmin -> select your `tivoo` database -> SQL tab ->
-- replace the email below if needed -> paste and run.

SET @target_email = 'heartisticc.creationz@gmail.com';
SET @grant_coins = 5000;
SET @idempotency_key = CONCAT('admin_grant_', UUID());

START TRANSACTION;

SET @target_user_id = (
    SELECT `id`
    FROM `users`
    WHERE LOWER(`email`) = LOWER(@target_email)
    LIMIT 1
);

INSERT INTO `user_wallets` (
    `user_id`,
    `coins_balance`,
    `diamonds_balance`,
    `total_coins_spent`,
    `total_diamonds_earned`,
    `vip_level`,
    `updated_at`
)
SELECT
    u.`id`,
    @grant_coins,
    0,
    0,
    0,
    0,
    UTC_TIMESTAMP()
FROM `users` u
WHERE u.`id` = @target_user_id
ON DUPLICATE KEY UPDATE
    `coins_balance` = `coins_balance` + @grant_coins,
    `updated_at` = UTC_TIMESTAMP();

INSERT INTO `wallet_ledger_entries` (
    `id`,
    `user_id`,
    `entry_type`,
    `currency`,
    `delta_amount`,
    `balance_after`,
    `reference_type`,
    `reference_id`,
    `description`,
    `created_at`
)
SELECT
    UUID(),
    uw.`user_id`,
    'admin_grant',
    'coins',
    @grant_coins,
    uw.`coins_balance`,
    'admin_grant',
    @idempotency_key,
    CONCAT('TEST ONLY: Admin grant (+', @grant_coins, ' coins)'),
    UTC_TIMESTAMP()
FROM `user_wallets` uw
WHERE uw.`user_id` = @target_user_id
  AND NOT EXISTS (
      SELECT 1
      FROM `wallet_ledger_entries` wle
      WHERE wle.`reference_type` = 'admin_grant'
        AND wle.`reference_id` = @idempotency_key
  );

COMMIT;

-- Verify resulting balance & ledger entry
SELECT
    u.`id` AS user_id,
    u.`email`,
    uw.`coins_balance`,
    wle.`entry_type`,
    wle.`delta_amount`,
    wle.`balance_after`,
    wle.`reference_id` AS idempotency_key
FROM `users` u
JOIN `user_wallets` uw ON uw.`user_id` = u.`id`
LEFT JOIN `wallet_ledger_entries` wle
    ON wle.`user_id` = u.`id`
   AND wle.`reference_id` = @idempotency_key
WHERE u.`id` = @target_user_id;
