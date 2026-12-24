// 拡張の裏側（service worker）。Meet のページ（content.js）から届いたことを、速記係（127.0.0.1:8765）へ送る。
// Meet のページから直接 127.0.0.1 へは送らない（https のページから手元へ送ると Chrome が止めるため）。
// 決まり: docs/recorder-api.md
//
// ここで決めていること
// - 記録しない会議（設定の会議名に部分一致）なら start を送らず、その会議の知らせも送らない。
// - 速記係に繋がらなくても止まらない。失敗は飲み込み、start と end は繋がるまで送り直す。
//   話している人・参加者などは、繋がらないあいだは捨てる（音も録れていないので、あとで送っても使えない）。
// - 速記係が起動し直して会議を忘れたら（{"ignored":"no_meeting"} が返る・/api/status が記録していない）、start を送り直す。
// - Meet のタブが閉じられた・別のページへ移ったら、end を送る（content.js が送れなかったときの予備）。
importScripts("config.js");
const C = globalThis.KIKIMIMI_CONFIG;

const EVENT_PATHS = ["/api/speakers", "/api/participants", "/api/health"];
const ALARM = "kikimimi-retry";
const PENDING_END_GIVE_UP_MS = 10 * 60 * 1000;

// ---------- 状態（service worker は止まることがあるので chrome.storage.session にも置く） ----------
let state = null;
async function load() {
  if (state) return state;
  let got = {};
  try {
    got = await chrome.storage.session.get("kikimimi");
  } catch (e) {
    got = {};
  }
  state = got.kikimimi || { meetings: {}, pendingEnds: [], link: { ok: null, lastOkAt: 0, lastErrAt: 0, lastError: "" } };
  return state;
}
async function save() {
  try {
    await chrome.storage.session.set({ kikimimi: state });
  } catch (e) {
    /* 残せなくても動き続ける */
  }
}

// すべての処理を 1 列に並べる（start より先に speakers が速記係へ届かないように）
let chain = Promise.resolve();
function serial(fn) {
  const p = chain.then(() => fn());
  chain = p.catch(() => {});
  return p;
}

// ---------- 速記係へ送る ----------
let downUntil = 0; // 繋がらなかったあと、この時刻までは出来事を送らない
let cameBack = false; // 繋がらなかったあと、また繋がった
async function request(method, path, body) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), C.FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(C.RECORDER_BASE + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctl.signal,
      cache: "no-store",
    });
    let json = null;
    try {
      json = await res.json();
    } catch (e) {
      json = null;
    }
    markLink(true, res.ok ? "" : `HTTP ${res.status}`);
    return { ok: res.ok, status: res.status, json };
  } catch (e) {
    markLink(false, String((e && e.message) || e));
    return { ok: false, status: 0, json: null };
  } finally {
    clearTimeout(timer);
  }
}
function markLink(ok, error) {
  const link = state.link;
  const now = Date.now();
  if (ok) {
    if (link.ok === false) cameBack = true;
    link.ok = true;
    link.lastOkAt = now;
    downUntil = 0;
  } else {
    link.ok = false;
    link.lastErrAt = now;
    link.lastError = error;
    downUntil = now + C.RETRY_MS;
  }
}

// ---------- 記録しない会議 ----------
const fold = (s) => String(s || "").normalize("NFKC").toLowerCase();
async function isExcluded(title) {
  let text = "";
  try {
    ({ excludeTitles: text } = await chrome.storage.sync.get({ excludeTitles: "" }));
  } catch (e) {
    text = "";
  }
  const t = fold(title);
  if (!t) return false;
  return String(text || "")
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
    .some((p) => t.includes(fold(p)));
}

// ---------- 会議ごとの処理 ----------
async function sendStart(mt) {
  mt.startTried = true;
  mt.lastStartTryAt = Date.now();
  const body = { ...mt.startBody, title: mt.title, participants: mt.participants };
  const r = await request("POST", "/api/meeting/start", body);
  mt.started = r.ok;
  if (r.ok) cameBack = false; // いま start が届いたので、速記係が会議を忘れていないかを確かめる必要は無い
  if (r.ok && r.json && r.json.folder) mt.folder = r.json.folder;
  if (!r.ok) ensureAlarm();
  return mt.started;
}

async function finishMeeting(mt, t) {
  if (mt.ended) return;
  mt.ended = true;
  // start を一度でも送ろうとしたなら end も送る（start の返事だけが届かなかったこともあるため）
  if (mt.startTried && !mt.excluded) {
    const body = { code: mt.code, t };
    const r = await request("POST", "/api/meeting/end", body);
    if (!r.ok) {
      state.pendingEnds.push({ body, since: Date.now() });
      ensureAlarm();
    }
  }
  delete state.meetings[mt.code];
}

async function onStart(body, tabId) {
  const code = body && body.code;
  if (!code) return { error: "no_code" };
  const prev = state.meetings[code];
  if (prev && !prev.ended && prev.tabId !== tabId && prev.started) {
    // 同じ会議を別のタブでも開いた → 先のタブの記録をそのまま使う
    return { excluded: prev.excluded, started: true, duplicate: true };
  }
  const mt = {
    code,
    tabId,
    title: body.title || "",
    startBody: body,
    participants: body.participants || [],
    excluded: false,
    startTried: false,
    started: false,
    ended: false,
    folder: "",
    lastStartTryAt: 0,
  };
  state.meetings[code] = mt;
  if (await isExcluded(mt.title)) {
    mt.excluded = true;
    return { excluded: true };
  }
  await sendStart(mt);
  return { excluded: false, started: mt.started };
}

async function onTitle(code, title) {
  const mt = state.meetings[code];
  if (!mt || mt.ended) return { excluded: false };
  mt.title = title || mt.title;
  if (!mt.excluded && (await isExcluded(mt.title))) {
    // 始めたあとで記録しない会議だと分かった → すぐ止める
    if (mt.startTried) {
      const body = { code, t: Date.now() };
      const r = await request("POST", "/api/meeting/end", body);
      if (!r.ok) {
        state.pendingEnds.push({ body, since: Date.now() });
        ensureAlarm();
      }
    }
    mt.excluded = true;
    mt.started = false;
  }
  return { excluded: mt.excluded };
}

async function onEvent(path, body) {
  if (!EVENT_PATHS.includes(path) || !body) return { dropped: "bad_path" };
  const mt = state.meetings[body.code];
  if (!mt || mt.excluded || mt.ended) return { dropped: "no_meeting" };
  if (path === "/api/participants" && Array.isArray(body.participants)) mt.participants = body.participants;
  const now = Date.now();
  if (!mt.started) {
    if (now - mt.lastStartTryAt < C.RETRY_MS) return { dropped: "not_started" };
    if (!(await sendStart(mt))) return { dropped: "not_started" };
  } else if (now < downUntil) {
    return { dropped: "recorder_down" };
  }
  const r = await request("POST", path, body);
  if (!r.ok) return { dropped: "recorder_down" };
  let forgot = !!(r.json && r.json.ignored === "no_meeting");
  if (!forgot && cameBack) {
    // 繋がらなかったあとで繋がった → 速記係が起動し直していないか確かめる
    cameBack = false;
    const s = await request("GET", "/api/status");
    if (s.ok && s.json && (s.json.recording !== true || (s.json.code && s.json.code !== mt.code))) forgot = true;
  }
  if (forgot && Date.now() - mt.lastStartTryAt >= C.RETRY_MS) {
    // 速記係がこの会議を知らない → start を送り直し、この知らせももう一度送る
    if (await sendStart(mt)) await request("POST", path, body);
  }
  return { sent: true };
}

async function onEnd(body) {
  const mt = body && state.meetings[body.code];
  if (!mt) return { ignored: true };
  await finishMeeting(mt, body.t || Date.now());
  return { ended: true };
}

// 送れなかった start・end を送り直す
async function retryPending() {
  const now = Date.now();
  for (const mt of Object.values(state.meetings)) {
    if (!mt.ended && !mt.excluded && !mt.started && now - mt.lastStartTryAt >= C.RETRY_MS) await sendStart(mt);
  }
  const keep = [];
  for (const pe of state.pendingEnds) {
    if (now - pe.since > PENDING_END_GIVE_UP_MS) continue;
    const r = await request("POST", "/api/meeting/end", pe.body);
    if (!r.ok) keep.push(pe);
  }
  state.pendingEnds = keep;
  const waiting = keep.length > 0 || Object.values(state.meetings).some((mt) => !mt.ended && !mt.excluded && !mt.started);
  if (!waiting) {
    try {
      await chrome.alarms.clear(ALARM);
    } catch (e) {
      /* なくてもよい */
    }
  }
}
function ensureAlarm() {
  try {
    chrome.alarms.create(ALARM, { periodInMinutes: 0.5 });
  } catch (e) {
    /* 予備の仕組みなので、作れなくても止まらない */
  }
}

// ---------- タブが閉じられた・別のページへ移った ----------
const CODE_RE = /^https:\/\/meet\.google\.com\/(?:meet\/)?([a-z]{3}-[a-z]{4}-[a-z]{3})(?:[/?#]|$)/i;
function codeFromUrl(url) {
  const m = CODE_RE.exec(url || "");
  return m ? m[1].toLowerCase() : null;
}
async function endMeetingsInTab(tabId, keepCode) {
  for (const mt of Object.values(state.meetings)) {
    if (mt.tabId === tabId && !mt.ended && mt.code !== keepCode) await finishMeeting(mt, Date.now());
  }
}

// ---------- 受け口 ----------
async function handle(msg, tabId) {
  await load();
  let res;
  switch (msg.kind) {
    case "start":
      res = await onStart(msg.body, tabId);
      break;
    case "title":
      res = await onTitle(msg.code, msg.title);
      break;
    case "event":
      res = await onEvent(msg.path, msg.body);
      break;
    case "end":
      res = await onEnd(msg.body);
      break;
    case "heartbeat": {
      const mt = state.meetings[msg.code];
      if (mt && tabId != null) mt.tabId = tabId;
      await retryPending();
      res = { ok: true, started: !!(mt && mt.started), excluded: !!(mt && mt.excluded) };
      break;
    }
    case "state":
      res = { link: state.link, meetings: state.meetings, pendingEnds: state.pendingEnds.length };
      break;
    default:
      res = { error: "unknown_kind" };
  }
  await save();
  return res;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== "object" || !msg.kind) return false;
  if (sender && sender.id && sender.id !== chrome.runtime.id) return false;
  const tabId = sender && sender.tab ? sender.tab.id : null;
  serial(() => handle(msg, tabId)).then(
    (r) => sendResponse(r || {}),
    (e) => sendResponse({ error: String(e) })
  );
  return true; // 返事は非同期
});

chrome.tabs.onRemoved.addListener((tabId) => {
  serial(async () => {
    await load();
    await endMeetingsInTab(tabId, null);
    await save();
  });
});

chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  if (!info.url && info.status !== "loading") return;
  serial(async () => {
    await load();
    if (!Object.values(state.meetings).some((mt) => mt.tabId === tabId)) return;
    // Meet 以外のページの URL は読めない（権限が無い）ので、読めなければ Meet を離れたとみなす
    const url = info.url || (tab && tab.url) || "";
    await endMeetingsInTab(tabId, codeFromUrl(url));
    await save();
  });
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== ALARM) return;
  serial(async () => {
    await load();
    await retryPending();
    await save();
  });
});
