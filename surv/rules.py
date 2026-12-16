"""The surveillance rules engine. Five rules scan the day's orders, executions and market data and raise alerts.

The rules are deliberately the kind a real first-line system runs: fast, explainable thresholds that catch the
patterns but cannot tell a manipulator from a market maker, or a tip-off from a model portfolio. Each alert
carries the metrics that tripped it and a priority score. Working out *why* it happened is the analyst's job."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache

import pandas as pd

from . import config
from .data import (account, accounts, bars, executions, instruments, market_volume, mid_price, next_open,
                   official_close, orders, table, trader_name)

RULES = {
    "SPOOF": "Spoofing / layering",
    "WASH": "Wash trade",
    "FRONT": "Front-running",
    "CLOSE": "Marking the close",
    "INSIDER": "Insider dealing (trading ahead of news)",
}
RULE_DESCRIPTIONS = {
    "SPOOF": f"Orders cancelled within {config.SPOOF_MAX_LIFE_S:.0f} s and less than {config.SPOOF_MAX_FILL_RATIO:.0%} "
             f"filled, at least {config.SPOOF_MIN_SIZE_RATIO:.0f}x the size of a fill the same account got on the "
             "other side while they were live.",
    "WASH": "Internal matches where buyer and seller are the same account, have the same beneficial owner, or "
            "have the same investment manager.",
    "FRONT": f"Firm or employee orders on the same side as a client block order, placed within "
             f"{config.FRONT_WINDOW_MIN} minutes of the firm receiving it.",
    "CLOSE": f"An account is at least {config.CLOSE_MIN_SHARE_PCT:.0f}% of market volume from "
             f"{config.CLOSE_WINDOW_START[:5]} to the close (auction included) and the price moves at least "
             f"{config.CLOSE_MIN_MOVE_PCT:.0f}% its way.",
    "INSIDER": f"Buying (or selling) in the {config.INSIDER_LOOKBACK_DAYS} trading days before news that moves the "
               f"price at least {config.INSIDER_MIN_MOVE_PCT:.0f}%: {config.INSIDER_MIN_MULTIPLE:.0f}x the "
               f"account's usual daily notional, or a first-ever trade of USD "
               f"{config.INSIDER_FIRST_TRADE_MIN_USD:,} or more.",
}
FIRM_TYPES = {"proprietary", "staff_personal", "market_maker"}


def priority(score: float) -> str:
    return next(name for floor, name in config.PRIORITY_BANDS if score >= floor)


def _t(x) -> str:
    return pd.Timestamp(x).strftime("%H:%M:%S.%f")[:-3]


def _day_t(x) -> pd.Timestamp:
    return pd.Timestamp(f"{config.TRADE_DATE.isoformat()} {x}")


# ── Spoofing / layering ───────────────────────────────────────────────────────────────────────────────────────

def detect_spoofing() -> list[dict]:
    o = orders()
    o = o[o["order_type"] == "LIMIT"].copy()
    o["life_s"] = (o["cancelled_ts"] - o["created_ts"]).dt.total_seconds()
    legs = o[o["cancelled_ts"].notna() & (o["life_s"] <= config.SPOOF_MAX_LIFE_S)
             & (o["filled_qty"] < o["qty"] * config.SPOOF_MAX_FILL_RATIO) & (o["qty"] >= config.SPOOF_MIN_LEG_QTY)]
    ex = executions()
    alerts = []
    for (acct, sym), lg in legs.groupby(["account_id", "symbol"]):
        fills = ex[(ex["account_id"] == acct) & (ex["symbol"] == sym)].sort_values("ts")
        episodes, last_fill_t = [], None
        for _, f in fills.iterrows():
            opp = "SELL" if f["side"] == "BUY" else "BUY"
            live = lg[(lg["side"] == opp) & (lg["created_ts"] <= f["ts"])
                      & (lg["cancelled_ts"] + pd.Timedelta(seconds=config.SPOOF_OPPOSITE_WINDOW_S) >= f["ts"])]
            if live.empty:
                continue
            if episodes and last_fill_t is not None and (f["ts"] - last_fill_t).total_seconds() <= 10 \
                    and episodes[-1]["fill_side"] == f["side"]:
                ep = episodes[-1]
                ep["fill_qty"] += int(f["qty"]); ep["fill_orders"].add(f["order_id"]); ep["legs"] |= set(live["order_id"])
            else:
                ep = dict(fill_ts=f["ts"], fill_side=f["side"], fill_qty=int(f["qty"]), fill_orders={f["order_id"]},
                          legs=set(live["order_id"]))
                episodes.append(ep)
            last_fill_t = f["ts"]
        kept = []
        for ep in episodes:
            leg_rows = lg[lg["order_id"].isin(ep["legs"])]
            leg_qty = int(leg_rows["qty"].sum())
            if leg_qty >= config.SPOOF_MIN_SIZE_RATIO * ep["fill_qty"]:
                genuine = int(o[o["order_id"].isin(ep["fill_orders"])]["qty"].sum())
                start = leg_rows["created_ts"].min()
                before = mid_price(sym, start - pd.Timedelta(seconds=5))
                at_fill = mid_price(sym, ep["fill_ts"])
                move = (at_fill - before) * (1 if ep["fill_side"] == "SELL" else -1)  # favourable to the fill
                kept.append(dict(start=start, end=leg_rows["cancelled_ts"].max(), fill_ts=ep["fill_ts"],
                                 fill_side=ep["fill_side"], fill_qty=ep["fill_qty"], cancelled_qty=leg_qty,
                                 legs=len(leg_rows), genuine_order_qty=genuine,
                                 median_leg_life_s=round(float(leg_rows["life_s"].median()), 1),
                                 favourable_move_cents=round(move * 100, 1),
                                 leg_order_ids=sorted(ep["legs"]), fill_order_ids=sorted(ep["fill_orders"])))
        if not kept:
            continue
        mine = orders()[(orders()["account_id"] == acct) & (orders()["symbol"] == sym)]
        n_orders = len(mine)
        n_cancel = int(mine["cancelled_ts"].notna().sum())
        n_fills = int(len(fills))
        genuine_ratio = sum(k["genuine_order_qty"] for k in kept) / max(1, sum(k["cancelled_qty"] for k in kept))
        cancel_ratio = n_cancel / max(1, n_orders)
        score = 30 + min(30, 6 * len(kept)) + 25 * (1 - min(1.0, genuine_ratio * 2)) + (10 if cancel_ratio > 0.8 else 0)
        a = account(acct)
        alerts.append(dict(
            rule="SPOOF", symbol=sym, accounts=[acct], traders=[a["trader_id"]] if a["trader_id"] else [],
            window_start=kept[0]["start"], window_end=kept[-1]["end"], score=round(min(100, score)),
            headline=f"{len(kept)} episode{'s' if len(kept) > 1 else ''} of large {sym} orders cancelled within seconds "
                     f"while the same account traded on the other side",
            metrics={"episodes": len(kept), "cancelled_qty_in_episodes": sum(k["cancelled_qty"] for k in kept),
                     "opposite_fill_qty": sum(k["fill_qty"] for k in kept),
                     "genuine_to_cancelled_size_ratio": round(genuine_ratio, 2),
                     "median_leg_life_s": round(float(pd.Series([k["median_leg_life_s"] for k in kept]).median()), 1),
                     "avg_favourable_move_cents": round(sum(k["favourable_move_cents"] for k in kept) / len(kept), 1),
                     "orders_today": n_orders, "cancel_ratio_today": round(cancel_ratio, 3),
                     "order_to_trade_ratio": round(n_orders / max(1, n_fills), 1)},
            episodes=[{**k, "start": _t(k["start"]), "end": _t(k["end"]), "fill_ts": _t(k["fill_ts"])} for k in kept],
            focus=(kept[0]["start"] - pd.Timedelta(seconds=30), kept[0]["end"] + pd.Timedelta(seconds=30))))
    return alerts


# ── Wash trades ───────────────────────────────────────────────────────────────────────────────────────────────

def detect_wash() -> list[dict]:
    ex = executions()
    internal = ex[ex["match_id"].notna() & (ex["side"] == "BUY")]
    groups: dict = {}
    accts = accounts()
    for _, e in internal.iterrows():
        b, s = accts[e["account_id"]], accts[e["contra_account_id"]]
        if b["account_id"] == s["account_id"]:
            link = "same account"
        elif b["beneficial_owner"] == s["beneficial_owner"]:
            link = "same beneficial owner"
        elif b["investment_manager"] == s["investment_manager"]:
            link = "same investment manager"
        else:
            continue
        key = (tuple(sorted({b["account_id"], s["account_id"]})), e["symbol"], link)
        groups.setdefault(key, []).append(e)
    alerts = []
    o = orders().set_index("order_id")
    for (pair, sym, link), rows in groups.items():
        df = pd.DataFrame(rows)
        qty = int(df["qty"].sum())
        vol = market_volume(sym)
        pct = 100 * qty / max(1, vol)
        net: dict = {}
        for _, e in df.iterrows():
            for acct, sgn in ((e["account_id"], 1), (e["contra_account_id"], -1)):
                bo = accts[acct]["beneficial_owner"]
                net[bo] = net.get(bo, 0) + sgn * int(e["qty"])
        net_zero = all(v == 0 for v in net.values())
        dev = [abs(float(e["price"]) - mid_price(sym, e["ts"])) / mid_price(sym, e["ts"]) * 1e4 for _, e in df.iterrows()]
        gaps = [abs((o.loc[e["order_id"], "created_ts"] - o.loc[e["contra_order_id"], "created_ts"]).total_seconds())
                for _, e in df.iterrows()]
        directions = {(e["account_id"], e["contra_account_id"]) for _, e in df.iterrows()}
        cross_refs = sorted({str(x) for x in df["cross_ref"].dropna()})
        score = 30 + {"same beneficial owner": 30, "same account": 25, "same investment manager": 15}[link] \
            + min(30, pct) + (10 if net_zero else 0) + (10 if len(df) >= 5 else 0)
        alerts.append(dict(
            rule="WASH", symbol=sym, accounts=list(pair),
            traders=sorted({accts[a]["trader_id"] for a in pair if accts[a]["trader_id"]}),
            window_start=df["ts"].min(), window_end=df["ts"].max(), score=round(min(100, score)),
            headline=f"{len(df)} internal {sym} match{'es' if len(df) > 1 else ''} "
                     + ("within one account" if link == "same account" else f"between accounts with the {link}"),
            metrics={"link": link, "matches": len(df), "qty": qty, "pct_of_market_volume": round(pct, 1),
                     "both_directions": len(directions) > 1, "net_change_by_beneficial_owner": net,
                     "no_change_in_beneficial_ownership": net_zero,
                     "avg_price_deviation_from_mid_bps": round(sum(dev) / len(dev), 1),
                     "avg_gap_between_buy_and_sell_orders_s": round(sum(gaps) / len(gaps), 1),
                     "cross_refs": cross_refs},
            matches=[{"ts": _t(e["ts"]), "buyer": e["account_id"], "seller": e["contra_account_id"], "qty": int(e["qty"]),
                      "price": float(e["price"]), "buy_order": e["order_id"], "sell_order": e["contra_order_id"],
                      "cross_ref": e["cross_ref"] if isinstance(e["cross_ref"], str) else ""} for _, e in df.iterrows()],
            focus=(df["ts"].min() - pd.Timedelta(minutes=10), df["ts"].max() + pd.Timedelta(minutes=10))))
    return alerts


# ── Front-running ─────────────────────────────────────────────────────────────────────────────────────────────

def detect_front_running() -> list[dict]:
    co = table("client_orders")
    o = orders()
    ex = executions()
    accts = accounts()
    alerts = []
    for _, c in co.iterrows():
        adv = instruments()[c["symbol"]]["adv_shares"]
        if c["qty"] < config.BLOCK_MIN_QTY and 100 * c["qty"] / adv < config.BLOCK_MIN_PCT_ADV:
            continue
        end = c["received_ts"] + pd.Timedelta(minutes=config.FRONT_WINDOW_MIN)
        cand = o[(o["symbol"] == c["symbol"]) & (o["side"] == c["side"]) & (o["account_id"] != c["account_id"])
                 & (o["created_ts"] >= c["received_ts"]) & (o["created_ts"] <= end)
                 & (o["created_ts"] < c["completed_ts"]) & (o["order_type"] != "ALGO_PARENT")]
        cand = cand[cand["account_id"].map(lambda a: accts[a]["type"] in FIRM_TYPES)]
        for acct, grp in cand.groupby("account_id"):
            a = accts[acct]
            first = grp["created_ts"].min()
            fills = ex[(ex["account_id"] == acct) & (ex["symbol"] == c["symbol"])]
            same = fills[fills["side"] == c["side"]]
            opp = fills[(fills["side"] != c["side"]) & (fills["ts"] > first)]
            in_qty = int(same[same["order_id"].isin(grp["order_id"])]["qty"].sum())
            matched = min(in_qty, int(opp["qty"].sum()))
            pnl = None
            if matched:
                buy_px = (same["qty"] * same["price"]).sum() / same["qty"].sum()
                sell_px = (opp["qty"] * opp["price"]).sum() / opp["qty"].sum()
                pnl = round((sell_px - buy_px) * matched * (1 if c["side"] == "BUY" else -1))
            parents = sorted({p for p in grp["parent_order_id"].dropna()})
            parent_created = [o[o["order_id"] == p]["created_ts"].iloc[0] for p in parents if (o["order_id"] == p).any()]
            linked = a["type"] == "staff_personal" and a["trader_id"] == c["handling_trader"]
            lead_vs_child = (c["first_child_ts"] - first).total_seconds()
            score = 30 + (25 if a["type"] == "staff_personal" else 10) + (25 if linked else 0) \
                + (15 if matched else 0) + (10 if lead_vs_child > 0 else 0)
            alerts.append(dict(
                rule="FRONT", symbol=c["symbol"], accounts=[acct, c["account_id"]],
                traders=sorted({x for x in (a["trader_id"], c["handling_trader"]) if x}),
                window_start=c["received_ts"], window_end=c["completed_ts"], score=round(min(100, score)),
                headline=f"{a['type'].replace('_', ' ').capitalize()} account {acct} {c['side'].lower()}s {c['symbol']} within "
                         f"{int((first - c['received_ts']).total_seconds())} s of a client block order reaching the desk",
                metrics={"client_order_id": c["client_order_id"], "client": c["client"],
                         "client_order": f"{c['side']} {int(c['qty']):,} {c['symbol']}",
                         "received": _t(c["received_ts"]), "handling_trader": trader_name(c["handling_trader"]),
                         "client_first_child": _t(c["first_child_ts"]), "client_completed": _t(c["completed_ts"]),
                         "account_type": a["type"], "account_trader": trader_name(a["trader_id"]),
                         "linked_to_handling_trader": linked, "first_order": _t(first),
                         "seconds_after_receipt": int((first - c["received_ts"]).total_seconds()),
                         "seconds_before_client_first_child": int(lead_vs_child),
                         "orders_in_window": int(len(grp)), "qty_filled_in_window": in_qty,
                         "unwound_same_day_qty": matched, "estimated_pnl_usd": pnl,
                         "parent_orders": parents,
                         "parent_created": [_t(p) for p in parent_created],
                         "parent_created_before_receipt": bool(parent_created) and all(p < c["received_ts"] for p in parent_created)},
                focus=(c["received_ts"] - pd.Timedelta(minutes=20), c["completed_ts"] + pd.Timedelta(minutes=20))))
    return alerts


# ── Marking the close ─────────────────────────────────────────────────────────────────────────────────────────

def detect_marking_close() -> list[dict]:
    ex = executions()
    start = _day_t(config.CLOSE_WINDOW_START)
    win = ex[ex["ts"] >= start]
    hist = table("account_history")
    o = orders().set_index("order_id")
    alerts = []
    for (acct, sym), grp in win.groupby(["account_id", "symbol"]):
        buy, sell = int(grp[grp["side"] == "BUY"]["qty"].sum()), int(grp[grp["side"] == "SELL"]["qty"].sum())
        side, qty = ("BUY", buy) if buy >= sell else ("SELL", sell)
        vol = market_volume(sym, start=start)
        share = 100 * qty / max(1, vol)
        p0 = float(bars()[(bars()["symbol"] == sym) & (bars()["ts"] < start)].iloc[-1]["last"])
        close = official_close(sym)
        move = 100 * (close - p0) / p0 * (1 if side == "BUY" else -1)
        if share < config.CLOSE_MIN_SHARE_PCT or move < config.CLOSE_MIN_MOVE_PCT:
            continue
        prior = hist[(hist["account_id"] == acct) & (hist["symbol"] == sym) & (hist["date"] < config.TRADE_DATE.isoformat())
                     & (hist["close_window_buy_qty"].fillna(0) > 0)]
        prior5 = sorted(prior["date"])[-5:]
        ords = o.loc[sorted(set(grp["order_id"]))]
        moc = ords[ords["order_type"].isin(["MOC", "LOC"])]
        aggressive = 0
        for oid, r in ords.iterrows():
            if r["order_type"] == "LIMIT":
                b = bars()[(bars()["symbol"] == sym) & (bars()["ts"] <= r["created_ts"]) & (bars()["session"] == "continuous")].iloc[-1]
                if (side == "BUY" and r["limit_price"] >= b["ask"]) or (side == "SELL" and r["limit_price"] <= b["bid"]):
                    aggressive += 1
        score = 20 + min(30, share) + min(30, move * 10) + 5 * len(prior5) + (10 if aggressive >= 3 else 0)
        a = account(acct)
        alerts.append(dict(
            rule="CLOSE", symbol=sym, accounts=[acct], traders=[a["trader_id"]] if a["trader_id"] else [],
            window_start=start, window_end=_day_t(config.SESSION_CLOSE), score=round(min(100, score)),
            headline=f"{acct} was {share:.0f}% of {sym} volume after {config.CLOSE_WINDOW_START[:5]} and the close "
                     f"moved {move:+.1f}% its way",
            metrics={"side": side, "qty_in_window": qty, "market_volume_in_window": vol,
                     "share_of_window_volume_pct": round(share, 1), "price_at_window_start": p0,
                     "official_close": close, "move_in_account_direction_pct": round(move, 2),
                     "orders_in_window": int(len(ords)), "marketable_orders_crossing_spread": aggressive,
                     "auction_orders": [{"order_id": i, "type": r["order_type"], "submitted": _t(r["created_ts"]),
                                         "qty": int(r["qty"])} for i, r in moc.iterrows()],
                     "prior_days_with_close_window_buying": prior5},
            focus=(_day_t("15:30:00"), _day_t(config.SESSION_CLOSE))))
    return alerts


# ── Insider dealing ───────────────────────────────────────────────────────────────────────────────────────────

def detect_insider() -> list[dict]:
    nw = table("news")
    hist = table("account_history")
    days = sorted(hist["date"].unique())
    alerts = []
    for _, n in nw[nw["price_sensitive"] == "yes"].iterrows():
        if n["ts"].date() != config.TRADE_DATE:
            continue
        sym = n["symbol"]
        close = official_close(sym)
        if n["ts"] >= _day_t(config.SESSION_CLOSE):
            ref, after = close, next_open(sym)
        else:
            ref = mid_price(sym, n["ts"] - pd.Timedelta(seconds=5))
            after = mid_price(sym, n["ts"] + pd.Timedelta(minutes=5))
        if not after:
            continue
        move = 100 * (after - ref) / ref
        if abs(move) < config.INSIDER_MIN_MOVE_PCT:
            continue
        want = "buy" if move > 0 else "sell"
        upto = n["ts"].date().isoformat()
        look = [d for d in days if d <= upto][-config.INSIDER_LOOKBACK_DAYS:]
        h = hist[(hist["symbol"] == sym) & (hist["date"].isin(look))]
        for acct, grp in h.groupby("account_id"):
            bq, sq = int(grp["buy_qty"].sum()), int(grp["sell_qty"].sum())
            net = bq - sq if want == "buy" else sq - bq
            if net <= 0:
                continue
            notional = float(grp["buy_notional"].sum() if want == "buy" else grp["sell_notional"].sum())
            earlier = hist[(hist["account_id"] == acct) & (hist["date"] < look[0])]
            n_days = len([d for d in days if d < look[0]])
            avg = float((earlier["buy_notional"] + earlier["sell_notional"]).sum()) / max(1, n_days)
            first = earlier[earlier["symbol"] == sym].empty
            multiple = notional / avg if avg else None
            hit = (multiple is not None and multiple >= config.INSIDER_MIN_MULTIPLE) or \
                  (first and notional >= config.INSIDER_FIRST_TRADE_MIN_USD)
            if not hit:
                continue
            avg_px = notional / (bq if want == "buy" else sq)
            profit = round((after - avg_px) * net * (1 if want == "buy" else -1))
            days_traded = sorted(grp[(grp["buy_qty"] if want == "buy" else grp["sell_qty"]) > 0]["date"])
            score = 30 + (min(30, (multiple or 0) / 10)) + (15 if first else 0) + (15 if profit >= 100_000 else 0) \
                + (10 if len(days_traded) >= 2 else 0)
            a = account(acct)
            alerts.append(dict(
                rule="INSIDER", symbol=sym, accounts=[acct], traders=[a["trader_id"]] if a["trader_id"] else [],
                window_start=pd.Timestamp(look[0]), window_end=n["ts"], score=round(min(100, score)),
                headline=f"{acct} {want}s {net:,} {sym} (USD {notional:,.0f}) in the {len(look)} days before "
                         f"news that moved the price {move:+.0f}%",
                metrics={"news": n["headline"], "news_ts": n["ts"].strftime("%Y-%m-%d %H:%M"),
                         "reference_price": ref, "price_after_news": after, "news_move_pct": round(move, 1),
                         "lookback_days": look, "days_traded": days_traded, "net_qty": net,
                         "notional_usd": round(notional), "avg_price": round(avg_px, 2),
                         "usual_daily_notional_usd": round(avg), "multiple_of_usual": round(multiple, 1) if multiple else None,
                         "first_ever_trade_in_symbol": first, "account_opened": a["opened"],
                         "estimated_profit_at_next_open_usd": profit},
                focus=(_day_t("09:30:00"), _day_t(config.SESSION_CLOSE))))
    return alerts


# ── All alerts ────────────────────────────────────────────────────────────────────────────────────────────────

ORDER = list(RULES)


@lru_cache(maxsize=1)
def run_all() -> tuple:
    found = detect_spoofing() + detect_wash() + detect_front_running() + detect_marking_close() + detect_insider()
    found.sort(key=lambda a: (ORDER.index(a["rule"]), -a["score"], a["symbol"]))
    out = []
    for i, a in enumerate(found, 1):
        a = dict(a)
        a["alert_id"] = f"ALR-{config.TRADE_DATE:%m%d}-{i:02d}"
        a["rule_name"] = RULES[a["rule"]]
        a["priority"] = priority(a["score"])
        a["trade_date"] = config.TRADE_DATE.isoformat()
        out.append(a)
    return tuple(out)


def alerts() -> list[dict]:
    return list(run_all())


def get_alert(alert_id: str) -> dict:
    key = (alert_id or "").strip().upper()
    for a in run_all():
        if a["alert_id"] == key:
            return a
    raise LookupError(f"No alert {alert_id}. Alerts run from ALR-{config.TRADE_DATE:%m%d}-01 to "
                      f"ALR-{config.TRADE_DATE:%m%d}-{len(run_all()):02d}")
