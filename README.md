# FX Chart

TradingView-style candlestick chart (Lightweight Charts) fed by FXCM via ForexConnect.

```
Browser ──> Vercel (public/ + api/candles.js) ──> Bridge (bridge/, Python + ForexConnect) ──> FXCM
```

Why a bridge: ForexConnect is a native x86_64 SDK, so it can't run in Vercel
serverless functions. The bridge runs on any Linux x86_64 host (Docker).

## Modes
- `BRIDGE_URL` **not set** -> `/api/candles` returns clearly-labelled SIMULATED data.
- `BRIDGE_URL` set -> real FXCM candles via the bridge (errors are shown, never faked).

## Vercel
Import the repo, no build settings needed. Optional env vars: `BRIDGE_URL`, `BRIDGE_KEY`.

## Bridge
```
cd bridge
docker build -t fx-bridge .
docker run -p 8080:8080 \
  -e FXCM_USER=... -e FXCM_PASS=... -e FXCM_CONNECTION=Demo \
  -e BRIDGE_KEY=some-long-random-secret fx-bridge
curl -H "x-bridge-key: some-long-random-secret" "localhost:8080/candles?symbol=EUR/USD&tf=m5&count=5"
```
Deploy the same image to Render / Railway / Fly.io / a VPS (x86_64), keep it at one instance,
and put its public URL in Vercel as `BRIDGE_URL`.
