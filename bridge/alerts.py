"""Price-alert engine: crossing detection, persistence, catch-up after downtime, Web Push delivery."""
import base64
import hashlib
import json
import threading
import time
import uuid

LEVEL_MAX_ALERTS = 100
DIRS = ("either", "up", "down")
TRIGGERS = ("once", "minute")
SYMBOL_OK = lambda s: isinstance(s, str) and 5 <= len(s) <= 12 and "/" in s  # noqa: E731


def b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def fmt_price(symbol, p):
    return ("%.3f" if "JPY" in symbol else "%.5f") % p


class AlertEngine:
    def __init__(self, store, get_bid, history_range):
        self.store = store
        self.get_bid = get_bid                  # symbol -> float | None
        self.history_range = history_range      # (symbol, since_ts) -> (low, high, last) | None
        self.lock = threading.RLock()
        self.alerts = {}
        self.subs = {}
        self._vapid = None
        self.heartbeat_ts = 0
        self.last_push_error = None
        self._load()

    # ---------- persistence ----------
    def _load(self):
        self.alerts = self.store.hgetall("fx:alerts")
        self.subs = self.store.hgetall("fx:subs")
        self.heartbeat_ts = float(self.store.get("fx:alive") or 0)

    def _save(self, a):
        self.store.hset("fx:alerts", a["id"], a)

    def heartbeat(self, now):
        if now - self.heartbeat_ts >= 30:
            self.heartbeat_ts = now
            try:
                self.store.set("fx:alive", now)
            except Exception:
                pass

    # ---------- CRUD ----------
    def public(self):
        with self.lock:
            return sorted(self.alerts.values(), key=lambda a: -a["created"])

    def has_active(self):
        with self.lock:
            return any(a["active"] for a in self.alerts.values())

    def _validate(self, d, partial=False):
        out = {}
        if "symbol" in d or not partial:
            if not SYMBOL_OK(d.get("symbol")):
                raise ValueError("bad symbol")
            out["symbol"] = d["symbol"].upper()
        if "level" in d or not partial:
            try:
                lv = float(d.get("level"))
            except (TypeError, ValueError):
                raise ValueError("bad price")
            if not (lv > 0 and lv < 1e7):
                raise ValueError("bad price")
            out["level"] = lv
        if "dir" in d or not partial:
            if d.get("dir", "either") not in DIRS:
                raise ValueError("bad condition")
            out["dir"] = d.get("dir", "either")
        if "trigger" in d or not partial:
            if d.get("trigger", "once") not in TRIGGERS:
                raise ValueError("bad trigger")
            out["trigger"] = d.get("trigger", "once")
        if "expires" in d or not partial:
            ex = d.get("expires")
            out["expires"] = float(ex) if ex not in (None, "", 0) else None
        if "message" in d or not partial:
            out["message"] = str(d.get("message") or "")[:300]
        return out

    def create(self, d, ref=None):
        with self.lock:
            if len(self.alerts) >= LEVEL_MAX_ALERTS:
                raise ValueError("too many alerts (max %d)" % LEVEL_MAX_ALERTS)
            v = self._validate(d)
            price = self._price_for(v["symbol"], ref)
            a = dict(v, id=uuid.uuid4().hex[:12], created=time.time(), active=True, status="active",
                     count=0, last_fired=0, side=self._side(price, v["level"]), ref=price)
            self.alerts[a["id"]] = a
            self._save(a)
            return a

    def update(self, aid, d, ref=None):
        with self.lock:
            a = self.alerts.get(aid)
            if not a:
                raise KeyError(aid)
            v = self._validate(d, partial=True)
            a.update(v)
            if "active" in d:
                a["active"] = bool(d["active"])
                a["status"] = "active" if a["active"] else "paused"
                if a["active"]:
                    a["expires"] = a["expires"] if (a["expires"] or 0) > time.time() else None
            if "level" in v or d.get("active"):
                a["side"] = self._side(self._price_for(a["symbol"], ref), a["level"])
                a["checked_from"] = time.time()
            self._save(a)
            return a

    def delete(self, aid):
        with self.lock:
            if self.alerts.pop(aid, None) is not None:
                self.store.hdel("fx:alerts", aid)

    def log(self, n=40):
        return self.store.lrange("fx:log", n)

    def _price_for(self, symbol, ref):
        try:
            p = self.get_bid(symbol)
            if p:
                return float(p)
        except Exception:
            pass
        try:
            return float(ref) if ref else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _side(price, level):
        if price is None:
            return 0
        return 1 if price >= level else -1

    # ---------- evaluation ----------
    def on_price(self, symbol, price, now=None):
        now = now or time.time()
        with self.lock:
            for a in list(self.alerts.values()):
                if a["active"] and a["symbol"] == symbol:
                    self._eval(a, price, now)

    def _eval(self, a, price, now):
        if a.get("expires") and now >= a["expires"]:
            a["active"], a["status"] = False, "expired"
            self._save(a)
            self._event(a, None, price, now, kind="expired", notify=False)
            return
        side = self._side(price, a["level"])
        prev = a.get("side", 0)
        if side == prev:
            return
        a["side"] = side
        if prev == 0:                      # first price we have ever seen: just remember the side
            self._save(a)
            return
        crossed = "up" if side > prev else "down"
        if a["dir"] in ("up", "down") and a["dir"] != crossed:
            self._save(a)
            return
        if a["trigger"] == "minute" and now - a.get("last_fired", 0) < 60:
            self._save(a)
            return
        self._fire(a, crossed, price, now)

    def _fire(self, a, crossed, price, now, late=False):
        a["last_fired"] = now
        a["count"] = a.get("count", 0) + 1
        if a["trigger"] == "once":
            a["active"], a["status"] = False, "triggered"
        self._save(a)
        self._event(a, crossed, price, now, late=late)

    def _event(self, a, crossed, price, now, kind="alert", late=False, notify=True):
        sym = a["symbol"]
        if kind == "expired":
            title, body = "%s alert expired" % sym, "Level %s was never crossed." % fmt_price(sym, a["level"])
        else:
            arrow = "↑" if crossed == "up" else "↓"
            title = "%s %s %s" % (sym, arrow, fmt_price(sym, a["level"]))
            body = a.get("message") or "Price crossed %s %s" % ("above" if crossed == "up" else "below", fmt_price(sym, a["level"]))
            body += "  ·  now %s" % fmt_price(sym, price)
            if late:
                body += "  (missed while the bridge was offline)"
        ev = {"id": uuid.uuid4().hex[:10], "alert": a["id"], "symbol": sym, "level": a["level"], "kind": kind,
              "dir": crossed, "price": price, "time": now, "title": title, "body": body, "late": late}
        try:
            self.store.lpush("fx:log", ev, 100)
        except Exception:
            pass
        if notify:
            payload = {"title": title, "body": body, "tag": a["id"], "url": "/?symbol=" + sym}
            threading.Thread(target=self.push_all, args=(payload,), daemon=True).start()

    def catch_up(self, now=None):
        """After downtime: look at 1-minute candles since we were last alive and fire missed crossings."""
        now = now or time.time()
        with self.lock:
            items = [a for a in self.alerts.values() if a["active"]]
        for a in items:
            since = max(a["created"], a.get("checked_from", 0), self.heartbeat_ts or 0)
            if now - since < 20:
                continue
            try:
                rng = self.history_range(a["symbol"], since)
            except Exception:
                rng = None
            if not rng:
                continue
            low, high, last = rng
            with self.lock:
                prev, cur = a.get("side", 0), self._side(last, a["level"])
                touched = low <= a["level"] <= high
                if prev == 0 or not touched:
                    a["side"] = cur
                    self._save(a)
                    continue
                if prev != cur:
                    crossed = "up" if cur > prev else "down"
                    ok = a["dir"] in ("either", crossed)
                else:                     # went through the level and came back: both directions happened
                    crossed, ok = ("up" if prev < 0 else "down"), True
                a["side"] = cur
                if ok:
                    self._fire(a, crossed, last, now, late=True)
                else:
                    self._save(a)

    # ---------- web push ----------
    def vapid(self):
        from py_vapid import Vapid
        from cryptography.hazmat.primitives import serialization
        with self.lock:
            if self._vapid:
                return self._vapid
            rec = self.store.get("fx:vapid")
            if not rec:
                v = Vapid()
                v.generate_keys()
                pub = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
                rec = {"pem": v.private_pem().decode(), "pub": b64url(pub)}
                self.store.set("fx:vapid", rec)
            self._vapid = {"obj": Vapid.from_pem(rec["pem"].encode()), "pub": rec["pub"]}
            return self._vapid

    def public_key(self):
        return self.vapid()["pub"]

    @staticmethod
    def _sub_id(sub):
        return hashlib.sha1(sub["endpoint"].encode()).hexdigest()[:16]

    def add_sub(self, sub, ua=""):
        if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://") \
                or not sub.get("keys", {}).get("p256dh") or not sub["keys"].get("auth"):
            raise ValueError("bad subscription")
        rec = {"id": self._sub_id(sub), "sub": {"endpoint": sub["endpoint"], "keys": sub["keys"]},
               "ua": str(ua)[:100], "added": time.time()}
        with self.lock:
            self.subs[rec["id"]] = rec
        self.store.hset("fx:subs", rec["id"], rec)
        return rec["id"]

    def remove_sub(self, endpoint):
        sid = self._sub_id({"endpoint": endpoint})
        with self.lock:
            self.subs.pop(sid, None)
        self.store.hdel("fx:subs", sid)

    def push_all(self, payload):
        from pywebpush import webpush, WebPushException
        with self.lock:
            subs = list(self.subs.values())
        sent, errors = 0, []
        try:
            vapid = self.vapid()["obj"]
        except Exception as e:
            self.last_push_error = "vapid: %s" % e
            return {"sent": 0, "errors": [self.last_push_error]}
        for rec in subs:
            try:
                try:
                    webpush(rec["sub"], json.dumps(payload), vapid_private_key=vapid,
                            vapid_claims={"sub": "mailto:alerts@fx-chart.invalid"}, ttl=86400,
                            headers={"Urgency": "high"})
                except TypeError:
                    webpush(rec["sub"], json.dumps(payload), vapid_private_key=vapid,
                            vapid_claims={"sub": "mailto:alerts@fx-chart.invalid"}, ttl=86400)
                sent += 1
            except WebPushException as e:
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code in (404, 410):          # subscription is gone (app uninstalled / permission revoked)
                    with self.lock:
                        self.subs.pop(rec["id"], None)
                    try:
                        self.store.hdel("fx:subs", rec["id"])
                    except Exception:
                        pass
                errors.append("%s %s" % (code, str(e)[:120]))
            except Exception as e:
                errors.append(str(e)[:160])
        self.last_push_error = errors[-1] if errors else None
        return {"sent": sent, "errors": errors}
