"""FXCM ForexConnect bridge.

Runs on a Linux x86_64 host (NOT on Vercel, NOT on ARM/Termux): keeps one
logged-in ForexConnect session and serves candles as JSON to the Vercel API.
"""
import hmac
import os
import threading

from flask import Flask, abort, jsonify, request
from forexconnect import ForexConnect

FXCM_USER = os.environ["FXCM_USER"]
FXCM_PASS = os.environ["FXCM_PASS"]
FXCM_URL = os.environ.get("FXCM_URL", "http://www.fxcorporate.com/Hosts.jsp")
FXCM_CONNECTION = os.environ.get("FXCM_CONNECTION", "Demo")
BRIDGE_KEY = os.environ["BRIDGE_KEY"]  # shared secret with the Vercel app

TIMEFRAMES = {"m1", "m5", "m15", "m30", "H1", "H2", "H3", "H4", "H6", "H8", "D1", "W1", "M1"}

app = Flask(__name__)
_lock = threading.Lock()
_fx = None


def _reset():
    global _fx
    if _fx is not None:
        try:
            _fx.logout()
        except Exception:
            pass
    _fx = None


def _login():
    global _fx
    if _fx is None:
        fx = ForexConnect()
        fx.login(FXCM_USER, FXCM_PASS, FXCM_URL, FXCM_CONNECTION)
        _fx = fx
    return _fx


def _field(arr, name):
    for n in arr.dtype.names:
        if n.lower() == name.lower():
            return arr[n]
    raise KeyError(name)


def fetch(symbol, tf, count):
    with _lock:
        for attempt in (1, 2):
            try:
                arr = _login().get_history(symbol, tf, None, None, count)
                break
            except Exception:
                _reset()
                if attempt == 2:
                    raise
    times = _field(arr, "Date").astype("datetime64[s]").astype("int64")
    o, h, l, c = (_field(arr, k) for k in ("BidOpen", "BidHigh", "BidLow", "BidClose"))
    try:
        v = _field(arr, "Volume")
    except KeyError:
        v = [0] * len(times)
    return [
        {
            "time": int(times[i]),
            "open": float(o[i]),
            "high": float(h[i]),
            "low": float(l[i]),
            "close": float(c[i]),
            "volume": float(v[i]),
        }
        for i in range(len(times))
    ]


@app.before_request
def auth():
    if request.path == "/health":
        return
    if not hmac.compare_digest(request.headers.get("x-bridge-key", ""), BRIDGE_KEY):
        abort(401)


@app.get("/health")
def health():
    return jsonify(ok=True)


@app.get("/candles")
def candles():
    symbol = request.args.get("symbol", "EUR/USD")
    tf = request.args.get("tf", "m5")
    try:
        count = max(1, min(2000, int(request.args.get("count", 500))))
    except ValueError:
        abort(400)
    if tf not in TIMEFRAMES:
        abort(400)
    try:
        return jsonify(candles=fetch(symbol, tf, count))
    except Exception as e:
        return jsonify(error=str(e)), 502
