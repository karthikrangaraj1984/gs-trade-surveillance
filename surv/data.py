"""Loads the seed data (CSV files in data/seed) into pandas, once per process."""
from __future__ import annotations

from functools import lru_cache

import pandas as pd

from . import config

_TS = {"orders": ["created_ts", "cancelled_ts"], "executions": ["ts"], "market_bars": ["ts"], "news": ["ts"],
       "client_orders": ["received_ts", "first_child_ts", "completed_ts"]}


@lru_cache(maxsize=None)
def table(name: str) -> pd.DataFrame:
    path = config.SEED_DIR / f"{name}.csv"
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing. Run: python -m surv.generate")
    df = pd.read_csv(path, keep_default_na=False, na_values=[""], low_memory=False)
    for col in _TS.get(name, []):
        df[col] = pd.to_datetime(df[col])
    return df


def orders() -> pd.DataFrame:
    return table("orders")


def executions() -> pd.DataFrame:
    return table("executions")


def bars() -> pd.DataFrame:
    return table("market_bars")


@lru_cache(maxsize=None)
def accounts() -> dict[str, dict]:
    df = table("accounts").fillna("")
    return {r["account_id"]: r for r in df.to_dict("records")}


@lru_cache(maxsize=None)
def traders() -> dict[str, dict]:
    return {r["trader_id"]: r for r in table("traders").to_dict("records")}


@lru_cache(maxsize=None)
def instruments() -> dict[str, dict]:
    return {r["symbol"]: r for r in table("instruments").to_dict("records")}


def account(account_id: str) -> dict:
    key = (account_id or "").strip().upper()
    if key not in accounts():
        raise LookupError(f"No account {account_id}")
    return accounts()[key]


def instrument(symbol: str) -> dict:
    key = (symbol or "").strip().upper()
    if key not in instruments():
        raise LookupError(f"No instrument {symbol}. Known: {', '.join(instruments())}")
    return instruments()[key]


def trader_name(trader_id) -> str:
    if not trader_id or (isinstance(trader_id, float) and pd.isna(trader_id)):
        return ""
    t = traders().get(trader_id)
    return f"{t['name']} ({trader_id})" if t else str(trader_id)


def market_volume(symbol: str, start=None, end=None, include_auction: bool = True) -> int:
    b = bars()
    b = b[b["symbol"] == symbol]
    if not include_auction:
        b = b[b["session"] == "continuous"]
    if start is not None:
        b = b[b["ts"] >= pd.Timestamp(start)]
    if end is not None:
        b = b[b["ts"] <= pd.Timestamp(end)]
    return int(b["volume"].sum())


def last_price(symbol: str, at) -> float:
    """Last traded price in the 5-second bar at or before `at`."""
    b = bars()
    b = b[(b["symbol"] == symbol) & (b["ts"] <= pd.Timestamp(at))]
    if b.empty:
        return float(instrument(symbol)["prev_close"])
    return float(b.iloc[-1]["last"])


def mid_price(symbol: str, at) -> float:
    b = bars()
    b = b[(b["symbol"] == symbol) & (b["ts"] <= pd.Timestamp(at)) & (b["session"] == "continuous")]
    if b.empty:
        return float(instrument(symbol)["prev_close"])
    r = b.iloc[-1]
    return round((float(r["bid"]) + float(r["ask"])) / 2, 4)


def official_close(symbol: str, day=None) -> float:
    dp = table("daily_prices")
    day = (day or config.TRADE_DATE).isoformat()
    r = dp[(dp["symbol"] == symbol) & (dp["date"] == day)]
    return float(r.iloc[0]["close"])


def next_open(symbol: str) -> float | None:
    dp = table("daily_prices")
    r = dp[(dp["symbol"] == symbol) & (dp["date"] == config.REVIEW_DATE.isoformat())]
    return float(r.iloc[0]["open"]) if len(r) else None
