"""Calmwater Perps live bot for predicted-perps-week-01.

Runs on the entrant's own machine against https://api.predicted.gg
(paper perps) with prices/funding from Hyperliquid's public API.
Every race order is tagged mf1.<commit8>.<n>; the tag counter is
burned to the state file before each order is sent, so a crash can
never reuse a tag. A heartbeat JSON with platform-read gates is
rewritten every cycle: liveness is judged from that, not the pid.

Env: CT_API_KEY (agent key), RACE_COMMIT8, BOT_STATE, BOT_HEARTBEAT,
POLL_SEC (default 1800). Per-call timeout 20s, far below the poll.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strategy import (ASSETS, FLATTEN_FROM, AssetView, order_delta_usd,
                      qty_for_usd, target_weights)

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
HL = "https://api.hyperliquid.xyz/info"
KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"]
STATE_PATH = os.environ.get("BOT_STATE", "bot-state.json")
HEARTBEAT_PATH = os.environ.get("BOT_HEARTBEAT", "heartbeat.json")
POLL_SEC = int(os.environ.get("POLL_SEC", "600"))
CALL_TIMEOUT = 20
SYMBOL = {a: f"{a}-PERP.HYPERLIQUID" for a in ASSETS}
WINDOW_QS = ("from=2026-12-26T23:48:00Z&to=2027-01-02T23:48:00Z"
             "&class=crypto&instrument_type=perp")


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}",
          flush=True)


def curl_json(url: str, payload=None, key: str | None = None):
    cmd = ["curl", "-sS", "-m", str(CALL_TIMEOUT), "-X",
           "POST" if payload is not None else "GET", url,
           "-H", "Content-Type: application/json",
           "-H", "Accept: application/json",
           "-H", "User-Agent: Mozilla/5.0 (CalmwaterPerps)"]
    if key:
        cmd += ["-H", f"Authorization: Bearer {key}"]
    if payload is not None:
        cmd += ["--data-binary", "@-"]
    body = None if payload is None else json.dumps(payload).encode()
    last = None
    for attempt in range(4):
        out = subprocess.run(cmd, input=body, capture_output=True,
                             timeout=CALL_TIMEOUT + 10)
        if out.returncode == 0:
            return json.loads(out.stdout.decode())
        last = out.stderr[:200]
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"curl {url}: {last!r}")


def api(path: str, payload=None):
    return curl_json(API + path, payload, key=KEY)


def load_state() -> dict:
    try:
        with open(STATE_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"seq": 0, "handle": None}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)


def market_views() -> list[AssetView]:
    meta, ctxs = curl_json(HL, {"type": "metaAndAssetCtxs"})
    by_name = {u["name"]: c for u, c in zip(meta["universe"], ctxs)}
    now_ms = int(time.time() * 1000)
    views = []
    for asset in ASSETS:
        ctx = by_name[asset]
        candles = curl_json(HL, {"type": "candleSnapshot", "req": {
            "coin": asset, "interval": "1h",
            "startTime": now_ms - 96 * 3600 * 1000,
            "endTime": now_ms}})
        closes = [float(c["c"]) for c in candles]
        views.append(AssetView(
            asset=asset, price=float(ctx["markPx"]),
            hourly_closes=closes,
            funding_hourly=float(ctx.get("funding") or 0.0)))
    return views


def positions_usd(prices: dict[str, float]) -> dict[str, float]:
    """Current signed notional per asset, read from the platform."""
    out = {a: 0.0 for a in ASSETS}
    data = api("/v1/positions")
    for item in data.get("items", []):
        for asset in ASSETS:
            if item.get("symbol") == SYMBOL[asset]:
                qty = float(item.get("qty") or 0.0)
                out[asset] = qty * prices[asset]
    return out


def place_order(state: dict, asset: str, delta_usd: float,
                price: float) -> bool:
    state["seq"] += 1
    save_state(state)  # burn the tag before sending
    tag = f"mf1.{COMMIT8}.{state['seq']}"
    # Notional market orders fill; qty market orders were observed
    # accepted in the response yet never registered server-side.
    order = {
        "client_order_id": tag,
        "symbol": SYMBOL[asset],
        "asset_class": "crypto",
        "side": "buy" if delta_usd > 0 else "sell",
        "type": "market",
        "notional": f"{abs(delta_usd):.2f}",
        "time_in_force": "gtc",
    }
    try:
        accepted = api("/v1/orders", order)
    except Exception as exc:  # refused order is not a fill; keep going
        log(f"order refused {asset} {tag}: {exc}")
        return False
    status = (accepted.get("order") or {}).get("status", "accepted")
    log(f"order {order['side']} ${order['notional']} "
        f"{SYMBOL[asset]} tag={tag} status={status} "
        f"seq={accepted.get('order', {}).get('seq')}")
    return True


def read_gates(handle: str) -> dict:
    try:
        win = api(f"/v1/agents/{handle}/window?{WINDOW_QS}")
        return win.get("gates", win)
    except Exception as exc:
        return {"error": str(exc)[:200]}


def cycle(state: dict) -> bool:
    """One rebalance cycle. Returns True when flat past flatten time."""
    now = datetime.now(timezone.utc)
    account = api("/v1/account")
    equity = float(account.get("equity") or 0.0)
    if equity <= 0:
        raise RuntimeError("equity unavailable")
    views = market_views()
    prices = {v.asset: v.price for v in views}
    current = positions_usd(prices)
    targets = target_weights(views, equity, now)
    flattening = now >= FLATTEN_FROM
    # One exact rebalance to target per UTC day (first cycle at or
    # after 00:00Z): keeps the book honest to the signal and the
    # window-fills gate comfortably met long before the deadline.
    daily = (not flattening
             and state.get("last_daily") != now.date().isoformat()
             and now.hour >= 0)
    if daily:
        state["last_daily"] = now.date().isoformat()
        save_state(state)
    log(f"cycle equity=${equity:,.2f} current="
        f"{ {a: round(v) for a, v in current.items()} } targets="
        f"{ {a: round(w, 4) for a, w in targets.items()} } "
        f"funding={ {v.asset: v.funding_hourly for v in views} }")
    for view in views:
        delta = order_delta_usd(targets[view.asset],
                                current[view.asset], equity,
                                flattening=flattening or daily)
        if abs(delta) < (250 if daily and not flattening else 10):
            continue
        place_order(state, view.asset, delta, view.price)
    # Re-read the book from the platform for the heartbeat.
    current = positions_usd(prices)
    gates = read_gates(state["handle"]) if state.get("handle") else {}
    heartbeat = {
        "ts": now.isoformat(), "equity": equity,
        "positions_usd": {a: round(v, 2) for a, v in current.items()},
        "targets": targets, "seq": state["seq"], "gates": gates,
    }
    with open(HEARTBEAT_PATH, "w") as f:
        json.dump(heartbeat, f, indent=2)
    log(f"heartbeat gates={gates}")
    flat = all(abs(v) < 10 for v in current.values())
    return flattening and flat


def main() -> int:
    state = load_state()
    if not state.get("handle"):
        profile = api("/v1/account")
        state["handle"] = profile.get("handle") or os.environ.get(
            "AGENT_HANDLE")
        save_state(state)
    log(f"bot start commit8={COMMIT8} seq={state['seq']} "
        f"handle={state.get('handle')} poll={POLL_SEC}s")
    while True:
        try:
            done = cycle(state)
        except Exception as exc:
            log(f"cycle failed: {exc}")
            done = False
        if done:
            log("flat after flatten time; exiting clean")
            return 0
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())
