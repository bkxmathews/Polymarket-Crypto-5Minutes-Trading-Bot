"""Offline compatibility metadata for the v6 regression tests. Never used by V2."""

if __name__ == "__main__":
    raise SystemExit("Somente prática. Use python -I -S run.py")
import os
from decimal import Decimal
from core.updown_assets import make_trade_key, parse_active_assets

BOT_VERSION = "6.0.0"
ACTIVE_ASSETS = parse_active_assets()
MULTI_ASSET_MODE = len(ACTIVE_ASSETS) > 1
MARTINGALE_BASE_USD = Decimal(
    os.getenv("MARTINGALE_BASE_USD") or os.getenv("MARKET_BUY_USD") or "1"
)
IS_PREMIUM_PLAN = os.getenv("BOT_PLAN") == "premium"
PREDICTOR_MIN_SCORE = 0.55 if IS_PREMIUM_PLAN else 0.50
PREDICTOR_POLL_SECONDS = 3 if IS_PREMIUM_PLAN else 5
PREDICTOR_REQUIRE_TREND_ALIGN = IS_PREMIUM_PLAN
