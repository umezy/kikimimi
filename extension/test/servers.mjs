// テスト用の小さなサーバー 2 つ（Node だけで動く。外へは繋がない。127.0.0.1 だけで待つ）。
// - startStatic: 拡張のフォルダを配る。/abc-defg-hij のような会議コードの道には作り物の Meet（test/mock_meet.html）を返す。
// - startFakeRecorder: 速記係の代わり。決まり（docs/recorder-api.md）どおりに返事をし、届いた物を log に残す。
import http from "node:http";
import https from "node:https";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const EXTENSION_DIR = path.resolve(HERE, "..");
const CODE_PATH = /^\/(?:meet\/)?[a-z]{3}-[a-z]{4}-[a-z]{3}$/i;
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8", ".css": "text/css; charset=utf-8" };

export function startStatic({ port = 0, tls = null, root = EXTENSION_DIR, onRequest = null } = {}) {
  const handler = (req, res) => {
    const url = new URL(req.url, "http://x");
    if (onRequest) onRequest(req.method, url.pathname + url.search);
    let rel = CODE_PATH.test(url.pathname) ? "/test/mock_meet.html" : decodeURIComponent(url.pathname);
    if (rel === "/") rel = "/test/mock_meet.html";
    const file = path.resolve(root, "." + rel);
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
      res.writeHead(404, { "Content-Type": "text/plain" });
      return res.end("not found");
    }
    res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream", "Cache-Control": "no-store" });
    if (rel === "/popup.html" && url.searchParams.has("preview")) {
      // ポップアップを拡張の外で見るとき: 作り物の chrome（test/popup_shim.js）を先に読ませる
      const html = fs.readFileSync(file, "utf8").replace('<script src="config.js"></script>', '<script src="/test/popup_shim.js"></script>\n<script src="config.js"></script>');
      return res.end(html);
    }
    fs.createReadStream(file).pipe(res);
  };
  const server = tls ? https.createServer(tls, handler) : http.createServer(handler);
  return new Promise((resolve) => server.listen(port, "127.0.0.1", () => resolve({ server, port: server.address().port })));
}

export function startFakeRecorder({ port = 0 } = {}) {
  const rec = {
    log: [], // { at, method, path, body, reply }
    meeting: null, // { code, ended, folder }
    quiet: false, // true にすると、知らない会議の知らせにも {"ok":true} と返す
    server: null,
    port,
    forget() {
      this.meeting = null; // 速記係が起動し直したのと同じ
    },
    listen(p = this.port) {
      return new Promise((resolve) => {
        this.server = http.createServer((req, res) => handle(this, req, res));
        this.server.listen(p, "127.0.0.1", () => {
          this.port = this.server.address().port;
          resolve(this);
        });
      });
    },
    close() {
      return new Promise((resolve) => {
        if (!this.server) return resolve();
        this.server.closeAllConnections?.();
        this.server.close(() => resolve());
        this.server = null;
      });
    },
    posts(p) {
      return this.log.filter((e) => e.method === "POST" && (!p || e.path === p));
    },
  };
  return rec.listen(port);
}

function handle(rec, req, res) {
  let raw = "";
  req.on("data", (c) => (raw += c));
  req.on("end", () => {
    const p = new URL(req.url, "http://x").pathname;
    let body = null;
    try {
      body = raw ? JSON.parse(raw) : null;
    } catch (e) {
      body = { _bad: raw };
    }
    let reply;
    let status = 200;
    const m = rec.meeting;
    if (req.method === "GET" && p === "/api/status") {
      reply = m ? { recording: !m.ended, folder: m.folder, code: m.code, lines: 0, last_speaker_t: 0 } : { recording: false, folder: "", lines: 0 };
    } else if (req.method === "POST" && p === "/api/meeting/start") {
      if (!m || m.ended || m.code !== body.code) rec.meeting = { code: body.code, ended: false, folder: "test_" + body.code };
      reply = { folder: rec.meeting.folder, recording: true };
    } else if (req.method === "POST" && p === "/api/meeting/end") {
      const ok = !!(m && !m.ended && m.code === body.code);
      if (ok) m.ended = true;
      reply = { ended: ok };
    } else if (req.method === "POST" && ["/api/speakers", "/api/participants", "/api/health"].includes(p)) {
      reply = rec.quiet || (m && !m.ended && m.code === body.code) ? { ok: true } : { ignored: "no_meeting" };
    } else {
      status = 404;
      reply = { error: "not_found" };
    }
    rec.log.push({ at: Date.now(), method: req.method, path: p, body, reply });
    // KIKIMIMI_FORWARD=http://127.0.0.1:8765 のときは、届いた POST を本物の速記係にも送る（速記係との組み合わせの確かめ用）。
    // 拡張への返事は作り物のまま（筋書きの確かめを変えないため）。本物の返事は log の real に残す
    if (process.env.KIKIMIMI_FORWARD && req.method === "POST") {
      const entry = rec.log[rec.log.length - 1];
      fetch(process.env.KIKIMIMI_FORWARD + p, { method: "POST", headers: { "Content-Type": "application/json" }, body: raw || "{}" })
        .then((r2) => r2.json())
        .then((j) => (entry.real = j))
        .catch((e) => (entry.real = { error: String(e) }));
    }
    res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
    res.end(JSON.stringify(reply));
  });
}
