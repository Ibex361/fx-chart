"""FXCM ForexConnect bridge.

Runs on a Linux x86_64 host (NOT on Vercel, NOT on ARM/Termux): keeps one
logged-in ForexConnect session, serves candles, and watches live prices for alerts.
"""
import datetime
import hmac
import os
import threading
import time

from flask import Flask, abort, jsonify, request
from forexconnect import ForexConnect

from alerts import AlertEngine
from store import Store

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


# ---------------------------------------------------------------- live prices (for alerts)
def read_bids():
    """{symbol: bid} straight from the live offers table (no network call)."""
    with _lock:
        offers = _login().get_table(ForexConnect.OFFERS)
        out = {}
        for row in offers:
            bid = getattr(row, "bid", None)
            sym = getattr(row, "instrument", None)
            if sym and bid:
                out[sym] = float(bid)
        return out


def current_bid(symbol):
    return read_bids().get(symbol)


def history_range(symbol, since_ts):
    """(low, high, last close) of 1-minute candles since `since_ts`, for catching up after downtime."""
    since_ts = max(since_ts, time.time() - 3 * 86400)
    start = datetime.datetime.utcfromtimestamp(since_ts)
    with _lock:
        arr = _login().get_history(symbol, "m1", start, None, 4000)
    if arr is None or len(arr) == 0:
        return None
    return (float(min(_field(arr, "BidLow"))), float(max(_field(arr, "BidHigh"))), float(_field(arr, "BidClose")[-1]))


store = Store()
engine = AlertEngine(store, current_bid, history_range)
_watch_state = {"ok": False, "error": None, "last_tick": 0}


def watcher():
    caught_up = False
    while True:
        try:
            if not engine.has_active():
                _watch_state["ok"] = True
                time.sleep(2)
                continue
            bids = read_bids()
            now = time.time()
            if not caught_up:
                engine.catch_up(now)
                caught_up = True
            for sym, bid in bids.items():
                engine.on_price(sym, bid, now)
            engine.heartbeat(now)
            _watch_state.update(ok=True, error=None, last_tick=now)
            time.sleep(1)
        except Exception as e:  # login lost, weekend disconnect, network blip ...
            _watch_state.update(ok=False, error=str(e)[:200])
            with _lock:
                _reset()
            caught_up = False
            time.sleep(10)


if not os.environ.get("NO_WATCHER"):
    threading.Thread(target=watcher, daemon=True, name="alert-watcher").start()


# ---------------------------------------------------------------- HTTP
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


def _err(e, code=400):
    return jsonify(error=str(e)), code


@app.get("/alerts")
def alerts_list():
    return jsonify(alerts=engine.public(), log=engine.log(40), persistent=store.persistent,
                   subscribers=len(engine.subs), watcher=_watch_state, now=time.time())


@app.post("/alerts")
def alerts_create():
    d = request.get_json(silent=True) or {}
    try:
        return jsonify(alert=engine.create(d, ref=d.get("ref")))
    except ValueError as e:
        return _err(e)


@app.route("/alerts/<aid>", methods=["PATCH"])
def alerts_update(aid):
    d = request.get_json(silent=True) or {}
    try:
        return jsonify(alert=engine.update(aid, d, ref=d.get("ref")))
    except KeyError:
        return _err("no such alert", 404)
    except ValueError as e:
        return _err(e)


@app.route("/alerts/<aid>", methods=["DELETE"])
def alerts_delete(aid):
    engine.delete(aid)
    return jsonify(ok=True)


@app.get("/push/key")
def push_key():
    try:
        return jsonify(key=engine.public_key())
    except Exception as e:
        return _err(e, 500)


@app.post("/push/subscribe")
def push_subscribe():
    d = request.get_json(silent=True) or {}
    try:
        return jsonify(id=engine.add_sub(d.get("subscription"), d.get("ua", "")), subscribers=len(engine.subs))
    except ValueError as e:
        return _err(e)


@app.post("/push/unsubscribe")
def push_unsubscribe():
    d = request.get_json(silent=True) or {}
    if d.get("endpoint"):
        engine.remove_sub(d["endpoint"])
    return jsonify(ok=True, subscribers=len(engine.subs))


@app.post("/push/test")
def push_test():
    res = engine.push_all({"title": "FX Chart test", "body": "Notifications are working 🎉", "tag": "test", "url": "/"})
    return jsonify(res)
