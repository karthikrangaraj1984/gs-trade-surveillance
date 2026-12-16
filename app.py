"""Trade Surveillance Agent — web app.

    python -m streamlit run app.py

Five pages: Alerts (the day's queue), Investigate (one alert: chart, order timeline, accounts, history, news),
Ask the analyst (Claude chat with the same tools as the MCP server), Decisions (the human step) and Audit trail.
All data is synthetic."""
from __future__ import annotations

import html

import altair as alt
import pandas as pd
import streamlit as st

from surv import cases, config
from surv.agent import DEFAULT_MODEL, SurvTools, make_client, stream_turn
from surv.cases import DECISION_LABEL
from surv.data import bars, executions, orders, table
from surv.investigate import get_account_profile, get_alert, get_news, get_order_timeline, get_trading_history
from surv.rules import RULE_DESCRIPTIONS, RULES, get_alert as raw_alert
from surv.tools import list_alerts

MAX_QUESTIONS = 30
PAGES = ["Alerts", "Investigate", "Ask the analyst", "Decisions", "Audit trail"]
SUGGESTIONS = [
    "Investigate ALR-1214-01 and draft the alert review.",
    "ALR-1214-02 scores almost as high as ALR-1214-01. Is it real spoofing?",
    "Two alerts flag buying in TRLW around the pension fund's block order. Compare them.",
    "Who bought KSTV before the acquisition news, and which of them should worry us?",
    "Go through today's alerts: which would you close, and which need escalating?",
]

st.set_page_config(page_title="Trade Surveillance Agent", page_icon="📈", layout="wide", initial_sidebar_state="collapsed")

FG, MUTED, LINE, PANEL = "#141413", "#6F6D66", "#E6E3DA", "#FFFFFF"
NAVY = "#1F3A5F"
BUY, SELL, PRICE, CONTEXT = "#257de0", "#f47230", "#3D3D3A", "#B4B2A9"   # categorical slots 1-2; price in a text ink
PRIORITY_STYLE = {"High": ("#F6DDD3", "#8A3418"), "Medium": ("#F6ECD5", "#7A5A12"), "Low": ("#E4EFE1", "#2F5D2B")}
STATUS_LABEL = {"not started": "Not started", "draft": "Draft", "pending_review": "Pending review",
                "pending_second_approval": "Needs second reviewer", "closed": "Closed (no action)",
                "escalated": "Escalated", "reported": "Reported (SAR/STOR)", "info_requested": "Information requested",
                "superseded": "Superseded"}

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Source+Serif+4:opsz,wght@8..60,400&display=swap');
html, body, .stMarkdown, .stDataFrame, button, input, textarea {{ font-family: Inter, system-ui, -apple-system, "Segoe UI", sans-serif; }}
.block-container {{ padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1180px; }}
header[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stSidebar"], [data-testid="collapsedControl"], [data-testid="stSidebarCollapsedControl"] {{ display: none; }}
.k-title {{ font-family: "Source Serif 4", Georgia, serif; font-weight: 400; font-size: 2.1rem; line-height: 1.15;
           color: {FG}; margin: .6rem 0 .35rem; text-wrap: balance; }}
.k-take {{ font-size: 1.02rem; line-height: 1.6; color: {FG}; max-width: 78ch; margin: 0; }}
.k-take b {{ font-weight: 600; font-variant-numeric: tabular-nums; }}
.k-meta {{ color: {MUTED}; font-size: .8rem; line-height: 1.5; margin: .45rem 0 0; max-width: 95ch; }}
.k-tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 1.3rem 0 .6rem; }}
.k-tile {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; padding: 14px 16px;
          display: flex; flex-direction: column; gap: 4px; min-width: 0; }}
.k-tile .lab, .k-tile .sub {{ color: {MUTED}; font-size: .78rem; line-height: 1.4; }}
.k-tile .num {{ font-family: "Source Serif 4", Georgia, serif; font-size: 1.8rem; line-height: 1.1;
               font-variant-numeric: tabular-nums; color: {FG}; }}
.k-h2 {{ font-size: 1.05rem; font-weight: 600; color: {FG}; margin: 1.4rem 0 .15rem; }}
.k-note {{ color: {MUTED}; font-size: .8rem; line-height: 1.5; margin: 0 0 .5rem; max-width: 85ch; }}
.k-pill {{ display: inline-block; padding: 1px 9px; border-radius: 999px; font-size: .78rem; font-weight: 600; }}
.k-banner {{ background: #F0EEE6; border-radius: 8px; padding: 8px 12px; font-size: .8rem; color: {MUTED}; margin: 0 0 .4rem; }}
.k-legend {{ display: flex; gap: 16px; font-size: .8rem; color: {MUTED}; margin: .2rem 0 .3rem; flex-wrap: wrap; }}
.k-legend span i {{ display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 5px; vertical-align: -1px; }}
div[data-testid="stExpander"] details {{ border: 1px solid {LINE}; border-radius: 10px; background: {PANEL}; }}
</style>""", unsafe_allow_html=True)


def esc(x) -> str:
    return html.escape(str(x))


def md_safe(text: str) -> str:
    """Streamlit treats text between two $ signs as LaTeX; escape them."""
    return text.replace("\\$", "$").replace("$", "\\$")


def title(text: str, take: str | None = None, meta: str | None = None):
    st.markdown(f'<div class="k-title">{esc(text)}</div>'
                + (f'<p class="k-take">{take}</p>' if take else "")
                + (f'<p class="k-meta">{meta}</p>' if meta else ""), unsafe_allow_html=True)


def tiles(items: list[tuple]):
    cells = "".join(f'<div class="k-tile"><span class="lab">{esc(a)}</span><span class="num">{b}</span>'
                    f'<span class="sub">{esc(c)}</span></div>' for a, b, c in items)
    st.markdown(f'<div class="k-tiles">{cells}</div>', unsafe_allow_html=True)


def section(heading: str, note: str | None = None):
    st.markdown(f'<div class="k-h2">{esc(heading)}</div>'
                + (f'<p class="k-note">{esc(note)}</p>' if note else ""), unsafe_allow_html=True)


def pill(p: str | None) -> str:
    if not p:
        return ""
    bg, fg = PRIORITY_STYLE.get(p, ("#EEE", FG))
    return f'<span class="k-pill" style="background:{bg};color:{fg}">{esc(p)}</span>'


SYNTH = (f"All companies, tickers, accounts, traders and news are synthetic, invented for this demo. Trade date "
         f"{config.TRADE_DATE:%a %d %b %Y} (US Eastern), reviewed {config.REVIEW_DATE:%d %b %Y}.")


def conn():
    if "conn" not in st.session_state:
        st.session_state.conn = cases.connect()
    return st.session_state.conn


# ---------------------------------------------------------------------------- charts

def _legend(items):
    st.markdown('<div class="k-legend">' + "".join(f'<span><i style="background:{c}"></i>{esc(l)}</span>'
                                                   for l, c in items) + "</div>", unsafe_allow_html=True)


def _base_config(chart, height=320):
    if height:
        chart = chart.properties(height=height)
    return (chart.configure(font="Inter").configure_view(strokeWidth=0)
            .configure_axis(labelColor=MUTED, titleColor=MUTED, labelFontSize=11, gridColor="#EFEDE6", domainColor=LINE,
                            tickColor=LINE))


def intraday_chart(alert: dict, start: pd.Timestamp, end: pd.Timestamp, events: list[tuple] = (),
                   accounts: list[str] | None = None, context: list[str] | None = None):
    """Price line with the alert accounts' orders (lines from placed to cancelled/filled, at the limit) and fills.
    `context` accounts (such as the client whose order was front-run) are drawn as small gray fills."""
    sym, accts = alert["symbol"], accounts or alert["accounts"]
    b = bars()
    px = b[(b["symbol"] == sym) & (b["ts"] >= start) & (b["ts"] <= end) & (b["session"] == "continuous")].copy()
    px["mid"] = (px["bid"] + px["ask"]) / 2
    o = orders()
    o = o[o["account_id"].isin(accts) & (o["symbol"] == sym) & o["limit_price"].notna()
          & ~o["order_type"].isin(["ALGO_PARENT", "CLIENT_BLOCK", "MOC"])]
    ex = executions()
    fills = ex[ex["account_id"].isin(accts) & (ex["symbol"] == sym) & (ex["ts"] >= start) & (ex["ts"] <= end)].copy()
    last_fill = ex.groupby("order_id")["ts"].max()
    o = o.assign(end_ts=o["cancelled_ts"].fillna(o["order_id"].map(last_fill)).fillna(end))
    seg = o[(o["end_ts"] >= start) & (o["created_ts"] <= end)].copy()
    seg["start_c"], seg["end_c"] = seg["created_ts"].clip(lower=start), seg["end_ts"].clip(upper=end)
    seg["what"] = seg.apply(lambda r: "cancelled" if pd.notna(r["cancelled_ts"]) and r["filled_qty"] == 0 else
                            ("filled" if r["filled_qty"] >= r["qty"] else "part filled"), axis=1)
    seg["life_s"] = (seg["end_ts"] - seg["created_ts"]).dt.total_seconds().round(1)
    side_scale = alt.Scale(domain=["BUY", "SELL"], range=[BUY, SELL])
    x = alt.X("ts:T", title=None, axis=alt.Axis(format="%H:%M:%S", labelAngle=0, tickCount=6))
    lo = min(px["bid"].min(), seg["limit_price"].min() if len(seg) else px["bid"].min(), fills["price"].min() if len(fills) else 1e9)
    hi = max(px["ask"].max(), seg["limit_price"].max() if len(seg) else px["ask"].max(), fills["price"].max() if len(fills) else 0)
    pad = max(0.02, (hi - lo) * 0.08)
    y = alt.Y("mid:Q", title="Price (USD)", scale=alt.Scale(domain=[lo - pad, hi + pad], zero=False))
    layers = [alt.Chart(px).mark_line(strokeWidth=2, color=PRICE, interpolate="step-after").encode(
        x=x, y=y, tooltip=[alt.Tooltip("ts:T", format="%H:%M:%S", title="Time"), alt.Tooltip("bid:Q", format=".2f"),
                           alt.Tooltip("ask:Q", format=".2f")])]
    if len(seg) and len(seg) <= 400:
        layers.append(alt.Chart(seg).mark_rule(strokeWidth=3, strokeCap="round").encode(
            x=alt.X("start_c:T"), x2="end_c:T", y=alt.Y("limit_price:Q"),
            color=alt.Color("side:N", scale=side_scale, legend=None),
            opacity=alt.condition(alt.datum.what == "cancelled", alt.value(0.55), alt.value(1)),
            tooltip=[alt.Tooltip("order_id:N", title="Order"), alt.Tooltip("account_id:N", title="Account"),
                     alt.Tooltip("side:N"), alt.Tooltip("qty:Q", format=","), alt.Tooltip("limit_price:Q", format=".2f", title="Limit"),
                     alt.Tooltip("created_ts:T", format="%H:%M:%S.%L", title="Placed"),
                     alt.Tooltip("end_ts:T", format="%H:%M:%S.%L", title="Ended"), alt.Tooltip("what:N", title="Outcome"),
                     alt.Tooltip("life_s:Q", title="Life (s)")]))
    if len(fills):
        layers.append(alt.Chart(fills).mark_point(filled=True, size=90, stroke=PANEL, strokeWidth=2, shape="circle").encode(
            x="ts:T", y="price:Q", color=alt.Color("side:N", scale=side_scale, legend=None),
            tooltip=[alt.Tooltip("ts:T", format="%H:%M:%S.%L", title="Fill"), alt.Tooltip("account_id:N", title="Account"),
                     alt.Tooltip("side:N"), alt.Tooltip("qty:Q", format=","), alt.Tooltip("price:Q", format=".2f"),
                     alt.Tooltip("contra_account_id:N", title="Contra")]))
    ctx_label = None
    if context:
        cf = ex[ex["account_id"].isin(context) & (ex["symbol"] == sym) & (ex["ts"] >= start) & (ex["ts"] <= end)]
        if len(cf):
            ctx_label = f"{', '.join(context)} fills"
            layers.insert(1, alt.Chart(cf).mark_point(filled=True, size=30, color=CONTEXT, opacity=0.9).encode(
                x="ts:T", y="price:Q",
                tooltip=[alt.Tooltip("ts:T", format="%H:%M:%S.%L", title="Fill"), alt.Tooltip("account_id:N", title="Account"),
                         alt.Tooltip("side:N"), alt.Tooltip("qty:Q", format=","), alt.Tooltip("price:Q", format=".2f")]))
    if events:
        ev = pd.DataFrame([{"ts": t, "label": l} for t, l in events if start <= t <= end])
        if len(ev):
            layers.append(alt.Chart(ev).mark_rule(strokeDash=[4, 3], color=MUTED, strokeWidth=1.5).encode(
                x="ts:T", tooltip=[alt.Tooltip("label:N", title="Event"), alt.Tooltip("ts:T", format="%H:%M:%S")]))
            layers.append(alt.Chart(ev).mark_text(align="left", dx=5, dy=-6, color=FG, fontSize=11, baseline="top").encode(
                x="ts:T", y=alt.value(4), text="label:N"))
    who = ", ".join(accts)
    _legend([("Mid price", PRICE), (f"{who} buys", BUY), (f"{who} sells", SELL)]
            + ([(ctx_label, CONTEXT)] if ctx_label else []))
    st.altair_chart(_base_config(alt.layer(*layers)), width="stretch")
    st.caption("Lines are the accounts' orders, drawn at their limit price from placement to cancel or fill (faded = "
               "cancelled with nothing filled). Dots are fills. Hover any mark for details.")


def insider_chart(alert: dict):
    sym, acct = alert["symbol"], alert["accounts"][0]
    dp = table("daily_prices")
    dp = dp[(dp["symbol"] == sym)].copy().sort_values("date")
    dp["price"] = dp["close"].fillna(dp["open"])
    dp["kind"] = dp["close"].map(lambda c: "close" if pd.notna(c) else "next-day open")
    dp["day"] = pd.to_datetime(dp["date"]).dt.strftime("%d %b")
    order = list(dp["day"])
    h = table("account_history")
    h = h[(h["account_id"] == acct) & (h["symbol"] == sym)][["date", "buy_qty", "buy_notional"]]
    days = dp[["date", "day"]].merge(h, on="date", how="left").fillna({"buy_qty": 0, "buy_notional": 0})
    x = alt.X("day:O", title=None, sort=order, axis=alt.Axis(labelAngle=0, labelOverlap=True))
    line = alt.Chart(dp).mark_line(strokeWidth=2, color=PRICE, point=alt.OverlayMarkDef(size=36, color=PRICE)).encode(
        x=x, y=alt.Y("price:Q", title="Price (USD)", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("date:N", title="Date"), alt.Tooltip("price:Q", format=".2f"), alt.Tooltip("kind:N")])
    barc = alt.Chart(days).mark_bar(color=BUY, cornerRadiusEnd=4).encode(
        x=x, y=alt.Y("buy_qty:Q", title="Shares bought"),
        tooltip=[alt.Tooltip("date:N", title="Date"), alt.Tooltip("buy_qty:Q", format=",", title="Shares bought"),
                 alt.Tooltip("buy_notional:Q", format=",.0f", title="USD")])
    _legend([(f"{sym} daily close (last point: next-day open, after the 16:05 news)", PRICE), (f"{acct} buying", BUY)])
    st.altair_chart(_base_config(alt.vconcat(line.properties(height=220), barc.properties(height=120), spacing=8), None),
                    width="stretch")


def alert_chart(alert: dict):
    a = raw_alert(alert["alert_id"])
    day = str(config.TRADE_DATE)
    if a["rule"] == "INSIDER":
        insider_chart(alert)
        return
    if a["rule"] == "SPOOF":
        eps = a["episodes"]
        labels = [f"Episode {i + 1}: {e['start'][:8]} ({e['legs']} cancelled orders, {e['fill_qty']:,} filled)"
                  for i, e in enumerate(eps)]
        i = st.selectbox("Episode", range(len(eps)), format_func=lambda k: labels[k], key=f"ep_{a['alert_id']}")
        e = eps[i]
        start = pd.Timestamp(f"{day} {e['start']}") - pd.Timedelta(seconds=25)
        end = pd.Timestamp(f"{day} {e['end']}") + pd.Timedelta(seconds=25)
        evs = [(pd.Timestamp(n["ts"]), "News: " + n["headline"][:40] + "…")
               for n in get_news(a["symbol"])["items"] if start <= pd.Timestamp(n["ts"]) <= end]
        intraday_chart(alert, start, end, evs)
    elif a["rule"] == "FRONT":
        m = a["metrics"]
        intraday_chart(alert, pd.Timestamp(f"{day} 10:05:00"), pd.Timestamp(f"{day} 11:50:00"),
                       [(pd.Timestamp(f"{day} {m['received']}"), "Client order received"),
                        (pd.Timestamp(f"{day} {m['client_completed']}"), "Client order done")],
                       accounts=a["accounts"][:1], context=a["accounts"][1:])
    elif a["rule"] == "CLOSE":
        intraday_chart(alert, pd.Timestamp(f"{day} 15:35:00"), pd.Timestamp(f"{day} 15:59:59"),
                       [(pd.Timestamp(f"{day} {config.CLOSE_WINDOW_START}"), "Close window")])
        auc = a["metrics"]
        st.caption(f"Official close {auc['official_close']:.2f} vs {auc['price_at_window_start']:.2f} at "
                   f"{config.CLOSE_WINDOW_START[:5]} ({auc['move_in_account_direction_pct']:+.2f}%). "
                   + ("; ".join(f"{x['type']} order {x['order_id']} for {x['qty']:,} submitted {x['submitted'][:8]}"
                                for x in auc["auction_orders"]) or "No auction orders."))
    else:  # WASH
        s, e = a["focus"]
        intraday_chart(alert, max(s, pd.Timestamp(f"{day} 09:30")), min(e, pd.Timestamp(f"{day} 16:00")))


# ---------------------------------------------------------------------------- page switch

st.session_state.setdefault("page", PAGES[0])
if hasattr(st, "segmented_control"):
    st.segmented_control("Page", PAGES, key="page", label_visibility="collapsed")
else:
    st.radio("Page", PAGES, key="page", horizontal=True, label_visibility="collapsed")
page = st.session_state.page or st.session_state.get("last_page", PAGES[0])
st.session_state.last_page = page

# ---------------------------------------------------------------------------- Alerts

if page == "Alerts":
    q = list_alerts(conn=conn())["alerts"]
    high = sum(r["priority"] == "High" for r in q)
    waiting = sum(r["case_status"] in ("pending_review", "pending_second_approval") for r in q)
    done = sum(r["case_status"] in ("closed", "escalated", "reported", "info_requested") for r in q)
    take = (f"The rules engine raised <b>{len(q)}</b> alerts on yesterday's equity order flow, <b>{high}</b> of them High "
            f"priority. Some are real; some are innocent activity that happens to match a pattern. The analyst "
            f"investigates and drafts a review; <b>a person decides</b>. <b>{waiting}</b> review{'s' if waiting != 1 else ''} "
            f"wait{'s' if waiting == 1 else ''} for a decision.")
    title("Trade Surveillance Agent", take, SYNTH)
    by_rule = pd.Series([r["rule"] for r in q]).value_counts()
    tiles([("Alerts", f"{len(q)}", f"Trade date {config.TRADE_DATE:%d %b %Y}"),
           ("High priority", f"{high}", "Score 70 or more"),
           ("Rules that fired", f"{len(by_rule)}", "of 5 surveillance rules"),
           ("Awaiting decision", f"{waiting}", "In the decision queue"),
           ("Decided", f"{done}", "Closed, escalated or reported")])
    section("Alert queue", "Priority comes from the rules engine and only ranks how strongly a pattern matched. Open "
                           "Investigate for the evidence, or ask the analyst.")
    rows = [{"Alert": r["alert_id"], "Rule": r["rule"], "Symbol": r["symbol"], "Accounts": ", ".join(r["accounts"]),
             "Priority": r["priority"], "Score": r["score"], "What the rule saw": r["headline"],
             "Review": r["case_id"] or "", "Status": STATUS_LABEL.get(r["case_status"], r["case_status"])} for r in q]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=36 * (len(rows) + 1) + 3,
                 column_config={"Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d"),
                                "What the rule saw": st.column_config.TextColumn(width="large")})
    section("The five rules")
    st.dataframe(pd.DataFrame([{"Rule": RULES[k], "Fires when": RULE_DESCRIPTIONS[k],
                                "Alerts today": int(by_rule.get(RULES[k], 0))} for k in RULES]),
                 hide_index=True, width="stretch", column_config={"Fires when": st.column_config.TextColumn(width="large")})

# ---------------------------------------------------------------------------- Investigate

elif page == "Investigate":
    al_rows = list_alerts(conn=conn())["alerts"]
    ids = [r["alert_id"] for r in al_rows]
    names = {r["alert_id"]: f"{r['alert_id']} · {r['rule']} · {r['symbol']} · {', '.join(r['accounts'])}" for r in al_rows}
    pick = st.selectbox("Alert", ids, format_func=names.get, key="inv_alert")
    a = get_alert(pick)
    take = (f"{pill(a['priority'])} priority, score <b>{a['score']}</b>/100. {esc(a['headline'])}.")
    title(f"{a['rule_name']} in {a['symbol']}", take, f"Rule: {esc(a['rule_definition'])} " + SYNTH)
    m = a["metrics"]
    if a["rule"] == "SPOOF":
        tl = [("Episodes", f"{m['episodes']}", "Cancel-and-trade cycles"),
              ("Cancelled vs filled", f"{m['cancelled_qty_in_episodes'] / max(1, m['opposite_fill_qty']):.0f}×",
               f"{m['cancelled_qty_in_episodes']:,} vs {m['opposite_fill_qty']:,} shares"),
              ("Median order life", f"{m['median_leg_life_s']} s", "Of the cancelled orders"),
              ("Cancel ratio today", f"{m['cancel_ratio_today']:.0%}", f"{m['orders_today']:,} orders")]
    elif a["rule"] == "WASH":
        tl = [("Internal matches", f"{m['matches']}", m["link"].capitalize()),
              ("Shares", f"{m['qty']:,}", f"{m['pct_of_market_volume']}% of market volume"),
              ("Ownership change", "None" if m["no_change_in_beneficial_ownership"] else "Yes", "Net, by beneficial owner"),
              ("Cross reference", esc(", ".join(m["cross_refs"]) or "None"), "Approved cross ticket")]
    elif a["rule"] == "FRONT":
        tl = [("Client block order", f"{int(m['client_order'].split()[1].replace(',', '')):,}",
               f"{m['client_order'].split()[0]} {a['symbol']}, received {m['received'][:8]}"),
              ("Firm order", f"+{m['seconds_after_receipt']} s", f"after receipt, {m['first_order'][:8]}"),
              ("Unwound same day", f"{m['unwound_same_day_qty']:,}", f"est. P&L USD {m['estimated_pnl_usd']:,}" if m["estimated_pnl_usd"] else "No unwind"),
              ("Linked to handler", "Yes" if m["linked_to_handling_trader"] else "No", esc(m["account_trader"]))]
    elif a["rule"] == "CLOSE":
        tl = [("Share of volume", f"{m['share_of_window_volume_pct']}%", f"From {config.CLOSE_WINDOW_START[:5]} incl. auction"),
              ("Close move", f"{m['move_in_account_direction_pct']:+.2f}%", "In the account's direction"),
              ("Orders crossing spread", f"{m['marketable_orders_crossing_spread']}", f"of {m['orders_in_window']}"),
              ("Prior days", f"{len(m['prior_days_with_close_window_buying'])}", "With close-window buying (20d)")]
    else:
        tl = [("Bought", f"USD {m['notional_usd'] / 1e6:.2f}m", f"{m['net_qty']:,} shares"),
              ("Usual daily notional", f"USD {m['usual_daily_notional_usd']:,}",
               f"{m['multiple_of_usual']:,.0f}× usual" if m["multiple_of_usual"] else "No prior trading"),
              ("News move", f"{m['news_move_pct']:+.0f}%", m["news_ts"]),
              ("Est. profit", f"USD {m['estimated_profit_at_next_open_usd']:,}", "At the next-day open")]
    tiles(tl)

    tab_chart, tab_tl, tab_acct, tab_news, tab_metrics = st.tabs(["Chart", "Order timeline", "Accounts", "News", "All metrics"])
    with tab_chart:
        alert_chart(a)
    with tab_tl:
        t = get_order_timeline(pick)
        st.caption(f"{t['event_count']} events, {t['window'][0]} to {t['window'][1]} ET"
                   + (" (first 80 shown; the analyst can narrow the window)" if t["truncated"] else ""))
        st.dataframe(pd.DataFrame(t["events"]), hide_index=True, width="stretch")
    with tab_acct:
        for acct in a["accounts"]:
            p = get_account_profile(acct)
            with st.expander(f"{acct} · {p['name']} · {p['type'].replace('_', ' ')}", expanded=acct == a["accounts"][0]):
                st.markdown(f"**Desk:** {p['desk']}  \n**Trader:** {p.get('trader') or 'none'}  \n"
                            f"**Beneficial owner:** {p['beneficial_owner']} · **Manager:** {p['investment_manager']} · "
                            f"**Opened:** {p['opened']}")
                st.markdown(md_safe(p["notes"]))
                if p["linked_accounts"]:
                    st.markdown("**Linked accounts:** " + ", ".join(f"{x['account_id']} ({x['link']})" for x in p["linked_accounts"]))
                if p["prior_alerts"]:
                    st.dataframe(pd.DataFrame(p["prior_alerts"]), hide_index=True, width="stretch")
                h = get_trading_history(acct, a["symbol"])
                s = h["summary"]
                st.caption(f"{a['symbol']} history: traded on {s['days_with_trades_before_trade_date']} of the 20 prior days. "
                           + (f"Close-window buying on {', '.join(s['days_with_close_window_buying'])}."
                              if s["days_with_close_window_buying"] else ""))
    with tab_news:
        items = get_news(a["symbol"])["items"]
        if not items:
            st.caption(f"No news for {a['symbol']} in the feed.")
        for n in items:
            st.markdown(f"**{n['ts'][:16]}** · {esc(n['source'])}  \n{md_safe(n['headline'])}  \n"
                        f"<span style='color:{MUTED};font-size:.85rem'>{esc(n['detail'])}</span>", unsafe_allow_html=True)
    with tab_metrics:
        st.json(a["metrics"], expanded=True)

    section("Alert review", "Draft a review from the rules engine alone, or ask the analyst to investigate and write one.")
    c1, c2 = st.columns([1, 3])
    if c1.button("Draft and submit (rules engine)", key=f"draft_{pick}"):
        rec = {"High": "escalate", "Medium": "request_info", "Low": "close"}[a["priority"]]
        out = cases.draft_alert_report(pick, f"Rules-engine draft without an analyst narrative. {a['headline']}.", rec,
                                       created_by="web app", conn=conn())
        cases.submit_for_review(out["case_id"], actor="web app", conn=conn())
        c2.success(f"{out['case_id']} drafted and sent to Decisions.")

    def _go_analyst(alert_id: str):
        st.session_state.pending_question = f"Investigate {alert_id} and draft the alert review."
        st.session_state.page = "Ask the analyst"

    c2.button("Ask the analyst to investigate this alert", on_click=_go_analyst, args=(pick,))

# ---------------------------------------------------------------------------- Ask the analyst

elif page == "Ask the analyst":
    title("Ask the analyst", "Claude investigates alerts with the same tools as the MCP server: order timelines, market "
                             "data, account profiles, trading history and news. It can submit a review but cannot close, "
                             "escalate or report an alert.",
          "Open <i>Show working</i> under an answer to see every tool call. " + SYNTH)
    try:
        client = make_client()
    except Exception as exc:  # no SDK or no credentials
        st.warning("Chat needs Anthropic credentials. Run `ant auth login`, or put `ANTHROPIC_API_KEY=sk-ant-...` in a "
                   f"`.env` file in this folder, then refresh this page. ({type(exc).__name__})")
        st.stop()

    st.session_state.setdefault("api_messages", [])
    st.session_state.setdefault("transcript", [])

    def render_tool(call: dict):
        r = call["result"]
        args = ", ".join(f"{k}={v!r}" for k, v in call["input"].items()
                         if k not in ("summary", "key_evidence", "mitigating_factors", "open_items"))
        st.markdown(f"`{call['name']}({args})`")
        if isinstance(r, dict) and "error" in r:
            st.caption(f"Returned an error: {r['error']}")
            return
        st.json(r, expanded=False)

    for msg in st.session_state.transcript:
        with st.chat_message(msg["role"]):
            st.markdown(md_safe(msg["text"]))
            if msg.get("tools"):
                with st.expander(f"Show working ({len(msg['tools'])} tool call{'s' if len(msg['tools']) != 1 else ''})"):
                    for call in msg["tools"]:
                        render_tool(call)

    asked = sum(1 for m in st.session_state.transcript if m["role"] == "user")
    question = st.session_state.pop("pending_question", None)
    if not st.session_state.transcript and not question:
        section("Try one of these")
        for i, s in enumerate(SUGGESTIONS):
            if st.button(s, key=f"sug{i}"):
                question = s
    typed = st.chat_input("Ask about an alert…", disabled=asked >= MAX_QUESTIONS)
    question = typed or question
    if asked >= MAX_QUESTIONS:
        st.caption(f"This session has reached its {MAX_QUESTIONS}-question limit. Reload the page to start again.")

    if question:
        st.session_state.transcript.append({"role": "user", "text": question})
        with st.chat_message("user"):
            st.markdown(md_safe(question))
        st.session_state.api_messages.append({"role": "user", "content": question})
        with st.chat_message("assistant"):
            box, text, calls = st.empty(), "", []
            status = st.status("Working…", expanded=False)
            try:
                for ev in stream_turn(client, SurvTools(conn()), st.session_state.api_messages, DEFAULT_MODEL):
                    if ev["type"] == "text":
                        text += ev["text"]
                        box.markdown(md_safe(text))
                    elif ev["type"] == "tool":
                        calls.append(ev)
                        status.update(label=f"{len(calls)} tool call{'s' if len(calls) != 1 else ''}: {ev['name']}…")
                    elif ev["type"] == "stopped":
                        text += ("\n\n" if text else "") + ev["text"]
                        box.markdown(md_safe(text))
            except Exception as exc:
                text += f"\n\nThe request failed: {type(exc).__name__}: {exc}"
                box.markdown(md_safe(text))
            status.update(label=f"Done · {len(calls)} tool call{'s' if len(calls) != 1 else ''}", state="complete")
        st.session_state.transcript.append({"role": "assistant", "text": text, "tools": calls})
        st.rerun()

# ---------------------------------------------------------------------------- Decisions

elif page == "Decisions":
    pending = cases.list_cases("pending_review", conn=conn()) + cases.list_cases("pending_second_approval", conn=conn())
    title("Decisions", f"<b>{len(pending)}</b> alert review{'s' if len(pending) != 1 else ''} waiting for a decision. "
                       "This is the human-in-the-loop step: the agent investigates and recommends, a named reviewer decides.",
          "Controls: a named reviewer and a written rationale on every decision; a trader named in the alert cannot "
          "review it; filing a report (SAR/STOR) needs two different reviewers, and so does closing an alert the analyst "
          "recommended escalating or reporting. " + SYNTH)
    if not pending:
        st.info("Nothing to decide. Draft a review on the Investigate page, or ask the analyst to investigate an alert.")
        st.stop()
    pick = st.selectbox("Review", [c["case_id"] for c in pending],
                        format_func=lambda c: next(f"{c} · {RULES[p['rule']]} · {p['symbol']} · recommends {p['recommendation']} · "
                                                   f"{STATUS_LABEL[p['status']]}" for p in pending if p["case_id"] == c))
    case = cases.get_case(pick, conn=conn())
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown(f'<div class="k-banner">Prepared by {esc(case["created_by"])} on {esc(case["created_at"])}</div>',
                    unsafe_allow_html=True)
        with st.container(border=True, height=640):
            st.markdown(md_safe(case["markdown"]))
    with right:
        section("Decision", f"Status: {STATUS_LABEL[case['status']]}. Analyst recommends: "
                            f"{DECISION_LABEL.get(case['recommendation'], case['recommendation'])}.")
        if case["status"] == "pending_second_approval":
            first = next((e for e in reversed(case["history"]) if e["action"] == case["pending_decision"]), None)
            if first:
                st.info(f"{first['actor']} chose to {case['pending_decision']}: “{first['note']}”. A different reviewer must "
                        "confirm it, or choose another decision.")
        reviewer = st.text_input("Your name", key="reviewer")
        decision = st.radio("Decision", ["escalate", "report", "request_info", "close"], format_func=DECISION_LABEL.get)
        rationale = st.text_area("Rationale (required)", key=f"why_{pick}", height=110)
        if st.button("Record decision", type="primary"):
            try:
                out = cases.record_decision(pick, decision, reviewer, rationale, conn=conn())
                st.success(f"{out['case_id']}: {STATUS_LABEL[out['status']]} (recorded by {out['decided_by']}). "
                           + out.get("message", ""))
            except (ValueError, PermissionError, LookupError) as exc:
                st.error(str(exc))
        section("History")
        st.dataframe(pd.DataFrame(cases.get_case(pick, conn=conn())["history"])[["ts", "actor", "action", "to_status", "note"]],
                     hide_index=True, width="stretch")

# ---------------------------------------------------------------------------- Audit trail

elif page == "Audit trail":
    ev = cases.audit_trail(conn=conn())
    title("Audit trail", f"<b>{len(ev)}</b> recorded events across <b>{len(cases.list_cases(conn=conn()))}</b> alert reviews, "
                         "newest first. Every draft, submission and decision is logged with who made it.", SYNTH)
    if ev:
        st.dataframe(pd.DataFrame(ev)[["ts", "case_id", "actor", "actor_type", "action", "from_status", "to_status", "note"]],
                     hide_index=True, width="stretch")
    section("All alert reviews")
    allc = cases.list_cases(conn=conn())
    if allc:
        st.dataframe(pd.DataFrame(allc)[["case_id", "alert_id", "rule", "symbol", "status", "recommendation",
                                         "created_by", "created_at"]], hide_index=True, width="stretch")
