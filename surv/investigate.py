"""Investigation tools: the evidence an analyst pulls up to decide whether an alert is real. Each returns plain
JSON-ready data. Times are US Eastern on the trade date."""
from __future__ import annotations

import pandas as pd

from . import config
from .data import (account as _account, accounts, bars, executions, instrument, orders, table, trader_name, traders)
from .rules import RULE_DESCRIPTIONS, get_alert as _get_alert

MAX_ROWS = 80


def _clean(x):
    """Make pandas values JSON friendly."""
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, pd.Timestamp):
        return x.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    if isinstance(x, float) and pd.isna(x):
        return None
    if hasattr(x, "item"):
        return x.item()
    return x


def _at(t: str | None, default):
    if not t:
        return default
    t = str(t).strip()
    return pd.Timestamp(t if len(t) > 8 else f"{config.TRADE_DATE.isoformat()} {t}")


def get_alert(alert_id: str) -> dict:
    """The alert as the rules engine raised it: rule, accounts, metrics and score, plus the rule's definition."""
    a = dict(_get_alert(alert_id))
    a.pop("focus", None)
    a["rule_definition"] = RULE_DESCRIPTIONS[a["rule"]]
    a["traders"] = [trader_name(t) for t in a["traders"]]
    a["note"] = ("The score ranks alerts by how strongly the pattern matched. It does not say whether there is an "
                 "innocent explanation: check the account, the timeline, the news and the history.")
    return _clean(a)


def _quote(sym: str, t) -> tuple:
    b = bars()
    b = b[(b["symbol"] == sym) & (b["ts"] <= t) & (b["session"] == "continuous")]
    if b.empty:
        return None, None
    r = b.iloc[-1]
    return float(r["bid"]), float(r["ask"])


def get_order_timeline(alert_id: str | None = None, account_id: str | None = None, symbol: str | None = None,
                       start: str | None = None, end: str | None = None) -> dict:
    """Every order event (placed, filled, cancelled) for the alert's accounts in its symbol, in time order, with the
    market bid/ask at each event. Give an alert_id, or an account_id and symbol; start/end (HH:MM:SS) narrow it."""
    if alert_id:
        a = _get_alert(alert_id)
        accts, sym = list(a["accounts"]), a["symbol"]
        s0, e0 = a["focus"]
    elif account_id and symbol:
        accts, sym = [_account(account_id)["account_id"]], instrument(symbol)["symbol"]
        s0, e0 = pd.Timestamp(f"{config.TRADE_DATE} 09:30"), pd.Timestamp(f"{config.TRADE_DATE} 16:00")
    else:
        raise ValueError("Give an alert_id, or an account_id and a symbol")
    s, e = _at(start, s0), _at(end, e0)
    o = orders()
    o = o[o["account_id"].isin(accts) & (o["symbol"] == sym) & (o["order_type"] != "ALGO_PARENT")]
    ev = []
    for _, r in o.iterrows():
        if s <= r["created_ts"] <= e:
            ev.append((r["created_ts"], "placed", r))
        if pd.notna(r["cancelled_ts"]) and s <= r["cancelled_ts"] <= e:
            ev.append((r["cancelled_ts"], "cancelled", r))
    ex = executions()
    ex = ex[ex["account_id"].isin(accts) & (ex["symbol"] == sym) & (ex["ts"] >= s) & (ex["ts"] <= e)]
    by_id = o.set_index("order_id")
    for _, x in ex.iterrows():
        r = by_id.loc[x["order_id"]] if x["order_id"] in by_id.index else None
        ev.append((x["ts"], "filled", {**(r.to_dict() if r is not None else {}), "order_id": x["order_id"],
                                       "account_id": x["account_id"], "side": x["side"], "fill_qty": int(x["qty"]),
                                       "fill_price": float(x["price"]), "contra": x["contra_account_id"],
                                       "cross_ref": x["cross_ref"]}))
    ev.sort(key=lambda z: (z[0], {"placed": 0, "filled": 1, "cancelled": 2}[z[1]]))
    rows = []
    for t, kind, r in ev:
        bid, ask = _quote(sym, t)
        row = {"time": t.strftime("%H:%M:%S.%f")[:-3], "event": kind, "account": r["account_id"],
               "order_id": r["order_id"], "side": r["side"], "type": r.get("order_type"),
               "qty": int(r["qty"]) if pd.notna(r.get("qty")) else None,
               "limit": None if pd.isna(r.get("limit_price")) else float(r["limit_price"]),
               "bid": bid, "ask": ask}
        if kind == "filled":
            row.update(fill_qty=r["fill_qty"], fill_price=r["fill_price"], contra=r["contra"])
            if isinstance(r.get("cross_ref"), str):
                row["cross_ref"] = r["cross_ref"]
        if kind == "cancelled":
            row["life_s"] = round((r["cancelled_ts"] - r["created_ts"]).total_seconds(), 1)
        if isinstance(r.get("strategy"), str) and r.get("strategy"):
            row["strategy"] = r["strategy"]
        if isinstance(r.get("parent_order_id"), str) and r.get("parent_order_id"):
            row["parent"] = r["parent_order_id"]
        if isinstance(r.get("notes"), str) and r.get("notes") and kind == "placed":
            row["notes"] = r["notes"]
        rows.append(row)
    total = len(rows)
    truncated = total > MAX_ROWS
    return _clean({"symbol": sym, "accounts": accts, "window": [s.strftime("%H:%M:%S"), e.strftime("%H:%M:%S")],
                   "events": rows[:MAX_ROWS], "event_count": total,
                   "truncated": truncated, **({"hint": "Narrow start/end to see the rest."} if truncated else {}),
                   "timezone": config.TIMEZONE})


def get_market_data(symbol: str, start: str | None = None, end: str | None = None) -> dict:
    """Market prices and volume for a symbol over a window (HH:MM:SS), from 5-second bars: open, high, low, last,
    volume and VWAP, the closing auction if included, and up to 40 sampled points."""
    sym = instrument(symbol)["symbol"]
    s, e = _at(start, pd.Timestamp(f"{config.TRADE_DATE} 09:30")), _at(end, pd.Timestamp(f"{config.TRADE_DATE} 16:00"))
    b = bars()
    b = b[(b["symbol"] == sym) & (b["ts"] >= s) & (b["ts"] <= e)]
    if b.empty:
        raise ValueError(f"No market data for {sym} between {s:%H:%M:%S} and {e:%H:%M:%S}")
    cont = b[b["session"] == "continuous"]
    auc = b[b["session"] == "closing_auction"]
    step = max(1, len(cont) // 40)
    pts = [{"time": r["ts"].strftime("%H:%M:%S"), "bid": r["bid"], "ask": r["ask"], "last": r["last"],
            "volume": int(r["volume"])} for _, r in cont.iloc[::step].iterrows()]
    vwap = float((b["last"] * b["volume"]).sum() / max(1, b["volume"].sum()))
    out = {"symbol": sym, "name": instrument(sym)["name"], "window": [s.strftime("%H:%M:%S"), e.strftime("%H:%M:%S")],
           "open": float(b.iloc[0]["last"]), "high": float(b["last"].max()), "low": float(b["last"].min()),
           "last": float(b.iloc[-1]["last"]), "change_pct": round(100 * (b.iloc[-1]["last"] / b.iloc[0]["last"] - 1), 2),
           "volume": int(b["volume"].sum()), "vwap": round(vwap, 4), "adv_shares": int(instrument(sym)["adv_shares"]),
           "points": pts}
    if not auc.empty:
        out["closing_auction"] = {"price": float(auc.iloc[0]["last"]), "volume": int(auc.iloc[0]["volume"])}
    return _clean(out)


def get_account_profile(account_id: str) -> dict:
    """Who is behind an account: type, desk, trader, beneficial owner, manager, notes from the KYC file, linked
    accounts (same owner or manager), registered market-maker status, prior alerts, and today's activity."""
    a = dict(_account(account_id))
    acct = a["account_id"]
    linked = [{"account_id": k, "name": v["name"],
               "link": "same beneficial owner" if v["beneficial_owner"] == a["beneficial_owner"] else "same investment manager"}
              for k, v in accounts().items() if k != acct and a["beneficial_owner"] not in ("FIRM",)
              and (v["beneficial_owner"] == a["beneficial_owner"] or v["investment_manager"] == a["investment_manager"])]
    staff = [k for k, v in accounts().items() if v["type"] == "staff_personal" and v["trader_id"] == a["trader_id"]
             and a["trader_id"] and k != acct]
    pa = table("prior_alerts")
    prior = pa[(pa["account_id"] == acct) | ((pa["trader_id"] == a["trader_id"]) & (pa["trader_id"].notna()) & bool(a["trader_id"]))]
    o = orders()
    mine = o[(o["account_id"] == acct) & (o["order_type"] != "ALGO_PARENT")]
    ex = executions()
    fills = ex[ex["account_id"] == acct]
    today = []
    for sym, g in mine.groupby("symbol"):
        f = fills[fills["symbol"] == sym]
        today.append({"symbol": sym, "orders": int(len(g)), "cancelled": int(g["cancelled_ts"].notna().sum()),
                      "bought": int(f[f["side"] == "BUY"]["qty"].sum()), "sold": int(f[f["side"] == "SELL"]["qty"].sum())})
    t = traders().get(a["trader_id"]) if a["trader_id"] else None
    return _clean({**{k: v for k, v in a.items() if v not in ("", None)},
                   "trader": f"{t['name']} ({t['trader_id']}), {t['role']}, {t['desk']}" if t else None,
                   "linked_accounts": linked, "staff_accounts_of_same_trader": staff,
                   "prior_alerts": prior.fillna("").to_dict("records"), "activity_today": today,
                   "note": "Synthetic account for a demonstration."})


def get_trading_history(account_id: str, symbol: str | None = None) -> dict:
    """The account's daily trading summary for the 20 trading days before the trade date and the trade date itself,
    optionally for one symbol: quantities, notional, and buying in the last 10 minutes before the close."""
    acct = _account(account_id)["account_id"]
    h = table("account_history")
    h = h[h["account_id"] == acct]
    if symbol:
        h = h[h["symbol"] == symbol.strip().upper()]
    rows = h.sort_values(["date", "symbol"]).fillna("").to_dict("records")
    prior = h[h["date"] < config.TRADE_DATE.isoformat()]
    days = 20
    syms_before = sorted(set(prior["symbol"]))
    return _clean({"account_id": acct, "symbol": symbol, "days_covered": days, "rows": rows,
                   "summary": {"days_with_trades_before_trade_date": int(prior["date"].nunique()),
                               "avg_daily_notional_usd_before_trade_date": round(float(
                                   (prior["buy_notional"] + prior["sell_notional"]).sum()) / days),
                               "symbols_traded_before_trade_date": syms_before,
                               "days_with_close_window_buying": sorted(prior[prior["close_window_buy_qty"].fillna(0) > 0]["date"])}})


def get_news(symbol: str | None = None) -> dict:
    """News and announcements (press releases, index notices, newswire), optionally for one symbol."""
    n = table("news")
    if symbol:
        n = n[n["symbol"] == symbol.strip().upper()]
    return _clean({"items": n.sort_values("ts").to_dict("records"), "source_note": "Synthetic news feed."})


def get_client_orders(symbol: str | None = None) -> dict:
    """Client orders received by the desks (block orders worked by sales traders), with receipt time and handler."""
    c = table("client_orders")
    if symbol:
        c = c[c["symbol"] == symbol.strip().upper()]
    rows = c.to_dict("records")
    for r in rows:
        r["handling_trader"] = trader_name(r["handling_trader"])
    return _clean({"client_orders": rows})
