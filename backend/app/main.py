import logging
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import logging
import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, RedirectResponse
from psycopg import Error as DatabaseError
from psycopg.errors import UniqueViolation
from starlette.concurrency import run_in_threadpool
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token
from pydantic import BaseModel, ConfigDict, Field

from .chart_market import chart_router
from .config import load_config
from .trading.engine import FEE, PENDING, amount, audit, cancel, override, reconcile_paper, reserve, reset, sell_terms
from .trading.scheduler import fixture, run_tick, synthetic_market
from .security import CredentialVault, equal, pkce, token
from .trading.live import (buy_reservation, fresh_state, pending, retained, sale_terms as live_sale_terms,
                           target)
from .trading.live_service import LiveService
from .trading.market import dashboard_market, observe_market
from .trading.quidax import QuidaxConnectionError
from .store import Store

SESSION = "pilot_session"
CHALLENGE = "pilot_oauth"


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    agree: bool | None = None
    enable: bool | None = None
    allocation: str | None = Field(default=None, max_length=32)
    reset_id: str | None = Field(default=None, max_length=32)
    slot: str | None = Field(default=None, max_length=32)
    holding: str | None = Field(default=None, max_length=32)
    price: str | None = Field(default=None, max_length=32)


def json_response(data, status=200):
    return JSONResponse(jsonable_encoder(data, custom_encoder={Decimal: str}), status_code=status)


def google_photo_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme == "https" and url.netloc in {
        "lh3.googleusercontent.com", "lh4.googleusercontent.com",
        "lh5.googleusercontent.com", "lh6.googleusercontent.com",
    } and url.path and not url.fragment:
        return value
    return None


def create_app(config=None, store=None):
    config = load_config(config)
    application = FastAPI(title="BTCPilot", docs_url=None, redoc_url=None, openapi_url=None)
    application.include_router(chart_router)
    callback = config["GOOGLE_REDIRECT_URI"] or ""
    origin = urlsplit(callback)
    loopback = origin.hostname in {"localhost", "127.0.0.1"} and origin.scheme == "http"
    if callback and (
        not (loopback or (origin.scheme == "https" and origin.hostname))
        or origin.path != "/api/auth/callback" or origin.query or origin.fragment or origin.username
    ):
        raise ValueError("Set GOOGLE_REDIRECT_URI to the frontend /api/auth/callback URL")
    if config["CRON_SECRET"] and len(config["CRON_SECRET"]) < 32:
        raise ValueError("CRON_SECRET must have at least 32 characters")
    db = store or (Store(config["DATABASE_URL"]) if config["DATABASE_URL"] else None)

    vault = CredentialVault(config["QUIDAX_VAULT_KEY"]) if config["QUIDAX_VAULT_KEY"] else None
    live = LiveService(db, vault, config["QUIDAX_LIVE_ENABLED"] == "true")

    @application.middleware("http")
    async def headers(request, call_next):
        if (request.url.path.startswith(("/api/action/", "/api/live/"))
                and request.method == "POST" and len(await request.body()) > 8192):
            response = JSONResponse({"detail": "Request is too large"}, status_code=413)
        else:
            response = await call_next(request)
        if not request.url.path.startswith("/api/chart/btcngn/") or "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        response.headers.update({
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        })
        return response

    def require_db():
        if db is None:
            raise HTTPException(503, "The paper database is not configured")

    def cookie(response, name, value, seconds):
        response.set_cookie(name, value, max_age=seconds, httponly=True,
                            secure=not loopback, samesite="lax", path="/")
        return response

    def signed_in(request):
        require_db()
        session = request.cookies.get(SESSION, "")
        subject = db.identify(session) if session else None
        if subject is None:
            raise HTTPException(401, "Sign in to continue")
        return subject, session

    @application.get("/api/dashboard")
    def dashboard(request: Request, mode: str = "paper"):
        session = request.cookies.get(SESSION, "")
        if not session:
            return {"authenticated": False}
        require_db()
        user = db.identify(session)
        if not user:
            return {"authenticated": False}
        state, profile = db.read(user)
        metadata = {}
        live_mode = mode == "live"
        if live_mode:
            connected, state = live.get(user) if vault else (False, fresh_state())
            metadata = {
                "live": True, "connection": ("error" if state["error"] else
                                             "connected" if connected else "disconnected"),
                "connected": connected, "wallet_at": state["wallet_at"],
                "live_error": state["error"] or state.get("market_error"),
                "wallet_ngn": state["wallet"]["ngn"]["balance"] if state["wallet"] else None,
                "can_connect": vault is not None, "execution_enabled": live.enabled,
            }
        can_buy = state["buy"] and (
            connected and live.enabled and not any(o["status"] == "unknown" for o in pending(state))
            if live_mode else state["consent"]
        )
        market = dashboard_market(db.read_market(), state, can_buy=can_buy, now=int(time.time()))
        quote = state.get("last_quote")
        slots = []
        for slot in state["slots"]:
            live_details = {}
            market_bid = market.get("bid")
            if live_mode:
                sale = live_sale_terms(slot)
                qty, sell_target = target(slot, sale)
                basis = sale.basis
                retained_qty, retained_cost = retained(state, slot)
                live_details = {
                    "disposed_cost": basis, "retained_qty": retained_qty, "retained_cost": retained_cost,
                    "retained_value": retained_qty * market_bid if market_bid is not None else None,
                    "buying_allowance": max(Decimal(0), slot["budget"] - slot["cost"] - retained_cost),
                    "realized_modeled": any(
                        fill.get("fee_source") != "reported"
                        for order in state["orders"].values() if order["slot"] == slot["id"] and order["side"] == "sell"
                        for fill in order["fills"].values()
                    ),
                }
            else:
                qty, sell_target = sell_terms(slot)
                basis = slot["cost"]
            multiplier = 1 if live_mode else 1 - FEE
            market_profit = (qty * market_bid * multiplier - basis
                             if qty and market_bid is not None else None)
            slots.append({
                **slot, **live_details, "sell_target": sell_target, "market_profit": market_profit,
                "market_return": market_profit * 100 / basis
                if market_profit is not None and basis else None,
                "estimated": qty * quote["bid"] * multiplier - basis
                if quote and (qty if live_mode else slot["qty"]) else None,
                "average_buy": slot["buy_value"] / slot["buy_qty"] if slot["buy_qty"] else None,
            })
        reserved = (sum((buy_reservation(o)
                         for o in pending(state) if o["side"] == "buy"), Decimal(0))
                    if live_mode else reserve(state))
        orders = list(state["orders"].values())
        if live_mode:
            orders = [{key: order[key] for key in (
                "id", "side", "qty", "status", "limit", "exchange_id", "remaining", "fills"
            )} for order in orders]
        return json_response({
            **metadata,
            "authenticated": True, "profile": profile, "csrf": pkce(session), "reset_id": uuid4().hex,
            "consent": state["consent"], "buy": state["buy"], "sell": state["sell"],
            "available": (None if state["wallet"] is None else max(Decimal(0), state["cash"] - reserved))
            if live_mode else state["cash"] - reserved,
            "reserved": reserved, "btc": None if live_mode and state["wallet"] is None else state["btc"],
            "slots": slots, "archive": state["archive"], "orders": orders, "market": market,
        })

    @application.get("/api/auth/google")
    def google(request: Request):
        require_db()
        if not callback or not config["GOOGLE_CLIENT_ID"] or not config["GOOGLE_CLIENT_SECRET"]:
            raise HTTPException(503, "Google sign-in is not configured")
        if db.limited("oauth:" + (request.client.host if request.client else "unknown"), 20):
            raise HTTPException(429, "Try signing in again in a minute")
        challenge, state, nonce, verifier = (token() for _ in range(4))
        db.challenge(challenge, state, nonce, verifier)
        query = urlencode(dict(client_id=config["GOOGLE_CLIENT_ID"], redirect_uri=callback,
                               response_type="code", scope="openid email profile", state=state,
                               nonce=nonce, code_challenge=pkce(verifier), code_challenge_method="S256"))
        return cookie(RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + query, 302),
                      CHALLENGE, challenge, 600)

    @application.get("/api/auth/callback")
    def google_callback(request: Request, state: str = "", code: str = ""):
        require_db()
        if db.limited("callback:" + (request.client.host if request.client else "unknown"), 20):
            raise HTTPException(429, "Try signing in again in a minute")
        challenge = request.cookies.get(CHALLENGE)
        row = db.consume(challenge) if challenge else None
        if not row or not equal(row[0], state) or not code:
            raise HTTPException(400, "Google sign-in could not be verified")
        nonce, verifier = row[1:]
        try:
            response = requests.post("https://oauth2.googleapis.com/token", timeout=8,
                                     allow_redirects=False, data=dict(
                                         client_id=config["GOOGLE_CLIENT_ID"],
                                         client_secret=config["GOOGLE_CLIENT_SECRET"],
                                         redirect_uri=callback, code=code,
                                         grant_type="authorization_code", code_verifier=verifier))
            response.raise_for_status()
            claims = verify_oauth2_token(response.json()["id_token"], GoogleRequest(),
                                         config["GOOGLE_CLIENT_ID"])
        except (requests.RequestException, GoogleAuthError, KeyError, ValueError):
            raise HTTPException(400, "Google sign-in could not be verified") from None
        if (not equal(claims.get("nonce"), nonce) or not claims.get("sub")
                or not claims.get("email") or claims.get("email_verified") is not True
                or claims.get("azp", config["GOOGLE_CLIENT_ID"]) != config["GOOGLE_CLIENT_ID"]):
            raise HTTPException(400, "Google sign-in could not be verified")
        old = request.cookies.get(SESSION)
        if old:
            db.logout(old)
        session = token()
        name = claims.get("name")
        db.login(claims["sub"], claims["email"], session,
                 display_name=name.strip()[:200] or None if isinstance(name, str) else None,
                 photo_url=google_photo_url(claims.get("picture")))
        result = cookie(RedirectResponse("/", 303), SESSION, session, 28800)
        return cookie(result, CHALLENGE, "", 0)

    @application.post("/api/action/{operation}")
    def action(request: Request, operation: str, payload: Action):
        user, session = signed_in(request)
        if not equal(request.headers.get("x-csrf-token"), pkce(session)):
            raise HTTPException(403, "Invalid form token")
        if db.limited("mutation:" + str(user), 30):
            raise HTTPException(429, "Try again in a minute")
        if operation == "logout":
            db.logout(session)
            return cookie(json_response({"ok": True}), SESSION, "", 0)
        try:
            with db.edit(user) as (_, state):
                if operation == "consent" and payload.agree is True:
                    if not state["consent"]:
                        state["consent"] = True
                        audit(state, "paper_consent", version=1)
                elif operation in {"buy", "sell"} and payload.enable is not None:
                    if payload.enable and (not state["consent"] or not state["slots"]):
                        raise ValueError("Authorize paper trading and set an allocation first")
                    state[operation] = payload.enable
                    if not state[operation]:
                        for order in state["orders"].values():
                            if order["side"] == operation and order["status"] in PENDING:
                                reconcile_paper(order)
                                cancel(state, order)
                    audit(state, "paper_toggle", side=operation, enabled=state[operation])
                elif operation == "reset":
                    if not payload.allocation or not re.fullmatch("[0-9a-f]{32}", payload.reset_id or ""):
                        raise ValueError("Enter a valid allocation")
                    reset(state, Decimal(payload.allocation), payload.reset_id)
                elif operation in {"preview", "target"}:
                    slot = next((s for s in state["slots"] if s["id"] == payload.slot), None)
                    if slot is None:
                        raise HTTPException(404, "Position not found")
                    if not slot["holding"] or slot["holding"] != payload.holding:
                        raise ValueError("This holding changed. Open the current position to edit its target.")
                    target = amount(payload.price or "", Decimal(1))
                    if operation == "preview":
                        qty, _ = sell_terms(slot)
                        if not qty:
                            raise ValueError("No sellable paper BTC")
                        profit = qty * target * (1 - FEE) - slot["cost"]
                        return json_response(dict(qty=qty, target=target, slot=slot["id"],
                                                  holding=slot["holding"], profit=profit,
                                                  percent=100 * profit / slot["cost"]))
                    override(state, slot, target)
                else:
                    raise HTTPException(404, "Action not found")
        except (ValueError, InvalidOperation) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "Enter a valid amount"
            raise HTTPException(400, message) from None
        return {"ok": True}

    def authorize_live(request):
        user, session = signed_in(request)
        if not equal(request.headers.get("x-csrf-token"), pkce(session)):
            raise HTTPException(403, "Invalid form token")
        if db.limited("live:" + str(user), 15):
            raise HTTPException(429, "Try again in a minute")
        if vault is None:
            raise HTTPException(503, "Live account storage is not configured")
        return user

    @application.post("/api/live/action/{operation}")
    def live_action(request: Request, operation: str, payload: Action):
        user = authorize_live(request)
        if operation == "reset" and not re.fullmatch("[0-9a-f]{32}", payload.reset_id or ""):
            raise HTTPException(400, "Enter a valid allocation")
        try:
            return json_response(live.action(user, operation, payload))
        except (ValueError, InvalidOperation, QuidaxConnectionError) as exc:
            detail = "Enter a valid amount" if isinstance(exc, InvalidOperation) else str(exc)
            raise HTTPException(400, detail) from None

    @application.post("/api/live/credential/{operation}")
    async def live_credential(request: Request, operation: str):
        user = await run_in_threadpool(authorize_live, request)
        if operation not in {"connect", "disconnect"}:
            raise HTTPException(404)
        api_key = ""
        if operation == "connect":
            try:
                body = await request.json()
                api_key = body.get("api_key") if isinstance(body, dict) else None
                if not isinstance(api_key, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,2048}", api_key):
                    raise ValueError
            except (ValueError, UnicodeError):
                raise HTTPException(400, "Enter a valid Quidax API key") from None
        try:
            await run_in_threadpool(live.credential, user, operation, api_key)
        except UniqueViolation:
            raise HTTPException(409, "This Quidax account is already connected") from None
        except (ValueError, QuidaxConnectionError) as exc:
            raise HTTPException(400, str(exc)) from None
        return {"ok": True}

    @application.post("/internal/scheduled")
    def scheduled(request: Request):
        secret = config["CRON_SECRET"]
        if not secret or not equal(request.headers.get("Authorization"), "Bearer " + secret):
            raise HTTPException(404)
        require_db()
        if db.limited("scheduler", 10):
            raise HTTPException(429, "Try again in a minute")
        now = int(time.time())
        try:
            stamp = datetime.fromisoformat(request.headers.get("ce-vssscheduledat", ""))
            if stamp.utcoffset() is None or stamp.microsecond:
                raise ValueError("Time must specify a time zone and use whole seconds")
            tick = int(stamp.timestamp())
            if tick % 900 or tick > now:
                raise ValueError("Invalid quarter-hour")
        except (ValueError, OverflowError):
            raise HTTPException(400, "A valid scheduled quarter-hour is required") from None
        if now - tick >= 900:
            return {"tick": tick, "users_processed": 0, "skipped": "stale"}
        try:
            if config["PAPER_FIXTURE"]:
                candles, quotes = fixture(config["PAPER_FIXTURE"])
                if tick not in quotes:
                    raise ValueError("No paper quote for scheduled tick")
                quote = quotes[tick]
            else:
                candles, quote = synthetic_market(tick, now)
            try:
                result = {"tick": tick, "users_processed": run_tick(db, candles, quote, tick, now)}
                if vault:
                    result["live_users_processed"] = live.run_tick(tick)
                return result
            finally:
                try:
                    observe_market(db, tick, config["QUIDAX_MARKET_DATA_KEY"])
                except DatabaseError as exc:
                    logging.getLogger(__name__).warning("Market observation could not be saved (SQLSTATE %s)",
                                                       exc.sqlstate)
        except (ValueError, OSError, KeyError, InvalidOperation):
            raise HTTPException(503, "Paper market fixture unavailable or invalid") from None

    return application


app = create_app()
