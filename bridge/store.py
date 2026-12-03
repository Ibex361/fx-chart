"""Tiny key/value store.

Uses Upstash Redis (free, REST) when UPSTASH_REDIS_REST_URL / _TOKEN are set, so alerts and
push subscriptions survive Render restarts. Falls back to a local file (lost on redeploy).
"""
import json
import os
import threading
import urllib.request


class Store:
    def __init__(self):
        self.url = os.environ.get("UPSTASH_REDIS_REST_URL", "").rstrip("/")
        self.token = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
        self.persistent = bool(self.url and self.token)
        self._lock = threading.Lock()
        self._path = os.environ.get("STORE_FILE", "/tmp/fx_store.json")
        self._d = {"h": {}, "l": {}, "k": {}}
        if not self.persistent:
            try:
                with open(self._path) as f:
                    self._d.update(json.load(f))
            except Exception:
                pass

    # ---- redis REST ----
    def _cmd(self, *args):
        req = urllib.request.Request(
            self.url,
            data=json.dumps([str(a) for a in args]).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())["result"]

    def _flush(self):
        tmp = self._path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._d, f)
        os.replace(tmp, self._path)

    # ---- hashes ----
    def hgetall(self, name):
        if self.persistent:
            flat = self._cmd("HGETALL", name) or []
            return {flat[i]: json.loads(flat[i + 1]) for i in range(0, len(flat), 2)}
        with self._lock:
            return json.loads(json.dumps(self._d["h"].get(name, {})))

    def hset(self, name, field, obj):
        if self.persistent:
            self._cmd("HSET", name, field, json.dumps(obj))
            return
        with self._lock:
            self._d["h"].setdefault(name, {})[field] = obj
            self._flush()

    def hdel(self, name, field):
        if self.persistent:
            self._cmd("HDEL", name, field)
            return
        with self._lock:
            self._d["h"].get(name, {}).pop(field, None)
            self._flush()

    # ---- capped list (newest first) ----
    def lpush(self, name, obj, keep=100):
        if self.persistent:
            self._cmd("LPUSH", name, json.dumps(obj))
            self._cmd("LTRIM", name, 0, keep - 1)
            return
        with self._lock:
            lst = self._d["l"].setdefault(name, [])
            lst.insert(0, obj)
            del lst[keep:]
            self._flush()

    def lrange(self, name, n=50):
        if self.persistent:
            return [json.loads(x) for x in (self._cmd("LRANGE", name, 0, n - 1) or [])]
        with self._lock:
            return json.loads(json.dumps(self._d["l"].get(name, [])[:n]))

    # ---- single values ----
    def get(self, key):
        if self.persistent:
            v = self._cmd("GET", key)
            return json.loads(v) if v else None
        with self._lock:
            return self._d["k"].get(key)

    def set(self, key, obj):
        if self.persistent:
            self._cmd("SET", key, json.dumps(obj))
            return
        with self._lock:
            self._d["k"][key] = obj
            self._flush()
