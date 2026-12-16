"""Paths and settings. Everything can be overridden with environment variables."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = Path(os.environ.get("SURV_SEED", PROJECT_ROOT / "data" / "seed"))
DATA_DIR = Path(os.environ.get("SURV_DATA", PROJECT_ROOT / "data"))
DB_PATH = Path(os.environ.get("SURV_DB", DATA_DIR / "surv_cases.sqlite"))

# The bundled data is one synthetic trading day, reviewed the next morning (T+1), as surveillance teams do.
TRADE_DATE = date(2026, 12, 14)
REVIEW_DATE = date(2026, 12, 15)
TIMEZONE = "US/Eastern"
SESSION_OPEN, SESSION_CLOSE = "09:30:00", "16:00:00"

# Spoofing / layering
SPOOF_MAX_LIFE_S = float(os.environ.get("SURV_SPOOF_MAX_LIFE_S", 10))   # a "flash" order is cancelled within this
SPOOF_MAX_FILL_RATIO = 0.10                                              # ...and is less than 10% filled
SPOOF_MIN_LEG_QTY = 1_000
SPOOF_OPPOSITE_WINDOW_S = 3.0          # opposite-side fill between the first placement and last cancel + 3 s
SPOOF_MIN_SIZE_RATIO = 5.0             # cancelled size at least 5x the opposite-side fill

# Wash trades: internal matches with no change in beneficial ownership (same account, owner or manager)

# Front-running
BLOCK_MIN_QTY = 100_000                # a client order this large is a "block"
BLOCK_MIN_PCT_ADV = 5.0                # ...or this share of average daily volume
FRONT_WINDOW_MIN = 30                  # firm orders on the same side within 30 minutes of receipt

# Marking the close
CLOSE_WINDOW_START = "15:50:00"
CLOSE_MIN_SHARE_PCT = 15.0             # account's share of market volume in the last 10 minutes and the auction
CLOSE_MIN_MOVE_PCT = 1.0               # price move in the account's direction over the same window

# Insider dealing (trading ahead of price-sensitive news)
INSIDER_LOOKBACK_DAYS = 5              # trading days up to and including the announcement day
INSIDER_MIN_MOVE_PCT = 10.0            # next-day reaction that makes news "price sensitive"
INSIDER_MIN_MULTIPLE = 10.0            # net buying at least 10x the account's average daily notional
INSIDER_FIRST_TRADE_MIN_USD = 50_000   # or a first-ever trade in the name of at least this much

PRIORITY_BANDS = [(70, "High"), (40, "Medium"), (0, "Low")]
