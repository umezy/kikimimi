// ポップアップ: 速記係に繋がっているか、いま記録しているか（GET /api/status）と、このタブの Meet の様子を出す。
(function () {
  "use strict";
  const C = globalThis.KIKIMIMI_CONFIG;
  const $ = (id) => document.getElementById(id);

  function el(tag, attrs, text) {
    const e = document.createElement(tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    return e;
  }
  function badge(cls, text) {
    return el("span", { class: "badge " + cls }, text);
  }
  function rows(dl, pairs) {
    dl.replaceChildren();
    for (const [k, v] of pairs) {
      if (v == null || v === "") continue;
      dl.append(el("dt", null, k), el("dd", null, String(v)));
    }
  }
  function clock(t) {
    if (!t) return "";
    const d = new Date(t);
    const sec = Math.round((Date.now() - t) / 1000);
    return `${d.toLocaleTimeString("ja-JP")}（${sec} 秒前）`;
  }

  async function fetchStatus() {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 2000);
    try {
      const r = await fetch(C.RECORDER_BASE + "/api/status", { signal: ctl.signal, cache: "no-store" });
      let json = null;
      try {
        json = await r.json();
      } catch (e) {
        json = null;
      }
      return { reachable: true, ok: r.ok, status: r.status, json };
    } catch (e) {
      return { reachable: false };
    } finally {
      clearTimeout(timer);
    }
  }

  async function workerState() {
    try {
      return await chrome.runtime.sendMessage({ kind: "state" });
    } catch (e) {
      return null;
    }
  }

  async function tabDiag() {
    let tab = null;
    try {
      [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    } catch (e) {
      tab = null;
    }
    if (!tab || !tab.url || !/^https:\/\/meet\.google\.com\//.test(tab.url)) return { meet: false };
    try {
      const d = await chrome.tabs.sendMessage(tab.id, { kind: "diag" });
      return { meet: true, diag: d };
    } catch (e) {
      return { meet: true, diag: null };
    }
  }

  function renderRecorder(st, ws) {
    const link = $("link");
    link.replaceChildren();
    if (!st.reachable) {
      link.append(badge("ng", "繋がっていない"));
      link.append(el("div", { class: "note" }, "速記係のプログラムが動いているか確かめてください。動いていなくても Meet はそのまま使えます（記録されないだけ）。"));
      rows($("recording"), []);
      return;
    }
    if (!st.ok || !st.json) {
      link.append(badge("mid", `繋がっている（状態が読めない: HTTP ${st.status}）`));
      rows($("recording"), []);
      return;
    }
    link.append(badge("ok", "繋がっている"));
    const j = st.json;
    const pend = ws && ws.pendingEnds ? `${ws.pendingEnds} 件（繋がったら送り直す）` : "";
    rows($("recording"), [
      ["いまの記録", j.recording ? "記録している" : "記録していない"],
      ["会議", j.recording ? [j.title, j.code].filter(Boolean).join(" / ") : ""],
      ["フォルダ", j.recording ? j.folder : ""],
      ["発言の行数", j.recording && j.lines != null ? j.lines : ""],
      ["最後に名前が届いた", j.recording ? clock(j.last_speaker_t) || "まだ" : ""],
      ["送れていない終わり", pend],
    ]);
  }

  const STATE_TEXT = {
    idle: ["off", "通話の外"],
    joining: ["mid", "通話に入るところ（会議名を待っている）"],
    in_call: ["ok", "通話中"],
    excluded: ["off", "記録しない会議（設定の会議名に一致）"],
  };

  function renderTab(t, ws) {
    const box = $("tab");
    box.replaceChildren();
    if (!t.meet) {
      box.textContent = "Google Meet のタブではありません。";
      rows($("tabInfo"), []);
      $("hooks").replaceChildren();
      return;
    }
    if (!t.diag) {
      box.textContent = "このタブでは拡張が動いていません。拡張を入れる前に開いたページなら、ページを読み込み直してください。";
      rows($("tabInfo"), []);
      return;
    }
    const d = t.diag;
    const [cls, text] = STATE_TEXT[d.state] || ["off", d.state];
    box.append(badge(cls, text));
    const mt = ws && ws.meetings && d.code ? ws.meetings[d.code] : null;
    let delivered = "";
    if (d.state === "in_call") delivered = mt && mt.started ? "届いた" : "まだ届いていない（繋がったら送り直す）";
    const speaking = d.state === "in_call" ? (d.speaking.length ? d.speaking.join("、") : "（いない）") : "";
    rows($("tabInfo"), [
      ["会議コード", d.code || ""],
      ["会議名", d.title || ""],
      ["自分の名前", d.self ? `${d.self}（${d.selfVia}）` : d.state === "in_call" ? "読めていない" : ""],
      ["始まりの知らせ", delivered],
      ["参加者", d.participants.length ? d.participants.join("、") : ""],
      ["話している人", speaking],
      ["話している人の手がかり", d.state === "in_call" ? (d.speakingFallback ? "無し（枠の印を信じられる見分け方がまだ無い。相手が 1 人ならその人の名前が付く）" : "枠の印") : ""],
    ]);
    renderHooks(d);
    if (d.state === "in_call") $("hooksBox").open = true;
  }

  // found: true = 読めた / false = 見つからない / null = どちらでもない（閉じているだけ など）
  function hookRow(table, name, found, text) {
    const tr = el("tr");
    const cls = found === null ? "" : found ? "found" : "missing";
    const head = found === null ? "" : found ? "読めた: " : "見つからない";
    tr.append(el("td", null, name), el("td", { class: cls }, head + (text || "")));
    table.append(tr);
  }
  function renderHooks(d) {
    const h = d.hooks;
    const table = $("hooks");
    table.replaceChildren();
    hookRow(table, "退出ボタン", h.leave.found, h.leave.via);
    hookRow(table, "会議名", !h.title.isCode, h.title.isCode ? "（会議コードしか読めない）" : `${h.title.value}（${h.title.via}）`);
    hookRow(table, "自分の名前", !!h.self.value, h.self.value ? `${h.self.value}（${h.self.via}）` : "");
    const via = Object.entries(h.tiles.nameVia).map(([k, n]) => `${k} ×${n}`).join("、");
    hookRow(table, "参加者の枠", h.tiles.count > 0, h.tiles.count ? `${h.tiles.count} 個・名前 ${h.tiles.named} 個（${via || "名前なし"}）` : "");
    const strategies = Object.entries(d.strategies || {})
      .map(([id, s]) => `${id}: ${s.broken ? `捨てた（${s.why || ""}）` : s.trusted ? "使っている" : "まだ"}${s.stuck && s.stuck.length ? `（光り続けている枠 ${s.stuck.length} 個は外している）` : ""}`)
      .join("、");
    const trusted = Object.values(d.strategies || {}).some((s) => s.trusted && !s.broken);
    hookRow(table, "話している印", trusted, strategies);
    hookRow(table, "参加者の一覧", h.panel.found ? true : null, h.panel.found ? `${h.panel.count} 人（開いているときだけ読める）` : "閉じている（開くと、枠に出ていない人の名前も読める）");
    const now = Object.entries(h.speaking || {}).map(([id, n]) => `${id} ${n}`).join("、");
    hookRow(table, "いま光っている枠の数", null, now);
  }

  async function refresh() {
    const [st, ws, t] = await Promise.all([fetchStatus(), workerState(), tabDiag()]);
    renderRecorder(st, ws);
    renderTab(t, ws);
  }

  $("openOptions").addEventListener("click", (e) => {
    e.preventDefault();
    chrome.runtime.openOptionsPage();
  });
  refresh();
  setInterval(refresh, 2000);
})();
