"""Read backend settings, with local defaults from backend/.env."""

import os
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
ENVIRONMENT_KEYS = (
    "DATABASE_URL",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_REDIRECT_URI",
    "CRON_SECRET",
    "PAPER_FIXTURE",
    "QUIDAX_VAULT_KEY",
    "QUIDAX_LIVE_ENABLED",
    "QUIDAX_MARKET_DATA_KEY",
)


def load_config(overrides=None):
    local = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False)
    settings = {key: os.environ.get(key, local.get(key)) for key in ENVIRONMENT_KEYS}
    return {**settings, **(overrides or {})}
