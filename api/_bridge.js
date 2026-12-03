// Shared helper: forwards a request to the bridge with the shared secret.
// If APP_KEY is set in Vercel, callers must send it in the x-app-key header.
const crypto = require("crypto");

function same(a, b) {
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && crypto.timingSafeEqual(x, y);
}

async function forward(req, res, path, { method, body } = {}) {
  res.setHeader("Cache-Control", "no-store");
  const appKey = process.env.APP_KEY;
  if (appKey && !same(req.headers["x-app-key"] || "", appKey)) {
    return res.status(401).json({ error: "app key required" });
  }
  const bridge = process.env.BRIDGE_URL;
  if (!bridge) return res.status(503).json({ error: "BRIDGE_URL is not set in Vercel, so alerts are unavailable" });
  try {
    const r = await fetch(`${bridge.replace(/\/$/, "")}${path}`, {
      method: method || req.method,
      headers: { "x-bridge-key": process.env.BRIDGE_KEY || "", "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(25000),
    });
    const text = await r.text();
    let json;
    try { json = JSON.parse(text); } catch (_) { json = { error: text.slice(0, 200) || `bridge responded ${r.status}` }; }
    return res.status(r.status).json(json);
  } catch (e) {
    return res.status(502).json({ error: String((e && e.message) || e) });
  }
}

module.exports = { forward };
