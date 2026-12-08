CREATE TABLE pilot_users (
    id uuid PRIMARY KEY,
    google_subject text UNIQUE NOT NULL,
    email text NOT NULL,
    paper jsonb NOT NULL
);
CREATE TABLE pilot_credentials (
    user_id uuid PRIMARY KEY REFERENCES pilot_users(id) ON DELETE CASCADE,
    ciphertext bytea NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE pilot_sessions (
    token_hash bytea PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES pilot_users(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE TABLE pilot_oauth (
    token_hash bytea PRIMARY KEY,
    state text NOT NULL,
    nonce text NOT NULL,
    verifier text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE pilot_rate (
    bucket text PRIMARY KEY,
    hits integer NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE pilot_ticks (
    tick bigint PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE pilot_user_ticks (
    tick bigint NOT NULL REFERENCES pilot_ticks(tick),
    user_id uuid NOT NULL REFERENCES pilot_users(id) ON DELETE CASCADE,
    PRIMARY KEY (tick, user_id)
);
REVOKE ALL ON pilot_users, pilot_credentials, pilot_sessions, pilot_oauth,
    pilot_rate, pilot_ticks, pilot_user_ticks FROM PUBLIC;
