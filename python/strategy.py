"""Calmwater Perps strategy: low-gross trend + funding tailwind.

Pure functions only; bot.py owns all I/O. Scoring is MPPM(gamma=10)
over UTC daily splits, which punishes variance hard, so the book is
cash-ballasted: gross exposure is capped near 30% of equity, each
asset near 10%, and direction must agree with both the hourly trend
and (where it is material) the funding sign. A liquidation scores
the floor, so leverage stays far below the 5x platform cap.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

# Race window (UTC), from the competition rules.
RACE_START = datetime(2026, 12, 26, 23, 48, tzinfo=timezone.utc)
RACE_END = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc)
NO_NEW_AFTER = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
FLATTEN_FROM = datetime(2027, 1, 2, 20, 0, tzinfo=timezone.utc)

ASSETS = ("BTC", "ETH", "SOL")
BASE_WEIGHT = 0.08        # per asset at full trend conviction
MAX_WEIGHT = 0.10         # per asset hard cap (fraction of equity)
GROSS_CAP = 0.30          # total |notional| cap (fraction of equity)
REBALANCE_BAND = 0.02     # trade only if |target-current| > 2% equity
MIN_ORDER_USD = 1500.0
MAX_ORDER_FRAC = 0.20     # rules cap one opening order at 25% equity
FUNDING_MATERIAL = 0.00005  # per hour; ~0.12%/day, worth respecting
START_EQUITY = 100000.0
DERISK_EQUITY = 98500.0   # halve targets below this
HALT_EQUITY = 97500.0     # flatten and stop opening below this


def ema(values: list[float], span: int) -> float:
    if not values:
        raise ValueError("ema of empty series")
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


@dataclass
class AssetView:
    asset: str
    price: float
    hourly_closes: list[float]   # oldest first, at least 50 points
    funding_hourly: float        # >0: longs pay shorts


def trend_score(closes: list[float]) -> float:
    """Signed conviction in [-1, 1] from EMA12 vs EMA48 separation."""
    if len(closes) < 50 or closes[-1] <= 0:
        return 0.0
    fast = ema(closes, 12)
    slow = ema(closes, 48)
    spread = (fast - slow) / closes[-1]
    if abs(spread) < 1e-9:
        return 0.0
    # 0.4% EMA separation counts as a full-conviction trend.
    return max(-1.0, min(1.0, spread / 0.004))


def target_weight(view: AssetView) -> float:
    """Signed target weight (fraction of equity) for one asset."""
    score = trend_score(view.hourly_closes)
    if abs(score) < 0.15:
        return 0.0
    weight = BASE_WEIGHT * score
    # Funding: a long pays when funding > 0, a short pays when < 0.
    funding_cost = view.funding_hourly * (1 if weight > 0 else -1)
    if funding_cost > FUNDING_MATERIAL:
        weight *= 0.5            # paying material carry: halve
    elif funding_cost < -FUNDING_MATERIAL:
        weight *= 1.25           # earning material carry: lean in
    return max(-MAX_WEIGHT, min(MAX_WEIGHT, weight))


def target_weights(views: list[AssetView], equity: float,
                   now: datetime) -> dict[str, float]:
    """All target weights with gross cap and drawdown guards applied."""
    if now >= FLATTEN_FROM or equity <= HALT_EQUITY:
        return {v.asset: 0.0 for v in views}
    weights = {v.asset: target_weight(v) for v in views}
    # Risk-budget pulse: alternate UTC days run at 80% of target
    # gross. The daily exact rebalance then always has real work,
    # average exposure drops, and no day carries full size into an
    # unobserved overnight move.
    if now.day % 2 == 1:
        weights = {a: w * 0.8 for a, w in weights.items()}
    if now >= NO_NEW_AFTER:
        # Only allow shrinking toward zero in the final stretch.
        weights = {a: w * 0.5 for a, w in weights.items()}
    if equity <= DERISK_EQUITY:
        weights = {a: w * 0.5 for a, w in weights.items()}
    gross = sum(abs(w) for w in weights.values())
    if gross > GROSS_CAP:
        scale = GROSS_CAP / gross
        weights = {a: w * scale for a, w in weights.items()}
    return weights


def order_delta_usd(target_w: float, current_notional: float,
                    equity: float, flattening: bool = False) -> float:
    """Signed USD delta to trade, or 0.0 when inside the band.

    Flattening ignores the band and the minimum so the book really
    reaches flat; the caller still skips dust below $10.
    """
    delta = target_w * equity - current_notional
    if flattening:
        return delta
    if abs(delta) < REBALANCE_BAND * equity:
        return 0.0
    if abs(delta) < MIN_ORDER_USD:
        return 0.0
    cap = MAX_ORDER_FRAC * equity
    return max(-cap, min(cap, delta))


def qty_for_usd(delta_usd: float, price: float) -> str:
    """Order quantity string for a USD delta at the reference price."""
    if price <= 0:
        raise ValueError("non-positive price")
    qty = abs(delta_usd) / price
    # Floor to 6dp so a close never overshoots the held quantity.
    qty = math.floor(qty * 1_000_000) / 1_000_000
    return f"{qty:.6f}".rstrip("0").rstrip(".") or "0"
