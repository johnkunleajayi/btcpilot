CREATE TABLE IF NOT EXISTS pilot_market_observation (
    market text PRIMARY KEY CHECK (market = 'btcngn'),
    attempted_tick bigint NOT NULL,
    observed jsonb,
    evaluated_at bigint
);
