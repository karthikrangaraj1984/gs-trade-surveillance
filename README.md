# Trade Surveillance Agent

A working demo of an AI agent for markets compliance. A rules engine scans a day of equity order flow for **spoofing and layering, wash trades, front-running, marking the close and insider dealing**. Claude then investigates each alert the way a surveillance analyst would: it reads the order timeline, market data, account profile, trading history and news, says whether the pattern is manipulative or has an innocent explanation, and drafts an alert review. **A person makes the decision.** The agent can draft and submit a review, but it has no way to close, escalate or report an alert.

> **All data is synthetic.** Every company, ticker, trader, account, client and news item was invented for this demo. Any resemblance to a real one is coincidental. This is not a compliance tool, and the rule thresholds are illustrative.

| Front end | Use |
|---|---|
| **Streamlit web app** (`app.py`) | Alerts, Investigate (charts and evidence), *Ask the analyst* chat, Decisions (the human step) and Audit trail |
| **Claude agent** (`python -m surv.agent`) | A command-line analyst that investigates alerts and drafts reviews |
| **MCP server** (`python -m surv.server`) | The same tools in Claude Desktop or Claude Code. Reviews it drafts appear on the web app's Decisions page |

## Demo video

[**Watch the 5-minute demo**](docs/demo.mp4) ([subtitles](docs/demo.srt)). It covers the workflow, the five rules, the evidence charts, two live Claude investigations and the two-person reporting step.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.png">
  <img alt="Architecture: synthetic trading day, rules engine, shared tool layer, front ends (Claude agent, Streamlit app, MCP server), alert reviews and audit trail, and the named human reviewer" src="docs/architecture.png">
</picture>

## Why an agent, and not just rules

Surveillance rules are built to over-catch, and most alerts they raise are false positives. A market maker cancels thousands of quotes a day. An index fund buys heavily at the close on a rebalance date. A new client's adviser buys a model portfolio that happens to include a takeover target. The rules can't tell these apart from manipulation, so analysts spend their day pulling the same evidence for each alert.

The demo day has 12 alerts, and **the rules engine ranks some of the innocent ones above real ones.** The registered market maker scores 70 (High), close to the real spoofer at 74. Claude's job is to explain the difference with evidence, and the reviewer's job is to decide.

## The demo day

Monday 14 Dec 2026, 09:30 to 16:00 US Eastern, reviewed the next morning (15 Dec), the way surveillance teams work. Eight fictional stocks, 5-second market data, about 5,000 firm orders and 650 executions, client block orders, a news feed, daily prices and 20 days of account history. Rebuild it with `python -m surv.generate` (fixed seed).

| Alert | Rule | What happened | What the evidence shows |
|---|---|---|---|
| ALR-1214-01 | Spoofing / layering · HXRB | A prop trader stacks five 5,000-share sell orders above the market, buys 2,500 as the price dips, then cancels every sell order within 6 s. He does this four times. | **Real.** One-sided, 10× the genuine order, repeated, and there are two prior alerts on the same trader |
| ALR-1214-02 | Spoofing / layering · OLMX | 56 "episodes" of cancelled orders, 4,678 orders, 99% cancel rate | **False positive.** The registered market maker requotes 2,000 × 2,000 every 10 s |
| ALR-1214-03 | Spoofing / layering · PNVG | A trader pulls 24,000 shares of bids and sells 4,000 | **False positive.** A guidance cut hit the newswire 2 s before the cancels |
| ALR-1214-04 | Wash trade · QVNB | Two accounts trade 60,000 shares back and forth, about 29% of the day's volume | **Real.** Same beneficial owner, no change in ownership, and the stock is short of an index liquidity threshold |
| ALR-1214-05 | Wash trade · CSDN | A DMA client's two strategies trade with each other | **Operational.** Self-match prevention was left off on a new FIX session |
| ALR-1214-06 | Wash trade · PNVG | Two funds with one manager cross 85,000 shares | **False positive.** A compliance-approved cross at the mid, between different beneficial owners |
| ALR-1214-07 | Front-running · TRLW | The sales trader handling a pension fund's 400,000-share buy order buys 15,000 in his personal account 38 s after receiving it, then sells after the client order is done | **Real.** About $6,560 profit, no pre-clearance, and his first-ever TRLW trade |
| ALR-1214-08 | Front-running · TRLW | An index arbitrage algo buys TRLW 29 s after the client order arrives | **False positive.** Its VWAP parent order started at 09:31, part of an announced index rebalance, behind an information barrier |
| ALR-1214-09 | Marking the close · BRMQ | A fund buys 27% of the volume in the last 3 minutes, lifting the offer 9 times; the close rises 2.6% | **Real.** It strikes its NAV at the close, BRMQ is its biggest holding, and it did the same on 3 of the prior 5 days |
| ALR-1214-10 | Marking the close · CSDN | An index fund is 22% of closing volume; the close rises 1.4% | **False positive.** A market-on-close order placed at 15:38 for an announced index inclusion |
| ALR-1214-11 | Insider dealing · KSTV | A self-directed client buys $1.7m of KSTV over three days, ahead of a 16:05 takeover announcement | **Real.** His spouse is a paralegal at the target's law firm, $1.5m was wired in the day before, and it's over 600× his usual daily trading |
| ALR-1214-12 | Insider dealing · KSTV | A new client buys $93k of KSTV the same morning | **False positive.** One of 25 stocks in an adviser's model portfolio, bought the same day for a new account |

## Controls on the decision step

| Control | Where it is enforced |
|---|---|
| The agent has no close, escalate or report tool, and `record_decision` refuses the agent's identity | `surv/tools.py`, `surv/cases.py` |
| Every decision needs a named reviewer and a written rationale | `surv/cases.py` |
| A trader named in the alert cannot review it (conflict of interest) | `surv/cases.py` |
| Filing a suspicious activity report (SAR/STOR) needs **two different reviewers** | `surv/cases.py` |
| Closing an alert that the analyst recommended escalating or reporting also needs a second reviewer | `surv/cases.py` |
| A new draft supersedes any open review of the same alert, and every step is written to the audit trail | `surv/cases.py` |

## Quick start (Windows)

```powershell
.\setup.ps1        # venv, packages, empty case database
.\run_app.bat      # opens http://localhost:8501
.\run_agent.bat    # optional: chat with the analyst in the terminal
.\reset_demo.bat   # optional: delete all alert reviews to start the demo again
```

macOS or Linux:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m surv.cli init
python -m streamlit run app.py
```

The chat needs Anthropic credentials: run `ant auth login`, or put `ANTHROPIC_API_KEY=sk-ant-...` in a `.env` file in this folder. Everything except the chat works without a key.

## A five-minute demo

1. **Alerts.** Twelve alerts, six of them High. Point out that the score only ranks how strongly a pattern matched: the market maker (02) sits next to the spoofer (01).
2. **Investigate → ALR-1214-01.** The chart shows five sell orders stacked above the market, the price dipping, the buy filling at the low, and every sell order cancelled within seconds. Switch episodes to show it repeats.
3. **Investigate → ALR-1214-07.** The staff account's buy lands 38 s after the client order arrives (dashed line), and its sale comes right after the client's buying ends.
4. **Ask the analyst:** *"ALR-1214-02 scores almost as high as ALR-1214-01. Is it real spoofing?"* Claude pulls the account profile and timeline, finds the designated market maker's symmetric 10-second quotes, recommends closing, and drafts and submits the review. Open *Show working* to see each tool call.
5. **Ask the analyst:** *"Who bought KSTV before the acquisition news, and which of them should worry us?"* Claude connects the spouse at the target's law firm to the buying, and explains why the model-portfolio account is different.
6. **Decisions.** Try to decide the front-running review as *Ryan Kessler*: refused, because he is named in the alert. Choose *Report* as one reviewer: it moves to *Needs second reviewer*. Confirm under a second name, and it is reported.
7. **Audit trail.** Every draft, submission and decision, with who made it and whether that was the agent or a person.

## Command line

```bash
python -m surv.cli alerts
python -m surv.cli show-alert ALR-1214-07         # metrics the rule saw
python -m surv.cli timeline ALR-1214-01           # orders, fills and cancels with the bid/ask
python -m surv.cli draft ALR-1214-07 --submit     # rules-engine review, sent for decision
python -m surv.cli decide CASE-1214-07-1 escalate --reviewer "A. Reviewer" --rationale "Staff trade ahead of client block"
python -m surv.cli show CASE-1214-07-1
python -m surv.cli audit
python -m surv.agent -q "Go through today's alerts: which would you close, and which need escalating?"
```

## Tools (agent and MCP)

| Tool | Returns |
|---|---|
| `list_alerts` | The day's alerts with priority, accounts and review status |
| `get_alert` | The rule and its definition, accounts, traders, score and the metrics that tripped it |
| `get_order_timeline` | Every order placed, filled and cancelled by the alert's accounts, with the bid/ask at each event |
| `get_market_data` | Prices, volume, VWAP and the closing auction for a window |
| `get_account_profile` | Owner, desk, trader, KYC notes, linked accounts, market-maker status, prior alerts |
| `get_trading_history` | 20 days of daily trading, including buying in the last 10 minutes |
| `get_news` | Press releases, index notices and newswire items with timestamps |
| `get_client_orders` | Client block orders with receipt time and handling trader |
| `draft_alert_report` | Saves a review with summary, recommendation, evidence, mitigating factors and open items |
| `submit_for_review` | Sends a draft to the human decision queue |
| `get_case`, `list_cases` | Reviews, status and history |

## The rules

| Rule | Fires when |
|---|---|
| Spoofing / layering | Orders cancelled within 10 s and under 10% filled, at least 5× the size of a fill the same account got on the other side while they were live |
| Wash trade | Internal matches where buyer and seller are the same account, have the same beneficial owner, or have the same investment manager |
| Front-running | Firm or employee orders on the same side as a client block order (100,000 shares or 5% of ADV), within 30 minutes of receipt |
| Marking the close | An account is at least 15% of volume from 15:50 to the close (auction included) and the price moves at least 1% its way |
| Insider dealing | Buying in the 5 trading days before news that moves the price 10% or more: 10× usual daily notional, or a first-ever trade of $50,000 or more |

Thresholds are in `surv/config.py`. Priority bands: High 70+, Medium 40 to 69, Low under 40.

## Claude Desktop

Copy `claude_desktop_config.example.json` into Claude Desktop's config, fix the paths, and restart. Point `SURV_DB` at the same file the web app uses (`data/surv_cases.sqlite`), and reviews drafted in Claude Desktop appear on the web app's Decisions page.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `SURV_DB` | `data/surv_cases.sqlite` | Alert reviews and audit trail |
| `SURV_SEED` | `data/seed` | The synthetic trading day |
| `SURV_AGENT_MODEL` / `SURV_AGENT_EFFORT` | `claude-opus-5-5` / `medium` | Claude model and effort |

## Layout

```
surv/
  generate.py     builds the synthetic trading day in data/seed/ (fixed seed)
  data.py         loads the seed data
  rules.py        the five surveillance rules and alert scoring
  investigate.py  evidence tools: timeline, market data, accounts, history, news, client orders
  cases.py        alert reviews, decision workflow and controls, audit trail (SQLite)
  tools.py        the shared tool surface
  agent.py        Claude agent loop (Messages API, streaming, manual tool loop)
  server.py       MCP server
  cli.py          command line
app.py            Streamlit web app
docs/             architecture diagram and demo video
tests/            pytest, including a scripted stand-in for Claude so the suite needs no API key
```

Run the tests with `python -m pytest`.

## How this would change in production

- **Data.** The firm's order management and execution records (with full order lifecycle and venue), consolidated market data and depth of book, an entitled news feed, employee personal-trading and pre-clearance records, and the information-barrier and insider lists.
- **Rules.** Calibrated per product and venue, with recorded alert rates and back-testing. Market-maker and algorithmic flow would be tagged and handled with its own rules rather than excluded.
- **Scale.** Claude would triage and draft for every alert, with the deterministic rule metrics kept as the evidence of record. Model behaviour would be validated and monitored like any other model.
- **Records.** An append-only audit store, reviewer entitlements, case management for escalations, and regulatory reporting (SAR/STOR) kept outside the agent.
