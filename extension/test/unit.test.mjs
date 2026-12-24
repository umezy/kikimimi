// 拡張の単体テスト（Node だけで動く。ブラウザも jsdom も要らない）。
//   node --test extension/test/unit.test.mjs
// - meet_selectors.js の、ページを読まない道具（会議コード・名前の整え方）
// - background.js（拡張の裏側）を、作り物の chrome と作り物の速記係（127.0.0.1 の空いているポート）で動かす
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { EXTENSION_DIR, startFakeRecorder } from "./servers.mjs";

const read = (f) => fs.readFileSync(path.join(EXTENSION_DIR, f), "utf8");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- meet_selectors.js ----------
function loadSelectors() {
  const ctx = vm.createContext({});
  vm.runInContext(read("meet_selectors.js"), ctx);
  return ctx.KikimimiMeet;
}

test("会議コードを URL の道から取る", () => {
  const M = loadSelectors();
  assert.equal(M.meetingCodeFromPath("/abc-defg-hij"), "abc-defg-hij");
  assert.equal(M.meetingCodeFromPath("/ABC-DEFG-HIJ"), "abc-defg-hij");
  assert.equal(M.meetingCodeFromPath("/abc-defg-hij/"), "abc-defg-hij");
  assert.equal(M.meetingCodeFromPath("/meet/abc-defg-hij"), "abc-defg-hij");
  assert.equal(M.meetingCodeFromPath("/"), null);
  assert.equal(M.meetingCodeFromPath("/landing"), null);
  assert.equal(M.meetingCodeFromPath("/abc-defg-hijk"), null);
});

test("名前を整える（自分の印・画面共有の印・アイコンの文字を外す）", () => {
  const M = loadSelectors();
  assert.equal(M.cleanName("  鈴木   テスト "), "鈴木 テスト");
  assert.equal(M.cleanName("鈴木（あなた）"), "鈴木");
  assert.equal(M.cleanName("Taro (You)"), "Taro");
  assert.equal(M.cleanName("田中 花子（プレゼンテーション）"), "田中 花子");
  assert.equal(M.cleanName("Alice Smith (Presentation)"), "Alice Smith");
  assert.equal(M.cleanName("Alice Smith is presenting"), "Alice Smith");
  assert.equal(M.cleanName("more_vert"), "");
  assert.equal(M.cleanName("メイン画面の 田中 花子 さんの共有画面の固定を解除します"), "");
  assert.equal(M.cleanName("Unpin Alice Smith's presentation from your main screen"), "");
  assert.equal(M.cleanName("画面 固定男"), "画面 固定男");
  assert.equal(M.cleanName("田中 花子 さん（あなたの画面共有）"), "田中 花子");
  assert.equal(M.cleanName("devices"), "");
  assert.equal(M.cleanName("taro"), "taro");
  assert.equal(M.isSelfLabel("あなた"), true);
  assert.equal(M.isSelfLabel("You"), true);
  assert.equal(M.isSelfLabel("Yoko"), false);
});

test("タブの題から会議名を取る", () => {
  const M = loadSelectors();
  assert.equal(M.titleFromDocumentTitle("Meet - 週次定例", "abc-defg-hij"), "週次定例");
  assert.equal(M.titleFromDocumentTitle("Meet – Weekly sync", "abc-defg-hij"), "Weekly sync");
  assert.equal(M.titleFromDocumentTitle("(2) Meet - 週次定例", "abc-defg-hij"), "週次定例");
  assert.equal(M.titleFromDocumentTitle("Google Meet", "abc-defg-hij"), "");
  assert.equal(M.titleFromDocumentTitle("Meet", "abc-defg-hij"), "");
});

// ---------- background.js ----------
async function makeWorker({ excludeTitles = "", retryMs = 200 } = {}) {
  const rec = await startFakeRecorder();
  const listeners = { message: [], removed: [], updated: [], alarm: [] };
  const sync = { excludeTitles };
  const session = {};
  const alarms = new Set();
  const chrome = {
    runtime: { id: "test-ext", onMessage: { addListener: (f) => listeners.message.push(f) } },
    storage: {
      sync: { get: async (d) => ({ ...d, ...sync }), set: async (v) => Object.assign(sync, v) },
      session: { get: async (k) => (k in session ? { [k]: JSON.parse(JSON.stringify(session[k])) } : {}), set: async (v) => Object.assign(session, JSON.parse(JSON.stringify(v))) },
    },
    tabs: {
      onRemoved: { addListener: (f) => listeners.removed.push(f) },
      onUpdated: { addListener: (f) => listeners.updated.push(f) },
    },
    alarms: {
      create: (name) => alarms.add(name),
      clear: async (name) => alarms.delete(name),
      onAlarm: { addListener: (f) => listeners.alarm.push(f) },
    },
  };
  const ctx = vm.createContext({ chrome, fetch, AbortController, setTimeout, clearTimeout, console, URL });
  ctx.importScripts = (f) => {
    vm.runInContext(read(f), ctx);
    ctx.KIKIMIMI_CONFIG = Object.freeze({ ...ctx.KIKIMIMI_CONFIG, RECORDER_BASE: `http://127.0.0.1:${rec.port}`, RETRY_MS: retryMs, FETCH_TIMEOUT_MS: 1000 });
  };
  vm.runInContext(read("background.js"), ctx);
  const send = (msg, tabId = 7) =>
    new Promise((resolve) => {
      // vm の中で作られた物は別の世界の Object なので、JSON で普通の物に直してから比べる
      const keep = listeners.message[0](msg, { id: "test-ext", tab: { id: tabId } }, (r) => resolve(JSON.parse(JSON.stringify(r))));
      assert.equal(keep, true);
    });
  // 裏側の処理は 1 列に並んでいるので、最後に state を聞けば、それまでの処理は終わっている
  const settle = () => send({ kind: "state" });
  return {
    rec,
    send,
    settle,
    sync,
    alarms,
    removeTab: async (tabId) => {
      listeners.removed[0](tabId);
      await settle();
    },
    updateTab: async (tabId, info, tab) => {
      listeners.updated[0](tabId, info, tab);
      await settle();
    },
    fireAlarm: async () => {
      listeners.alarm[0]({ name: "kikimimi-retry" });
      await settle();
    },
  };
}
const START = (extra = {}) => ({
  kind: "start",
  body: { platform: "meet", code: "abc-defg-hij", title: "週次定例", url: "https://meet.google.com/abc-defg-hij", self: "鈴木", participants: ["鈴木", "田中"], t: 1000, ...extra },
});
const EV = (path, extra = {}) => ({ kind: "event", path, body: { code: "abc-defg-hij", t: 2000, ...extra } });
const paths = (rec) => rec.log.map((e) => `${e.method} ${e.path}`);

test("裏側: start → 出来事 → end が、この順で速記係に届く", async () => {
  const w = await makeWorker();
  try {
    assert.deepEqual(await w.send(START()), { excluded: false, started: true });
    await w.send(EV("/api/speakers", { speaking: ["田中"] }));
    // 字幕は送らない（2026-12-21 に外した）。古い content script が送ってきても、裏側で捨てる
    assert.equal((await w.send(EV("/api/captions", { name: "田中", text: "こんにちは" }))).dropped, "bad_path");
    await w.send(EV("/api/participants", { participants: ["鈴木", "田中", "佐藤"] }));
    await w.send(EV("/api/health", { problem: "no_speaker_indicator", detail: "x" }));
    await w.send({ kind: "end", body: { code: "abc-defg-hij", t: 9000 } });
    const after = await w.send(EV("/api/speakers", { speaking: [] }));
    assert.equal(after.dropped, "no_meeting");
    assert.deepEqual(paths(w.rec), [
      "POST /api/meeting/start",
      "POST /api/speakers",
      "POST /api/participants",
      "POST /api/health",
      "POST /api/meeting/end",
    ]);
    const start = w.rec.log[0].body;
    assert.deepEqual(Object.keys(start).sort(), ["code", "participants", "platform", "self", "t", "title", "url"]);
    assert.deepEqual(w.rec.log[4].body, { code: "abc-defg-hij", t: 9000 });
  } finally {
    await w.rec.close();
  }
});

test("裏側: 速記係が止まっていても壊れず、動き出したら start から送り直す", async () => {
  const w = await makeWorker();
  const port = w.rec.port;
  await w.rec.close();
  try {
    const r = await w.send(START());
    assert.deepEqual(r, { excluded: false, started: false });
    assert.equal((await w.send(EV("/api/speakers", { speaking: ["田中"] }))).dropped, "not_started");
    assert.ok(w.alarms.has("kikimimi-retry"), "送り直しの目覚ましを掛ける");
    await w.rec.listen(port);
    await sleep(250);
    const r2 = await w.send(EV("/api/speakers", { speaking: ["田中"] }));
    assert.equal(r2.sent, true);
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start", "POST /api/speakers"]);
    assert.deepEqual(w.rec.log[0].body.participants, ["鈴木", "田中"]);
  } finally {
    await w.rec.close();
  }
});

test("裏側: 速記係が起動し直して会議を忘れたら、start を送り直してから出来事を送り直す", async () => {
  const w = await makeWorker();
  try {
    await w.send(START());
    w.rec.forget();
    await sleep(250);
    const r = await w.send(EV("/api/speakers", { speaking: ["田中"] }));
    assert.equal(r.sent, true);
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start", "POST /api/speakers", "POST /api/meeting/start", "POST /api/speakers"]);
    assert.equal(w.rec.log[3].reply.ok, true);
  } finally {
    await w.rec.close();
  }
});

test("裏側: 繋がらなかったあとで繋がったら /api/status を見て、記録していなければ start を送り直す", async () => {
  const w = await makeWorker();
  const port = w.rec.port;
  try {
    await w.send(START());
    await w.rec.close();
    assert.equal((await w.send(EV("/api/speakers", { speaking: ["田中"] }))).dropped, "recorder_down");
    w.rec.meeting.ended = true; // 止まっているあいだに記録が終わっていた
    w.rec.quiet = true; // 知らない会議の知らせにも {"ok":true} と返す速記係（{"ignored":"no_meeting"} を返さない）
    await w.rec.listen(port);
    await sleep(250);
    await w.send(EV("/api/speakers", { speaking: ["田中"] }));
    // 繋がらなかったときの 1 回は速記係に届いていない
    assert.deepEqual(paths(w.rec).slice(1), ["POST /api/speakers", "GET /api/status", "POST /api/meeting/start", "POST /api/speakers"]);
  } finally {
    await w.rec.close();
  }
});

test("裏側: 記録しない会議（部分一致・全角半角と大文字小文字を区別しない）には何も送らない", async () => {
  const w = await makeWorker({ excludeTitles: "1on1\n面談" });
  try {
    assert.deepEqual(await w.send(START({ title: "鈴木 / 田中 １ＯＮ１" })), { excluded: true });
    assert.equal((await w.send(EV("/api/speakers", { speaking: ["田中"] }))).dropped, "no_meeting");
    await w.send({ kind: "end", body: { code: "abc-defg-hij", t: 9000 } });
    assert.deepEqual(w.rec.log, []);
  } finally {
    await w.rec.close();
  }
});

test("裏側: 途中で会議名が分かり、記録しない会議だったら end を送って止める", async () => {
  const w = await makeWorker({ excludeTitles: "面談" });
  try {
    await w.send(START({ title: "abc-defg-hij" }));
    assert.deepEqual(await w.send({ kind: "title", code: "abc-defg-hij", title: "採用面談" }), { excluded: true });
    assert.equal((await w.send(EV("/api/speakers", { speaking: ["田中"] }))).dropped, "no_meeting");
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start", "POST /api/meeting/end"]);
  } finally {
    await w.rec.close();
  }
});

test("裏側: Meet のタブを閉じた・別のページへ移ったら end を送る", async () => {
  const w = await makeWorker();
  try {
    await w.send(START(), 7);
    await w.updateTab(7, { status: "loading" }, { url: "https://meet.google.com/abc-defg-hij" }); // 同じ会議の読み直し中は終わらせない
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start"]);
    await w.removeTab(7);
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start", "POST /api/meeting/end"]);

    await w.send(START({ code: "xyz-abcd-efg" }), 8);
    await w.updateTab(8, { status: "loading" }, { url: undefined }); // Meet 以外へ移った（URL は読めない）
    assert.deepEqual(w.rec.posts("/api/meeting/end").map((e) => e.body.code), ["abc-defg-hij", "xyz-abcd-efg"]);
  } finally {
    await w.rec.close();
  }
});

test("裏側: end が届かなかったら、目覚ましで送り直す", async () => {
  const w = await makeWorker();
  const port = w.rec.port;
  try {
    await w.send(START());
    await w.rec.close();
    await w.send({ kind: "end", body: { code: "abc-defg-hij", t: 9000 } });
    assert.ok(w.alarms.has("kikimimi-retry"));
    await w.rec.listen(port);
    await w.fireAlarm();
    // 1 回目の end は速記係が止まっていて届かず、目覚ましの送り直しで届く
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start", "POST /api/meeting/end"]);
    assert.deepEqual(w.rec.log[1].body, { code: "abc-defg-hij", t: 9000 });
    assert.equal(w.alarms.has("kikimimi-retry"), false, "送り終えたら目覚ましを外す");
  } finally {
    await w.rec.close();
  }
});

test("裏側: 決まりに無い送り先へは送らない", async () => {
  const w = await makeWorker();
  try {
    await w.send(START());
    assert.equal((await w.send(EV("/api/../../etc"))).dropped, "bad_path");
    assert.equal((await w.send({ kind: "event", path: "/api/meeting/start", body: { code: "abc-defg-hij" } })).dropped, "bad_path");
    assert.deepEqual(paths(w.rec), ["POST /api/meeting/start"]);
  } finally {
    await w.rec.close();
  }
});
