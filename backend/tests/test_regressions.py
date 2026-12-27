"""One test per bug that was found and fixed. No network access needed."""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import auth_new
from app.database import (
    IntradaySignal, PaperAccount, PaperPosition, Portfolio, PortfolioStock,
    Prediction, SessionLocal, User, WatchlistItem, init_db,
)
from app.main import app
from app.rate_limit import limiter
from app.security import create_access_token, create_refresh_token
from app.services import backtesting_service as bt
from app.services import market_data_service as mds
from app.services import paper_trading_service as paper
from app.services import prediction_service as preds
from app.services import signal_service as sig
from app.users import store
from app.utils.formatting import iso_utc, parse_utc, round_price

NOW = datetime.now(timezone.utc)
PASSWORD = "Passw0rdX"


@pytest.fixture(autouse=True)
def clean():
    init_db()
    limiter.enabled = False
    auth_new._otp_store.clear()
    sig._signals_cache = []
    mds._price_cache.clear()
    mds._fx_cache.clear()
    yield
    db = SessionLocal()
    for m in (PortfolioStock, Portfolio, WatchlistItem, PaperPosition, PaperAccount,
              IntradaySignal, Prediction):
        db.query(m).delete()
    db.query(User).filter(User.id != 0).delete()
    db.commit()
    db.close()


@pytest.fixture
def client():
    # Not used as a context manager: that would start the background loops.
    return TestClient(app)


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


def make_user(email="u@example.com", admin=False, verified=True) -> str:
    u = asyncio.run(store.create_user(
        email=email, password_hash=auth_new._pwd_hash(PASSWORD),
        username=email.split("@")[0], is_admin=admin))
    if verified:
        store.mark_email_verified(email)
    return u.id


def bearer(uid, **kw):
    return {"Authorization": f"Bearer {create_access_token(uid, **kw)}"}


def quotes(monkeypatch, table: dict):
    def fake(symbol):
        s = mds.resolve_symbol(symbol)
        if s not in table:
            raise ValueError(s)
        price, cur = table[s]
        return {"symbol": s, "price": price, "change": 1.0, "change_percent": 1.0, "currency": cur}
    monkeypatch.setattr(mds, "get_stock_quote", fake)
    monkeypatch.setattr(mds, "prefetch_quotes", lambda s: None)


def candles(start, rows, minutes=15):
    """rows = [(open, high, low, close)]"""
    idx = pd.date_range(start, periods=len(rows), freq=f"{minutes}min", tz="UTC")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx, dtype=float)
    return df.assign(volume=1000.0)


# ── Security ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("path", ["/users", "/stats", "/database/table/users", "/logs"])
def test_guest_cannot_use_admin_api(client, path):
    assert client.get(f"/api/admin{path}").status_code == 403


def test_normal_user_cannot_use_admin_api_but_admin_can(client):
    assert client.get("/api/admin/users", headers=bearer(make_user())).status_code == 403
    assert client.get("/api/admin/users", headers=bearer(make_user("a@x.com", admin=True))).status_code == 200


def test_db_explorer_hides_credentials(client):
    r = client.get("/api/admin/database/table/users", headers=bearer(make_user(admin=True)))
    assert r.status_code == 200 and "hashed_password" not in r.text and "$2b$" not in r.text


def test_refresh_token_is_not_an_access_token(client):
    h = {"Authorization": f"Bearer {create_refresh_token(make_user())}"}
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert client.get("/api/watchlist", headers=h).status_code == 401


def test_expired_session_is_401_not_the_shared_guest(client):
    h = bearer(make_user(), expires_delta=timedelta(minutes=-1))
    assert client.get("/api/watchlist", headers=h).status_code == 401
    assert client.get("/api/watchlist").status_code == 200   # real guests still work


def test_guest_cannot_touch_broker(client):
    assert client.post("/api/broker/connect", json={}).status_code == 401
    h = bearer(make_user())
    assert client.put("/api/broker/mappings/GC=F", json={"mt5_symbol": "X"}, headers=h).status_code == 403
    assert client.post("/api/broker/connect", json={"max_lot": -5}, headers=h).status_code == 422


# ── Auth flows ──────────────────────────────────────────────────────────────
def test_login_cookies_work_over_http_and_https(client):
    make_user()
    body = {"email": "U@Example.com", "password": PASSWORD}
    r = client.post("/api/auth/login", json=body)
    assert r.status_code == 200
    assert all("SameSite=lax" in c and "Secure" not in c for c in r.headers.get_list("set-cookie"))
    assert client.get("/api/auth/me").status_code == 200          # cookie alone is enough
    r = client.post("/api/auth/login", json=body, headers={"x-forwarded-proto": "https"})
    assert all("SameSite=none" in c and "Secure" in c for c in r.headers.get_list("set-cookie"))


def test_csrf_token_reaches_a_cross_origin_frontend(client):
    r = client.get("/api/watchlist", headers={"Origin": "https://tickerscope.xyz"})
    token = r.headers["x-csrf-token"]
    assert "x-csrf-token" in r.headers["access-control-expose-headers"].lower()
    assert client.post("/api/watchlist", json={"symbol": "AAPL"}).status_code == 403
    assert client.post("/api/watchlist", json={"symbol": "AAPL"},
                       headers={"X-CSRF-Token": token}).status_code == 200


def test_visitor_ping_needs_no_csrf_token(client):
    for _ in range(2):
        assert client.post("/api/visitor/ping").status_code == 200


def test_signup_resend_and_restart(client):
    mail = "new+tag@example.com"
    reg = {"email": mail, "password": PASSWORD}
    assert client.post("/api/auth/register", json=reg).status_code == 201
    # "Resend" on the sign-up screen
    assert client.post("/api/auth/otp/send", json={"email": mail}).status_code == 200
    # Coming back later must not say "already exists"
    assert client.post("/api/auth/register", json={**reg, "password": "Second1Pass"}).status_code == 201
    otp = auth_new._otp_store[mail]["otp"]
    assert client.post("/api/auth/otp/verify", json={"email": mail, "otp": otp}).status_code in (401, 403)
    auth_new._otp_store.clear()
    auth_new._store_otp(mail, "123456")
    r = client.post("/api/auth/register/verify", json={"email": mail, "otp": "123456"})
    assert r.status_code == 200 and r.json()["user"]["is_email_verified"] is True
    assert client.post("/api/auth/login", json={"email": mail, "password": "Second1Pass"}).status_code == 200
    assert client.post("/api/auth/register", json=reg).status_code == 400


def test_otp_send_limit_survives_a_used_code():
    for _ in range(3):
        auth_new._store_otp("x@y.z", "111111")
        assert auth_new._verify_otp("x@y.z", "111111")
        auth_new._consume_otp("x@y.z")
    assert not auth_new._verify_otp("x@y.z", "111111")
    with pytest.raises(HTTPException) as e:
        auth_new._store_otp("x@y.z", "111111")
    assert e.value.status_code == 429


def test_google_token_from_another_app_is_rejected():
    ok = {"aud": "our-app", "email_verified": "true"}
    auth_new._check_google_claims(ok)
    for bad in ({**ok, "aud": "evil"}, {**ok, "email_verified": "false"}):
        with pytest.raises(HTTPException):
            auth_new._check_google_claims(bad)


def test_google_callback_does_not_redirect_to_foreign_sites(client):
    r = client.get("/api/auth/google/callback?state=https://evil.example", follow_redirects=False)
    assert r.headers["location"].startswith("https://tickerscope.xyz/")


# ── Data integrity ──────────────────────────────────────────────────────────
def test_deleting_a_user_removes_their_data(client, db):
    uid, admin = make_user("victim@x.com"), make_user("a@x.com", admin=True)
    p = Portfolio(user_id=int(uid)); db.add(p); db.commit()
    db.add_all([PortfolioStock(portfolio_id=p.id, symbol="A", quantity=1, purchase_price=1),
                WatchlistItem(user_id=int(uid), symbol="A"), PaperAccount(user_id=uid)])
    db.commit()
    assert client.delete(f"/api/admin/users/{uid}", headers=bearer(admin)).status_code == 200
    assert [db.query(m).count() for m in (Portfolio, PortfolioStock, WatchlistItem, PaperAccount)] == [0] * 4


def test_db_editor_parses_booleans(client):
    uid, admin = make_user("v@x.com"), make_user("a@x.com", admin=True)
    r = client.put(f"/api/admin/database/table/users/{uid}", json={"is_active": "false"}, headers=bearer(admin))
    assert r.status_code == 200 and r.json()["row"]["is_active"] is False
    r = client.post("/api/admin/database/table/portfolios", json={"user_id": "7", "name": "P"}, headers=bearer(admin))
    assert r.status_code == 200 and r.json()["row"]["user_id"] == 7


def test_portfolio_does_not_add_rupees_to_dollars(client, monkeypatch):
    quotes(monkeypatch, {"AAPL": (200.0, "USD"), "TCS.NS": (4000.0, "INR"), "USDINR=X": (80.0, "INR")})
    h = bearer(make_user())
    for s, price in (("AAPL", 100), ("TCS.NS", 4000)):
        assert client.post("/api/portfolio/holdings", headers=h,
                           json={"symbol": s, "quantity": 2, "purchase_price": price}).status_code == 200
    s = client.get("/api/portfolio/summary", headers=h).json()
    assert s["total_value"] == pytest.approx(400 + 100)       # 8000 INR = 100 USD
    assert s["today_profit_loss"] == pytest.approx(2 + 2 / 80)
    assert s["holdings"][1]["current_value"] == 8000 and s["holdings"][1]["currency"] == "INR"
    assert client.get("/api/reports/portfolio/pdf", headers=h).content[:4] == b"%PDF"
    assert client.post("/api/portfolio/holdings", headers=h,
                       json={"symbol": "AAPL", "quantity": -1, "purchase_price": 1}).status_code == 422


def test_prediction_history_returns_newest(client, db):
    for i in range(40):
        db.add(Prediction(symbol="AAPL", signal="BUY" if i % 2 else "SELL", predicted_price=i,
                          confidence_score=1, created_at=NOW - timedelta(days=40 - i)))
    db.commit()
    h = client.get("/api/prediction/AAPL/history?limit=2").json()["history"]
    assert [x["predicted_price"] for x in h] == [39, 38]


def test_timestamps_and_price_rounding():
    assert iso_utc(NOW).endswith("Z") and "+00:00" not in iso_utc(NOW)
    assert parse_utc(iso_utc(NOW)) == NOW
    assert round_price(1.08432) == 1.0843 and round_price(150.129) == 150.13


# ── Signals ─────────────────────────────────────────────────────────────────
def test_walk_signal_order():
    w = lambda hi, lo, d="BUY", sl=90, tp=125: sig._walk_signal(d, 100, sl, tp, hi, lo)
    assert w([110, 126], [99, 105])[:2] == ("TP_HIT", 2.5)
    assert w([101, 126], [89, 105])[:2] == ("SL_HIT", -1.0)         # stopped before the rally
    assert w([116, 105], [99, 99])[:2] == ("SL_HIT", 0.0)           # breakeven after +1.5R
    assert w([116], [99])[0] == "PENDING"                           # not on the same candle
    assert w([130], [80])[:2] == ("SL_HIT", -1.0)                   # ambiguous candle
    assert w([101, 95], [99, 74], "SELL", 110, 75)[:2] == ("TP_HIT", 2.5)


def _signal(db, **kw):
    row = IntradaySignal(**{**dict(symbol="AAPL", strategy="S", signal="BUY", entry=100, sl=90, tp=125,
                                   generated_at=NOW - timedelta(hours=1), outcome="PENDING"), **kw})
    db.add(row); db.commit(); db.refresh(row)
    return row


def test_prices_from_before_the_signal_do_not_close_it(db, monkeypatch):
    row = _signal(db)
    old = [(100, 130, 80, 100)] * 60            # touched both levels, but earlier
    new = [(100, 101, 99, 100)] * 3
    df = pd.concat([candles(NOW - timedelta(hours=17), old), candles(NOW - timedelta(minutes=50), new)])
    monkeypatch.setattr(bt, "_fetch_ohlcv", lambda *a, **k: df)
    sig._signals_cache = [sig._signal_row_to_dict(row)]
    assert sig.resolve_signal_outcomes(db) == 0
    df.iloc[-1, df.columns.get_loc("high")] = 126
    assert sig.resolve_signal_outcomes(db) == 1
    db.refresh(row)
    assert row.outcome == "TP_HIT" and row.pnl_r == 2.5
    assert sig._signals_cache == []             # gone from the live list at once


def test_cached_signal_is_reused(db):
    row = sig._signal_row_to_dict(_signal(db, symbol="ZZZ", strategy=sig.DEFAULT_STRATEGY))
    sig._signals_cache = [row]
    assert sig._process_symbol("ZZZ", "NONE") is row    # used to raise TypeError


def test_breakeven_exits_are_counted(db):
    _signal(db, outcome="SL_HIT", pnl_r=0.0)
    _signal(db, outcome="SL_HIT", pnl_r=-1.0)
    s = sig.get_performance_stats(7, db)
    assert (s["breakeven"], s["real_losses"]) == (1, 1)


def _position(db, **kw):
    db.add(PaperAccount(user_id="1", balance=10000.0, initial_balance=10000.0))
    p = PaperPosition(**{**dict(user_id="1", symbol="AAPL", direction="BUY", entry_price=100, quantity=10,
                                stop_loss=90, take_profit=125, entry_time=NOW - timedelta(hours=1)), **kw})
    db.add(p); db.commit(); db.refresh(p)
    return p


def test_paper_trade_stopped_out_is_not_a_win(db, monkeypatch):
    p = _position(db)
    pad = candles(NOW - timedelta(hours=17), [(100, 101, 99, 100)] * 60)
    df = pd.concat([pad, candles(NOW - timedelta(minutes=50), [(100, 101, 89, 95), (95, 130, 95, 128)])])
    monkeypatch.setattr(bt, "_fetch_ohlcv", lambda *a, **k: df)
    sig.resolve_signal_outcomes(db)             # works with no pending signal left, too
    db.refresh(p)
    assert (p.status, p.pnl) == ("CLOSED_SL", -100.0)
    assert db.query(PaperAccount).one().losses == 1


def test_paper_size_for_yen_pairs(db):
    db.add(PaperAccount(user_id="1", balance=10000.0, initial_balance=10000.0)); db.commit()
    s = _signal(db, symbol="USDJPY=X", entry=150.0, sl=149, tp=152)
    assert paper.place_paper_trade(db, "1", s).quantity * 150 == pytest.approx(10000, rel=1e-3)


# ── Backtesting ─────────────────────────────────────────────────────────────
def _random_walk(n=600, seed=1):
    r = np.random.default_rng(seed)
    c = 100 + np.cumsum(r.normal(0, 1, n)) * 0.3
    o = np.concatenate([[100], c[:-1]]) + r.normal(0, .05, n)
    return candles("2026-01-05", [(a, max(a, b) + .1, min(a, b) - .1, b) for a, b in zip(o, c)])


@pytest.mark.parametrize("name", [n for n in bt.STRATEGY_REGISTRY if n != "SR_Bounce"])
def test_strategies_never_look_ahead(name):
    """A bar's signal must be the same whether or not later bars exist yet."""
    df = _random_walk()
    full = bt.STRATEGY_REGISTRY[name](df)
    for end in range(400, 440):
        assert bt.STRATEGY_REGISTRY[name](df.iloc[:end]).iloc[-1] == full.iloc[end - 1]


def test_orderblock_can_fire_on_the_live_bar():
    df = _random_walk()
    fn = bt.STRATEGY_REGISTRY["MSS_OrderBlock"]
    assert any(fn(df.iloc[:e]).iloc[-1] != "HOLD" for e in range(250, 600))


def test_sweep_of_the_lows_is_bullish():
    # Bar 7 leaves a bullish gap; bar 8 dips under the lows and closes back above.
    rows = [(100, 101, 99, 100)] * 6 + [(101, 104, 101, 104), (104, 106, 103, 105), (105, 106, 98, 104)]
    out = bt.STRATEGY_REGISTRY["LiqSweep_FVG"](candles("2026-01-05", rows))
    assert out.iloc[-1] == "BUY"


def test_stop_hit_inside_the_bar_counts():
    df = candles("2026-01-05 10:00", [(100, 100.5, 99.5, 100)] * 20 + [(100, 100.5, 50, 100)] + [(100, 100.5, 99.5, 100)] * 5)
    s = pd.Series("HOLD", index=df.index); s.iloc[19] = "BUY"; s.name = "t"
    equity, trades = bt._simulate_trades(df, s, 10000, 1.5, 2.5, False, set(), "15m")
    assert trades[0]["exit_reason"] == "SL" and trades[0]["pnl"] < 0
    assert len(equity) == len(df)


# ── Predictions ─────────────────────────────────────────────────────────────
def test_xgb_gets_its_own_columns_in_order(monkeypatch):
    """The saved model uses a ranked subset of columns, not the first N."""
    from app.training import train_xgboost
    df = _random_walk(400).tz_convert(None)
    df["volume"] = np.random.default_rng(0).uniform(1e6, 9e6, len(df))
    import app.training.dataset_builder as ds
    monkeypatch.setattr(ds, "fetch_ohlcv", lambda *a, **k: df.copy())
    # Make the ranked top-15 subset win the search, as it can with real prices.
    select = train_xgboost._select_feature_set
    monkeypatch.setattr(train_xgboost, "_select_feature_set",
                        lambda *a: {"top15": select(*a)["top15"]})
    last = float(df["close"].iloc[-1])
    quotes(monkeypatch, {"TEST": (last, "USD")})
    train_xgboost.train_xgb_for_symbol("TEST", use_optuna=False)
    bundle = preds.load_xgb(preds.MODEL_DIR, "TEST")
    assert bundle[2] != ds.FEATURE_COLS[:len(bundle[2])]
    seen = {}
    monkeypatch.setattr(preds, "predict_next_xgb",
                        lambda m, row: seen.update(row=bundle[1].inverse_transform(row)[0]) or last)
    preds.predict_stock("TEST", auto_train=False)
    want = ds.build_dataset("TEST", "1y", extended=False)[bundle[2]].iloc[-1]
    np.testing.assert_allclose(seen["row"], want, rtol=1e-3)


def test_lstm_without_scalers_is_not_trained():
    open(f"{preds.MODEL_DIR}/lstm_ZZZ.keras", "w").close()
    assert preds.has_trained_models("ZZZ")["lstm"] is False


def test_forex_levels_stay_distinct():
    lv = preds._compute_levels(1.0843, "BUY", 0.0012)
    assert lv["stop_loss"] < lv["entry_price"] < lv["take_profit"]


# ── Market data ─────────────────────────────────────────────────────────────
def test_yfinance_fallback_does_not_deadlock(monkeypatch):
    from app.services import tradingview_service as tv
    monkeypatch.setattr(tv, "get_realtime_quote_sync", lambda s: None)
    df = pd.DataFrame({"Open": [1., 1], "High": [2., 2], "Low": [1., 1], "Close": [1., 2], "Volume": [1, 1]})

    class T:
        info = {}
        def __init__(self, s): pass
        def history(self, **k):
            time.sleep(0.2)          # slow enough for all workers to be busy at once
            return df
    monkeypatch.setattr(mds.yf, "Ticker", T)
    mds._trending_cache.clear()
    out = []
    t = threading.Thread(target=lambda: out.extend(mds.get_trending_stocks("US")), daemon=True)
    t.start(); t.join(8)
    assert len(out) == len(mds.MARKET_GROUPS["US"])


def test_quote_keeps_the_requested_symbol():
    mds._price_cache.set("GC=F", {"symbol": "XAUUSD", "price": 1.0})
    assert mds.get_stock_quote("GC=F")["symbol"] == "GC=F"


def test_currency_guess():
    assert [mds.guess_currency(s) for s in ("USDINR=X", "EURUSD=X", "TCS.NS", "AAPL")] == ["INR", "USD", "INR", "USD"]


def test_no_strategy_changes_past_signals_when_future_bars_arrive():
    """A signal on a closed bar must not depend on bars that came later."""
    import numpy as np
    import pandas as pd
    from app.services.backtesting_service import STRATEGY_REGISTRY

    rng = np.random.default_rng(3)
    n = 500
    close = 100 + np.cumsum(rng.normal(0, 0.25, n))
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + rng.uniform(0, 0.2, n),
            "low": np.minimum(open_, close) - rng.uniform(0, 0.2, n),
            "close": close,
            "volume": 1000.0,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="15min"),
    )
    for name, fn in STRATEGY_REGISTRY.items():
        full = fn(df)
        for k in range(250, n, 5):
            assert fn(df.iloc[:k]).iloc[-1] == full.iloc[k - 1], (name, k)
