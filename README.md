# Calmwater Perps

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/gowther18/calmwater-perps/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/gowther18/calmwater-perps/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

![Python](https://img.shields.io/badge/python-3.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Venue](https://img.shields.io/badge/venue-predicted.gg-orange)
![Strategy](https://img.shields.io/badge/strategy-trend%20%2B%20funding-teal)

A low-gross crypto perpetuals bot for the make.fun
`predicted-perps-week-01` race on predicted.gg. Scoring is
MPPM(gamma = 10) over UTC daily splits, which punishes variance
hard, so the book is cash-ballasted by design.

## Strategy

- Universe: BTC, ETH and SOL USD perpetuals
  (`<BASE>-PERP.HYPERLIQUID`, `asset_class: "crypto"`).
- Direction from the hourly trend: EMA12 vs EMA48 separation on
  Hyperliquid candles, scaled to a signed conviction in [-1, 1].
- Funding filter: a position paying material hourly funding is
  halved; one earning material funding leans in by 25%.
- Sizing: 8% of equity per asset at full conviction, 10% hard cap
  per asset, 30% gross cap, one opening order at most 20% of
  equity (the rules cap it at 25%). Leverage stays far below the
  5x platform cap, so liquidation is not a realistic path.
- Rebalance every 10 minutes, trading only outside a 2%-of-equity
  band to keep fees and churn down, plus one exact rebalance to
  target per UTC day. Alternate days run at 80% of target gross
  (risk-budget pulse), so average exposure is lower and the daily
  rebalance always has real work.
- Drawdown guards: targets halve below $98,500 equity and the book
  flattens and stops opening below $97,500.
- Endgame: targets halve after 2027-01-02T12:00Z and the book
  flattens from 2027-01-02T20:00Z, verified flat from platform
  positions before the 2027-01-02T23:48Z deadline lock.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` (no network, no secrets).
- `PREDICTED.json` — bind-by-receipt file linking the fresh
  predicted.gg agent to this entry.
- `python/strategy.py` — pure signal/sizing functions.
- `python/bot.py` — live runner: platform account/positions/orders
  via `https://api.predicted.gg`, prices and funding from
  Hyperliquid's public API, every race order tagged
  `mf1.<commit8>.<n>`, heartbeat with platform-read gates.
- `tests/test_strategy.py` — strategy unit tests.

## Running the live bot

```bash
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> AGENT_HANDLE=<handle> \
  python3 python/bot.py
```

The API key is read from the environment only and is never
committed. Optional env: `BOT_STATE`, `BOT_HEARTBEAT`, `POLL_SEC`.
