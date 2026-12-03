const { forward } = require("./_bridge");

const ID_RE = /^[a-f0-9]{6,32}$/;

module.exports = async (req, res) => {
  const id = req.query.id ? String(req.query.id) : "";
  if (id && !ID_RE.test(id)) return res.status(400).json({ error: "bad id" });
  const body = typeof req.body === "object" && req.body !== null ? req.body : {};

  if (req.method === "GET") return forward(req, res, "/alerts");
  if (req.method === "POST") return forward(req, res, "/alerts", { body });
  if (req.method === "PATCH" && id) return forward(req, res, `/alerts/${id}`, { body });
  if (req.method === "DELETE" && id) return forward(req, res, `/alerts/${id}`);
  return res.status(405).json({ error: "method not allowed" });
};
