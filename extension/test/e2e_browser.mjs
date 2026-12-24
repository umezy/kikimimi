// 本物のブラウザ（Edge か Chrome。画面を出さない headless）に、この拡張をそのまま読み込ませて確かめる。
//   node extension/test/e2e_browser.mjs [筋書きの名前 …]
// - meet.google.com を、この PC の中の作り物の Meet（test/mock_meet.html）へ向ける（--host-resolver-rules）。
//   ほかの名前はすべて引けないようにするので、外へは繋がらない。
// - 速記係の代わり（test/servers.mjs）を、空いているポートで動かす。拡張は一時フォルダに写し、送り先をそのポートへ書き換える
//   （本物の速記係が 8765 で動いていても、そちらには何も送らない）。
// - ブラウザは一時フォルダの使い捨てのプロファイルで起動し、終わったら消す。ふだんのブラウザの設定には触らない。
// 要る物: openssl（自己署名の証明書を作る）と、Edge か Chrome。ブラウザの場所は KIKIMIMI_BROWSER で指定できる。
// 分岐した Chrome（137 以降）は --load-extension を受け付けないことがあるので、Edge を先に探す。
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { EXTENSION_DIR, startStatic, startFakeRecorder } from "./servers.mjs";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FAST = JSON.parse(fs.readFileSync(path.join(EXTENSION_DIR, "test", "fast_config.json"), "utf8"));
delete FAST._;

// ---------- 道具 ----------
function findBrowser() {
  if (process.env.KIKIMIMI_BROWSER) return process.env.KIKIMIMI_BROWSER;
  if (process.platform === "win32") {
    for (const exe of ["msedge.exe", "chrome.exe"]) {
      for (const hive of ["HKLM", "HKCU"]) {
        try {
          const out = execFileSync("reg", ["query", `${hive}\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\${exe}`, "/ve"], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
          const m = /REG_SZ\s+(.+)$/m.exec(out);
          if (m && fs.existsSync(m[1].trim())) return m[1].trim();
        } catch (e) {
          /* 次を探す */
        }
      }
    }
    return null;
  }
  for (const name of ["microsoft-edge", "google-chrome", "chromium", "chromium-browser"]) {
    try {
      return execFileSync("which", [name], { encoding: "utf8" }).trim();
    } catch (e) {
      /* 次を探す */
    }
  }
  return null;
}

function makeCert(dir) {
  const key = path.join(dir, "key.pem");
  const cert = path.join(dir, "cert.pem");
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=meet.google.com", "-addext", "subjectAltName=DNS:meet.google.com"], { stdio: "ignore" });
  return { key: fs.readFileSync(key), cert: fs.readFileSync(cert) };
}

// 拡張を一時フォルダへ写し、速記係の送り先と待ち時間を確かめ用に書き換える
function copyExtension(dir, recorderPort, extra) {
  const out = path.join(dir, "ext");
  fs.mkdirSync(out, { recursive: true });
  for (const f of fs.readdirSync(EXTENSION_DIR)) {
    const src = path.join(EXTENSION_DIR, f);
    if (fs.statSync(src).isFile()) fs.copyFileSync(src, path.join(out, f));
  }
  const base = `http://127.0.0.1:${recorderPort}`;
  const manifest = JSON.parse(fs.readFileSync(path.join(out, "manifest.json"), "utf8"));
  manifest.host_permissions = manifest.host_permissions.map((h) => (h.startsWith("http://127.0.0.1:") ? `${base}/*` : h));
  fs.writeFileSync(path.join(out, "manifest.json"), JSON.stringify(manifest, null, 2));
  const override = { ...FAST, ...extra, RECORDER_BASE: base };
  fs.appendFileSync(path.join(out, "config.js"), `\n// 確かめ用の上書き（e2e_browser.mjs）\nglobalThis.KIKIMIMI_CONFIG = Object.freeze({ ...globalThis.KIKIMIMI_CONFIG, ...${JSON.stringify(override)} });\n`);
  return out;
}

function killTree(child) {
  if (!child || child.exitCode != null) return;
  if (process.platform === "win32") {
    try {
      execFileSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { stdio: "ignore" });
    } catch (e) {
      /* もう終わっている */
    }
  } else child.kill("SIGKILL");
}

async function rmrf(p) {
  for (let i = 0; i < 10; i++) {
    try {
      fs.rmSync(p, { recursive: true, force: true });
      return;
    } catch (e) {
      await sleep(500);
    }
  }
}

// ---------- 1 回分 ----------
async function runOnce(browser, name, { variant = "ja", recorderLateMs = 0, forgetAtMs = 0, extraConfig = {}, query = "" } = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "kikimimi-e2e-"));
  const pageHits = [];
  const tls = makeCert(dir);
  const site = await startStatic({ tls, onRequest: (m, u) => pageHits.push(u) });
  const rec = await startFakeRecorder();
  const recPort = rec.port;
  if (recorderLateMs) await rec.close();
  const ext = copyExtension(dir, recPort, extraConfig);
  const url = `https://meet.google.com/abc-defg-hij?scenario=auto&variant=${variant}${query}`;
  const args = [
    "--headless=new",
    `--user-data-dir=${path.join(dir, "profile")}`,
    `--load-extension=${ext}`,
    `--disable-extensions-except=${ext}`,
    `--host-resolver-rules=MAP meet.google.com 127.0.0.1:${site.port}, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost`,
    "--ignore-certificate-errors",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-sync",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-features=DisableLoadExtensionCommandLineSwitch",
    "--window-size=1280,900",
    url,
  ];
  const t0 = Date.now();
  const child = spawn(browser, args, { stdio: "ignore" });
  let forgot = false;
  let reopened = !recorderLateMs;
  try {
    while (Date.now() - t0 < 45000) {
      await sleep(200);
      const el = Date.now() - t0;
      if (!reopened && el >= recorderLateMs) {
        await rec.listen(recPort);
        reopened = true;
      }
      if (forgetAtMs && !forgot && el >= forgetAtMs) {
        rec.forget();
        forgot = true;
      }
      if (rec.posts("/api/meeting/end").length) {
        await sleep(500);
        break;
      }
    }
  } finally {
    killTree(child);
    await rec.close();
    site.server.close();
    await rmrf(dir);
  }
  return { name, variant, t0, log: rec.log, pageHits };
}

// ---------- 確かめ ----------
function checker(result) {
  const fails = [];
  const ok = (cond, what) => {
    if (!cond) fails.push(what);
  };
  const posts = (p) => result.log.filter((e) => e.method === "POST" && e.path === p);
  return { fails, ok, posts };
}
const has = (arr, v) => arr.includes(v);

function checkCommon(r, c, { selfName = "鈴木 テスト", title = "kikimimi テスト会議", selfKnownAtStart = true, skipEarly = false, marks = true } = {}) {
  const { ok, posts } = c;
  ok(r.pageHits.some((u) => u.startsWith("/abc-defg-hij")), "作り物の Meet のページが開かれた");
  const starts = posts("/api/meeting/start");
  ok(starts.length >= 1, "start が届いた");
  const s = starts[0] && starts[0].body;
  if (s) {
    ok(s.platform === "meet" && s.code === "abc-defg-hij", "start の platform と code");
    ok(s.url === "https://meet.google.com/abc-defg-hij", `start の url（${s.url}）`);
    ok(s.title === title, `start の会議名（${s.title}）`);
    ok(s.self === (selfKnownAtStart ? selfName : ""), `start の self（${s.self}）`);
    ok(has(s.participants, "田中 花子") && has(s.participants, "Alice Smith"), `start の参加者（${s.participants}）`);
    ok(typeof s.t === "number", "start の t");
  }
  const sp = posts("/api/speakers").map((e) => e.body.speaking.join("+"));
  if (marks) {
    // skipEarly: 速記係が遅れて動き出す筋書きでは、最初の 5 秒の出来事は届かない（捨てる決まり）ので確かめない
    if (!skipEarly) ok(sp.filter((x) => x === "田中 花子").length >= 2, `田中が話している間に 2 秒おきに送り直した（${sp.join(" / ")}）`);
    ok(has(sp, "Alice Smith"), "Alice が話している");
    ok(has(sp, ""), "誰も話していない（[]）も送った");
  }
  const parts = posts("/api/participants").map((e) => e.body.participants);
  ok(parts.some((p) => has(p, "佐藤 次郎")), "参加者が増えたのを送った");
  const health = posts("/api/health").map((e) => e.body.problem);
  if (marks) ok(!has(health, "no_speaker_indicator"), `印が読めているときは no_speaker_indicator を送らない（${health.join(", ")}）`);
  const ends = posts("/api/meeting/end");
  ok(ends.length === 1 && ends[0].body.code === "abc-defg-hij" && typeof ends[0].body.t === "number", "end が 1 回届いた");
  const firstStart = r.log.findIndex((e) => e.path === "/api/meeting/start");
  const firstEvent = r.log.findIndex((e) => ["/api/speakers", "/api/participants", "/api/health"].includes(e.path));
  ok(firstEvent === -1 || (firstStart !== -1 && firstStart < firstEvent), "start より先に出来事が届いていない");
  const known = new Set(["/api/meeting/start", "/api/meeting/end", "/api/speakers", "/api/participants", "/api/health", "/api/status"]);
  ok(r.log.every((e) => known.has(e.path)), "決まりに無い送り先（字幕など）へは送っていない");
}

const SCENARIOS = {
  ja: async (b) => {
    const r = await runOnce(b, "ja（日本語の表示。主な手がかり）", { variant: "ja" });
    const c = checker(r);
    checkCommon(r, c);
    const sp = c.posts("/api/speakers").map((e) => e.body.speaking.join("+"));
    c.ok(sp.includes("鈴木 テスト"), "自分が話しているのも、自分の表示名で送る（速記係が self で外す）");
    return [r, c];
  },
  en: async (b) => {
    const r = await runOnce(b, "en（英語の表示）", { variant: "en" });
    const c = checker(r);
    checkCommon(r, c);
    return [r, c];
  },
  bare: async (b) => {
    const r = await runOnce(b, "bare（aria-label・class 名なし。予備の探し方だけ）", { variant: "bare" });
    const c = checker(r);
    checkCommon(r, c, { selfKnownAtStart: false });
    const health = c.posts("/api/health").map((e) => e.body.problem);
    c.ok(health.includes("no_self_name"), "自分の名前が読めないことを no_self_name で知らせた");
    const parts = c.posts("/api/participants").map((e) => e.body.participants);
    c.ok(parts.some((p) => p.includes("鈴木 テスト")), "参加者の一覧を開いたら、（あなた）の行から自分の名前を読めた");
    return [r, c];
  },
  pinned: async (b) => {
    const r = await runOnce(b, "pinned（Alice の枠がいつも縁取られている。bare と同じ手がかり）", { variant: "bare", query: "&pinned=1" });
    const c = checker(r);
    checkCommon(r, c, { selfKnownAtStart: false });
    // 筋書きの時刻に直す（通話に入ったのは筋書きの 0.5 秒）
    const start = c.posts("/api/meeting/start")[0];
    const at = (e) => e.body.t - (start ? start.body.t : 0) + 500;
    const sp = c.posts("/api/speakers").map((e) => [at(e), e.body.speaking]);
    // 通話に入ってから STUCK_LIT_MS（確かめ用は 2 秒）光り続けた Alice の枠は、飾りとみなして外す
    const tanakaLate = sp.filter(([t]) => t >= 4000 && t < 5400);
    c.ok(tanakaLate.length && tanakaLate.every(([, s]) => s.includes("田中 花子") && !s.includes("Alice Smith")), `田中が話している後半には、光り続けている Alice を外した（${JSON.stringify(sp.slice(0, 5))}）`);
    // 光り続けている枠の人は、本当に話していても見分けられない（字幕を使わないので、ここは割り切る）
    c.ok(sp.filter(([t]) => t >= 4500 && t < 9000).every(([, s]) => !s.includes("Alice Smith")), "光り続けている間は Alice を送らない");
    return [r, c];
  },
  nomark: async (b) => {
    const r = await runOnce(b, "nomark（枠に「話している」印が出ない）", { variant: "ja", query: "&marks=0" });
    const c = checker(r);
    checkCommon(r, c, { marks: false });
    const named = c.posts("/api/speakers").filter((e) => e.body.speaking.length);
    c.ok(named.length === 0, `印が読めないときは、話している人の名前を送らない（${named.length} 件送った）`);
    const health = c.posts("/api/health").map((e) => e.body.problem);
    c.ok(health.includes("no_speaker_indicator"), `枠が 2 つ以上あるのに印が読めないことを知らせた（${health.join(", ")}）`);
    return [r, c];
  },
  late: async (b) => {
    const r = await runOnce(b, "late（速記係が 5 秒遅れて動き出す）", { variant: "ja", recorderLateMs: 5000 });
    const c = checker(r);
    checkCommon(r, c, { skipEarly: true });
    const s = c.posts("/api/meeting/start")[0];
    c.ok(s && s.at - r.t0 >= 5000, "速記係が動き出してから start が届いた");
    c.ok(s && s.body.t < s.at - 2000, "start の t は通話に入った時刻のまま（送れた時刻ではない）");
    return [r, c];
  },
  forget: async (b) => {
    const r = await runOnce(b, "forget（速記係が途中で起動し直し、会議を忘れる）", { variant: "ja", forgetAtMs: 9000 });
    const c = checker(r);
    checkCommon(r, c);
    const starts = c.posts("/api/meeting/start");
    c.ok(starts.length === 2, `会議を忘れられたら start を送り直した（${starts.length} 回）`);
    c.ok(r.log.some((e) => e.reply && e.reply.ignored === "no_meeting"), "速記係が {\"ignored\":\"no_meeting\"} を返した");
    return [r, c];
  },
};

// ---------- 実行 ----------
const browser = findBrowser();
if (!browser) {
  console.log("Edge も Chrome も見つからないので飛ばす（KIKIMIMI_BROWSER で場所を指定できる）");
  process.exit(0);
}
try {
  execFileSync("openssl", ["version"], { stdio: "ignore" });
} catch (e) {
  console.log("openssl が見つからないので飛ばす");
  process.exit(0);
}
const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(SCENARIOS);
let failed = 0;
for (const n of names) {
  const [r, c] = await SCENARIOS[n](browser);
  const sent = r.log.filter((e) => e.method === "POST").map((e) => e.path.replace("/api/", "")).join(", ");
  if (c.fails.length) {
    failed++;
    console.log(`NG  ${r.name}`);
    for (const f of c.fails) console.log(`    - ${f}`);
    console.log(`    届いた順: ${sent || "（何も届いていない）"}`);
  } else {
    console.log(`OK  ${r.name}（速記係に届いた知らせ ${r.log.length} 件）`);
  }
  if (process.env.KIKIMIMI_E2E_DUMP) console.log(JSON.stringify(r.log.map((e) => ({ ms: e.at - r.t0, path: e.path, body: e.body, reply: e.reply })), null, 1));
}
process.exit(failed ? 1 : 0);
