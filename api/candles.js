const { simulate, STEP } = require("./_sim");

const SYMBOL_RE = /^[A-Z0-9]{2,6}\/[A-Z0-9]{2,6}$/;

module.exports = async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  const symbol = String(req.query.symbol || "EUR/USD").toUpperCase();
  const tf = String(req.query.tf || "m5");
  const count = Math.min(2000, Math.max(1, parseInt(req.query.count, 10) || 500));

  if (!SYMBOL_RE.test(symbol)) return res.status(400).json({ error: "bad symbol" });
  if (!STEP[tf]) return res.status(400).json({ error: "bad timeframe" });

  const bridge = process.env.BRIDGE_URL;
  if (!bridge) {
    return res.status(200).json({ source: "simulated", candles: simulate(symbol, tf, count) });
  }

  try {
    const url = `${bridge.replace(/\/$/, "")}/candles?symbol=${encodeURIComponent(symbol)}&tf=${tf}&count=${count}`;
    const r = await fetch(url, {
      headers: { "x-bridge-key": process.env.BRIDGE_KEY || "" },
      signal: AbortSignal.timeout(25000),
    });
    if (!r.ok) {
      const body = await r.text().catch(() => "");
      throw new Error(`bridge responded ${r.status} ${body.slice(0, 200)}`);
    }
    const j = await r.json();
    return res.status(200).json({ source: "fxcm", candles: j.candles });
  } catch (e) {
    return res.status(502).json({ error: String((e && e.message) || e) });
  }
};
