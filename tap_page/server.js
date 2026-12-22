// Test page server for the iPad: serves index.html, keeps the Mac's clock for the page to sync to,
// lets the Mac-side scripts switch what the page shows, and logs every touch the page reports.
//
//   node tap_page/server.js [port] [events.jsonl]
//
// Homebrew's node is already allowed through this Mac's firewall, so the iPad can reach it
// without a permission dialog. Open http://<this Mac's LAN address>:<port>/ in Safari on the iPad.
//
// Endpoints:
//   GET  /         the page
//   GET  /time     {"t": Mac time in ms since 1970, sub-millisecond}
//   GET  /state    what the page should show, e.g. {"mode": "markers"}
//   POST /state    set it (JSON body); the page polls every 250 ms
//   POST /ev       {"events": [...]} from the page; each line written with the Mac's receive time
//   GET  /health   "ok"

const http = require("http");
const fs = require("fs");
const path = require("path");

const port = Number(process.argv[2] || 8765);
const logPath = process.argv[3] || path.join(__dirname, "..", "runs", "tap_events.jsonl");
fs.mkdirSync(path.dirname(logPath), { recursive: true });
const log = fs.createWriteStream(logPath, { flags: "a" });
const page = path.join(__dirname, "index.html");
// The Mac's wall clock, the same one Python's time.time() reads. (Until 21 Dec 18:40 this was
// performance.timeOrigin + performance.now(): fixed at start-up plus a monotonic count, which had
// drifted 220 ms from the wall clock after 7 hours.)
const now = () => Date.now();

let state = { mode: "markers", seq: 0 };

function body(req) {
  return new Promise((resolve) => {
    let data = "";
    req.on("data", (c) => (data += c));
    req.on("end", () => {
      try { resolve(JSON.parse(data || "{}")); } catch { resolve({}); }
    });
  });
}

function send(res, code, obj, type = "application/json") {
  res.writeHead(code, {
    "Content-Type": type,
    "Cache-Control": "no-store",
    "Access-Control-Allow-Origin": "*",
  });
  res.end(typeof obj === "string" || Buffer.isBuffer(obj) ? obj : JSON.stringify(obj));
}

http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  if (req.method === "GET" && url.pathname === "/") return send(res, 200, fs.readFileSync(page), "text/html; charset=utf-8");
  if (url.pathname === "/time") return send(res, 200, { t: now() });
  if (url.pathname === "/health") return send(res, 200, "ok", "text/plain");
  if (url.pathname === "/state" && req.method === "GET") return send(res, 200, state);
  if (url.pathname === "/state" && req.method === "POST") {
    state = { ...(await body(req)), seq: state.seq + 1 };
    return send(res, 200, state);
  }
  if (url.pathname === "/ev" && req.method === "POST") {
    const recv = now();
    const b = await body(req);
    for (const e of b.events || []) log.write(JSON.stringify({ recv, ...e }) + "\n");
    return send(res, 200, { ok: true, n: (b.events || []).length });
  }
  send(res, 404, { error: "not found" });
}).listen(port, "0.0.0.0", () => console.log(`tap page on port ${port}, events -> ${logPath}`));
