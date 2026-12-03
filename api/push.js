const { forward } = require("./_bridge");

module.exports = async (req, res) => {
  const action = String(req.query.action || "");
  const body = typeof req.body === "object" && req.body !== null ? req.body : {};
  if (action === "key" && req.method === "GET") return forward(req, res, "/push/key");
  if (req.method === "POST" && ["subscribe", "unsubscribe", "test"].includes(action)) {
    return forward(req, res, `/push/${action}`, { body });
  }
  return res.status(400).json({ error: "bad request" });
};
