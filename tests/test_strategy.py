import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
from strategy import (AssetView, order_delta_usd, qty_for_usd,
                      target_weight, target_weights, trend_score)

NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)
UP = [100.0 + i * 0.2 for i in range(72)]
DOWN = [120.0 - i * 0.2 for i in range(72)]
FLAT = [100.0] * 72


def view(closes, funding=0.0, asset="BTC"):
    return AssetView(asset, closes[-1], closes, funding)


def test_trend_signs():
    assert trend_score(UP) > 0.5
    assert trend_score(DOWN) < -0.5
    assert trend_score(FLAT) == 0.0
    assert trend_score([1.0, 2.0]) == 0.0


def test_long_pays_funding_halved():
    plain = target_weight(view(UP, 0.0))
    paying = target_weight(view(UP, 0.0002))
    earning = target_weight(view(UP, -0.0002))
    assert 0 < paying < plain < earning <= 0.10


def test_short_earns_positive_funding():
    plain = target_weight(view(DOWN, 0.0))
    earning = target_weight(view(DOWN, 0.0002))
    assert plain < 0 and earning < plain


def test_gross_cap_and_derisk():
    views = [view(UP, -0.001, "BTC"), view(UP, -0.001, "ETH"),
             view(UP, -0.001, "SOL")]
    w = target_weights(views, 100000.0, NOW)
    assert sum(abs(x) for x in w.values()) <= 0.30 + 1e-9
    w2 = target_weights(views, 98000.0, NOW)
    assert sum(abs(x) for x in w2.values()) < \
        sum(abs(x) for x in w.values())


def test_halt_and_flatten_zero_targets():
    views = [view(UP)]
    assert target_weights(views, 97000.0, NOW)["BTC"] == 0.0
    late = datetime(2027, 1, 2, 21, 0, tzinfo=timezone.utc)
    assert target_weights(views, 100000.0, late)["BTC"] == 0.0


def test_order_band_and_cap():
    assert order_delta_usd(0.08, 7000.0, 100000.0) == 0.0
    assert order_delta_usd(0.08, 0.0, 100000.0) == 8000.0
    assert order_delta_usd(0.10, -50000.0, 100000.0) == 20000.0
    assert order_delta_usd(0.0, 500.0, 100000.0,
                           flattening=True) == -500.0


def test_qty_floor():
    assert qty_for_usd(8000.0, 100000.0) == "0.08"
    assert qty_for_usd(-100.0, 3.0) == "33.333333"
