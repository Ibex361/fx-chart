// Deterministic simulated candles, used ONLY when BRIDGE_URL is not set,
// so the deployed site shows a working chart before the FXCM bridge exists.
const STEP = { m1: 60, m5: 300, m15: 900, m30: 1800, H1: 3600, H4: 14400, D1: 86400 };

function hash(n) {
  const x = Math.sin(n * 127.1 + 311.7) * 43758.5453;
  return x - Math.floor(x);
}

function basePrice(sym) {
  let h = 0;
  for (const c of sym) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return sym.includes("JPY") ? 100 + (h % 60) : 0.6 + (h % 900) / 1000;
}

function price(sym, t) {
  const b = basePrice(sym);
  const d = t / 86400;
  return b * (1 + 0.004 * Math.sin(d * 2.1) + 0.002 * Math.sin(d * 13.7) + 0.0008 * Math.sin(d * 97.3));
}

function noise(sym, t, step) {
  return (hash(t / step + basePrice(sym)) - 0.5) * basePrice(sym) * 0.0006;
}

function simulate(sym, tf, count) {
  const step = STEP[tf] || 300;
  const now = Math.floor(Date.now() / 1000);
  const last = Math.floor(now / step) * step;
  const out = [];
  for (let i = count - 1; i >= 0; i--) {
    const t = last - i * step;
    const o = price(sym, t) + noise(sym, t, step);
    const c = price(sym, t + step) + noise(sym, t + step, step);
    const b = basePrice(sym);
    const h = Math.max(o, c) + hash(t + 1) * b * 0.0004;
    const l = Math.min(o, c) - hash(t + 2) * b * 0.0004;
    out.push({
      time: t,
      open: +o.toFixed(5),
      high: +h.toFixed(5),
      low: +l.toFixed(5),
      close: +c.toFixed(5),
      volume: Math.floor(100 + hash(t + 3) * 900),
    });
  }
  return out;
}

module.exports = { simulate, STEP };
