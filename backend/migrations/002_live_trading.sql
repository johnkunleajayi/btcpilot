CREATE TABLE pilot_live_accounts (
    user_id uuid PRIMARY KEY REFERENCES pilot_users(id) ON DELETE CASCADE,
    exchange_user text UNIQUE,
    ciphertext bytea,
    state jsonb NOT NULL,
    last_tick bigint,
    CHECK ((exchange_user IS NULL) = (ciphertext IS NULL))
);
CREATE INDEX pilot_live_schedule ON pilot_live_accounts (last_tick NULLS FIRST, user_id)
WHERE ciphertext IS NOT NULL;
REVOKE ALL ON pilot_live_accounts FROM PUBLIC;
