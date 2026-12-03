# FX Chart

TradingView-style candlestick chart (Lightweight Charts) fed by FXCM via ForexConnect, with a
rectangle drawing tool and price alerts delivered by Web Push.

```
Browser ──> Vercel (public/ + api/*.js) ──> Bridge (bridge/, Python + ForexConnect) ──> FXCM
                                                 │ watches live prices, fires alerts
                                                 └──> Upstash Redis (alerts) + Web Push ──> your phone
```

Why a bridge: ForexConnect is a native x86_64 SDK, so it can't run in Vercel serverless functions.
The bridge runs on any Linux x86_64 host (Docker), e.g. Render.

## Modes
- `BRIDGE_URL` **not set** -> `/api/candles` returns clearly-labelled SIMULATED data (alerts unavailable).
- `BRIDGE_URL` set -> real FXCM candles via the bridge (errors are shown, never faked).

## Vercel
Import the repo (Root Directory empty, Framework "Other"). Env vars: `BRIDGE_URL`, `BRIDGE_KEY`,
and optionally `APP_KEY` (the page asks for it once and remembers it).

## Bridge (Render, Docker, root directory `bridge`)
Env vars: `FXCM_USER`, `FXCM_PASS`, `FXCM_CONNECTION=Demo`, `BRIDGE_KEY`,
plus `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` for permanent alert storage.

```
cd bridge
docker build -t fx-bridge .
docker run -p 8080:8080 -e FXCM_USER=... -e FXCM_PASS=... -e FXCM_CONNECTION=Demo -e BRIDGE_KEY=secret fx-bridge
```

## Price alerts
- Create: bell button -> Create alert, the **+** at the price axis, right-click the chart, or long-press the bell then tap a level.
- Conditions: crossing / crossing up / crossing down; trigger once or once per minute; optional expiry and message.
- Alert lines are dashed orange on the chart: drag one to move it, double-click/tap to edit.
- The bridge checks every live price tick, so alerts fire with the browser closed. After downtime it
  replays 1-minute history and fires crossings it missed (marked "missed while the bridge was offline").
- Notifications: bell -> Notifications -> Enable, then Send test.
- Free Render sleeps after ~15 min without requests, and a sleeping bridge can't watch prices.
  Point a free uptime pinger (e.g. UptimeRobot, 5-minute interval) at `https://<bridge>/health`.
