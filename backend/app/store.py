import hashlib
import json
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from .config import load_config
from .trading.engine import account


def encode(value):
    if isinstance(value, Decimal):
        return {"$decimal": str(value)}
    raise TypeError("Unexpected persisted value")


def decode(obj):
    if set(obj) == {"$decimal"}:
        return Decimal(obj["$decimal"])
    return obj


def record(value):
    return Jsonb(value, dumps=lambda obj: json.dumps(obj, default=encode))


def digest(token):
    return hashlib.sha256(token.encode()).digest()


class Store:
    def __init__(self, dsn):
        try:
            params = conninfo_to_dict(dsn)
        except psycopg.ProgrammingError:
            raise ValueError("DATABASE_URL is not a valid PostgreSQL connection string") from None
        host = params.get("host", "").lower()
        if (not host.endswith(".neon.tech") or "," in host or "-pooler." in host
                or params.get("hostaddr") or params.get("service")
                or params.get("sslmode") not in {"require", "verify-ca", "verify-full"}):
            raise ValueError("Use a direct Neon PostgreSQL connection URL with TLS required")
        self.dsn = dsn

    def connect(self):
        return psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=10000")

    def migrate(self):
        with self.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(7123401)")
            conn.execute("CREATE TABLE IF NOT EXISTS pilot_migrations (name text PRIMARY KEY)")
            for file in sorted(Path(__file__).resolve().parents[1].joinpath("migrations").glob("*.sql")):
                if not conn.execute("SELECT 1 FROM pilot_migrations WHERE name=%s", (file.name,)).fetchone():
                    conn.execute(file.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO pilot_migrations VALUES (%s)", (file.name,))

    def login(self, subject, email, token, *, display_name=None, photo_url=None):
        initial = account()
        initial["_account_profile"] = {"display_name": display_name, "photo_url": photo_url}
        with self.connect() as conn:
            user_id, = conn.execute("""
                INSERT INTO pilot_users VALUES (%s,%s,%s,%s)
                ON CONFLICT (google_subject) DO UPDATE SET
                    email=excluded.email,
                    paper=jsonb_set(pilot_users.paper, '{_account_profile}', excluded.paper->'_account_profile')
                RETURNING id
            """, (uuid4(), subject, email, record(initial))).fetchone()
            conn.execute("DELETE FROM pilot_sessions WHERE expires_at <= now()")
            conn.execute("INSERT INTO pilot_sessions VALUES (%s,%s,now()+interval '8 hours')",
                         (digest(token), user_id))

    def identify(self, token):
        with self.connect() as conn:
            row = conn.execute("""
                SELECT user_id FROM pilot_sessions WHERE token_hash=%s AND expires_at > now()
            """, (digest(token),)).fetchone()
            return row[0] if row else None

    def logout(self, token):
        with self.connect() as conn:
            conn.execute("DELETE FROM pilot_sessions WHERE token_hash=%s", (digest(token),))

    def challenge(self, token, state, nonce, verifier):
        with self.connect() as conn:
            conn.execute("DELETE FROM pilot_oauth WHERE expires_at <= now()")
            conn.execute("INSERT INTO pilot_oauth VALUES (%s,%s,%s,%s,now()+interval '10 minutes')",
                         (digest(token), state, nonce, verifier))

    def consume(self, token):
        with self.connect() as conn:
            return conn.execute("""
                DELETE FROM pilot_oauth WHERE token_hash=%s AND expires_at > now()
                RETURNING state,nonce,verifier
            """, (digest(token),)).fetchone()

    def limited(self, bucket, limit):
        with self.connect() as conn:
            conn.execute("DELETE FROM pilot_rate WHERE expires_at <= now()")
            hits, = conn.execute("""
                INSERT INTO pilot_rate VALUES (%s,1,now()+interval '1 minute')
                ON CONFLICT (bucket) DO UPDATE SET hits=pilot_rate.hits+1
                RETURNING hits
            """, (bucket,)).fetchone()
            return hits > limit

    @contextmanager
    def edit(self, user_id):
        with self.connect() as conn:
            value, = conn.execute("SELECT paper::text FROM pilot_users WHERE id=%s FOR UPDATE",
                                  (user_id,)).fetchone()
            state = json.loads(value, object_hook=decode)
            yield conn, state
            conn.execute("UPDATE pilot_users SET paper=%s WHERE id=%s", (record(state), user_id))

    def read(self, user_id):
        with self.connect() as conn:
            value, email = conn.execute("""
                SELECT paper::text, email FROM pilot_users WHERE id=%s
            """, (user_id,)).fetchone()
            state = json.loads(value, object_hook=decode)
            profile = state.pop("_account_profile", {})
            return state, {
                "id": user_id,
                "display_name": profile.get("display_name") or email.partition("@")[0] or "BTCPilot account",
                "email": email,
                "photo_url": profile.get("photo_url"),
            }

    def save_credential(self, user_id, vault, synthetic_key):
        """Server-only storage boundary. No route enables Quidax onboarding."""
        envelope = vault.seal(user_id, synthetic_key)
        with self.connect() as conn:
            conn.execute("""
                INSERT INTO pilot_credentials(user_id,ciphertext) VALUES (%s,%s)
                ON CONFLICT (user_id) DO UPDATE
                SET ciphertext=excluded.ciphertext, updated_at=now()
            """, (user_id, envelope))

    def save_market(self, tick, observation, evaluated_at):
        with self.connect() as conn:
            conn.execute("""
                INSERT INTO pilot_market_observation VALUES ('btcngn',%s,%s,%s)
                ON CONFLICT (market) DO UPDATE SET
                    attempted_tick=excluded.attempted_tick,
                    observed=COALESCE(excluded.observed,pilot_market_observation.observed),
                    evaluated_at=COALESCE(excluded.evaluated_at,pilot_market_observation.evaluated_at)
                WHERE excluded.attempted_tick > pilot_market_observation.attempted_tick
            """, (tick, record(observation) if observation is not None else None, evaluated_at))

    def read_market(self):
        with self.connect() as conn:
            row = conn.execute("""
                SELECT attempted_tick,observed::text,evaluated_at
                FROM pilot_market_observation WHERE market='btcngn'
            """).fetchone()
        if row:
            tick, observed, evaluated_at = row
            return tick, json.loads(observed, object_hook=decode) if observed else None, evaluated_at
        return None

    def users_for_tick(self, tick):
        with self.connect() as conn:
            conn.execute("INSERT INTO pilot_ticks(tick) VALUES (%s) ON CONFLICT DO NOTHING", (tick,))
            return [row[0] for row in conn.execute("SELECT id FROM pilot_users ORDER BY id")]


if __name__ == "__main__":
    dsn = load_config()["DATABASE_URL"]
    if not dsn:
        raise SystemExit("DATABASE_URL is required")
    Store(dsn).migrate()
