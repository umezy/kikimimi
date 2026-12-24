// 作り物の Meet のページの中身。説明は mock_meet.html の頭の書き込みを見る。
// window.mock から、入る・話す・参加者を増やす・出るを JS で動かせる。
(function () {
  "use strict";
  const q = new URLSearchParams(location.search);
  const VARIANT = q.get("variant") || "ja";
  const EN = VARIANT === "en";
  const BARE = VARIANT === "bare";
  const PINNED = q.get("pinned") === "1";
  const MARKS = q.get("marks") !== "0"; // marks=0: 枠に「話している」印を出さない（印が読めないときの確かめ）
  const L = EN
    ? { leave: "Leave call", people: "Participants", you: "You", join: "Join now", left: "You left the meeting", rejoin: "Rejoin", ready: "Ready to join?" }
    : { leave: "通話から退出", people: "参加者", you: "あなた", join: "今すぐ参加", left: "通話から退出しました", rejoin: "再参加", ready: "参加の準備はできましたか？" };
  const SELF = "鈴木 テスト";

  const S = {
    title: "kikimimi テスト会議",
    inCall: false,
    left: false,
    peopleOpen: false,
    people: [
      { id: "p-self", name: SELF, self: true },
      { id: "p-1", name: "田中 花子" },
      { id: "p-2", name: "Alice Smith" },
    ],
    speaking: new Set(),
  };

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : String(v));
    }
    for (const k of kids.flat()) if (k != null) el.append(k);
    return el;
  }
  const icon = (name) => h("i", { class: "google-symbols", "aria-hidden": "true" }, name);

  // ---------- 描く ----------
  const app = document.getElementById("app");
  let tilesBox, asideEl;

  function render() {
    app.replaceChildren();
    if (S.left) {
      document.title = "Meet";
      app.append(h("div", { id: "prejoin" }, h("h2", {}, L.left), h("button", { onclick: join }, L.rejoin)));
      return;
    }
    if (!S.inCall) {
      document.title = "Meet - abc-defg-hij";
      app.append(
        h("div", { id: "prejoin" },
          h("h2", {}, L.ready),
          h("div", { class: BARE ? "acct" : "awLEm" }, SELF),
          h("button", { id: "joinBtn", onclick: join }, L.join))
      );
      return;
    }
    document.title = "Meet - " + S.title;
    const titleBar = BARE
      ? h("div", { class: "titlebar" }, "abc-defg-hij")
      : h("div", { class: "titlebar", "data-meeting-title": S.title }, h("div", { class: "u6vdEc" }, S.title));
    tilesBox = h("div", { class: "tiles" });
    const leaveBtn = h("button", BARE ? { class: "leave", onclick: leave } : { class: "leave", "aria-label": L.leave, onclick: leave }, icon("call_end"));
    const peopleBtn = h("button", { class: "people-btn", onclick: () => openPeople(!S.peopleOpen) }, icon("people"), S.people.length);
    asideEl = S.peopleOpen ? renderPeople() : null;
    app.append(h("div", { id: "call" }, titleBar, tilesBox, h("div", { class: "toolbar" }, peopleBtn, leaveBtn), asideEl));
    renderTiles();
  }

  function renderTiles() {
    tilesBox.replaceChildren();
    for (const p of S.people) {
      const label = p.self ? L.you : p.name;
      // pinned=1: Alice の枠をいつも縁取る（ピン留めの枠の縁取りを、話している印と取り違えないかを確かめる）
      const on = MARKS && (S.speaking.has(p.name) || (PINNED && p.name === "Alice Smith"));
      const tile = h("div", { class: "tile" + (BARE && on ? " ring-on" : ""), "data-participant-id": "spaces/mock/devices/" + p.id, "data-requested-participant-id": "spaces/mock/devices/" + p.id },
        icon("more_vert"),
        BARE ? null : h("div", { class: "ind" + (on ? "" : " off"), jscontroller: "ES310d" }),
        p.self && !BARE ? h("div", { "data-self-name": SELF, style: "display:none" }) : null,
        BARE
          ? h("div", { class: "label" }, label)
          : h("div", { class: "label", "data-tooltip-id": "tt-" + p.id, "data-tooltip-anchor-boundary-type": "1" }, h("span", { class: "notranslate" }, label)),
        icon("mic_off"));
      tilesBox.append(tile);
    }
  }

  function renderPeople() {
    const list = h("div", { role: "list", "aria-label": L.people });
    for (const p of S.people) {
      const attrs = BARE ? { role: "listitem" } : { role: "listitem", "aria-label": p.name };
      list.append(h("div", attrs, icon("person"), h("span", {}, p.name), p.self ? h("span", {}, EN ? " (You)" : "（あなた）") : null, icon("mic_off")));
    }
    return h("aside", {}, list);
  }

  // ---------- 操作 ----------
  function join() {
    S.inCall = true;
    S.left = false;
    render();
  }
  function leave() {
    S.inCall = false;
    S.left = true;
    render();
  }
  function speak(name, on) {
    if (on) S.speaking.add(name);
    else S.speaking.delete(name);
    if (S.inCall) renderTiles();
  }
  function addPerson(name) {
    S.people.push({ id: "p-" + S.people.length + "-" + Date.now(), name });
    if (S.inCall) render();
  }
  function removePerson(name) {
    S.people = S.people.filter((p) => p.name !== name);
    if (S.inCall) render();
  }
  function openPeople(on) {
    S.peopleOpen = on;
    if (S.inCall) render();
  }
  function setTitle(t) {
    S.title = t;
    if (S.inCall) render();
  }

  // ---------- 決まった筋書き ----------
  // 話している印は、息つぎで一瞬消える（本物の Meet と同じ）。続けて光らせっぱなしにはしない
  const SCENARIO = [
    [500, () => join()],
    [2000, () => speak("田中 花子", true)],
    [3300, () => speak("田中 花子", false)],
    [3800, () => speak("田中 花子", true)],
    [5000, () => speak("田中 花子", false)],
    [5500, () => speak("Alice Smith", true)],
    [6600, () => speak("Alice Smith", false)],
    [7100, () => speak("Alice Smith", true)],
    [8000, () => speak("Alice Smith", false)],
    [8500, () => speak(SELF, true)],
    [9500, () => speak(SELF, false)],
    [10000, () => addPerson("佐藤 次郎")],
    [10500, () => openPeople(true)],
    [11000, () => speak("田中 花子", true)],
    [12000, () => speak("田中 花子", false)],
    [17000, () => leave()],
    [17100, () => (window.__mockDone = true)],
  ];
  function runScenario() {
    const t0 = Date.now();
    window.__mockScenarioStartedAt = t0;
    for (const [at, fn] of SCENARIO) setTimeout(fn, at);
  }

  window.mock = { S, join, leave, speak, addPerson, removePerson, openPeople, setTitle, runScenario, SELF, L };

  // ---------- 確かめの欄 ----------
  const controls = document.getElementById("controls");
  const btn = (label, fn) => h("button", { onclick: fn }, label);
  controls.append(
    btn("入る", join),
    btn("出る", leave),
    btn("田中が話す", () => speak("田中 花子", true)),
    btn("田中が黙る", () => speak("田中 花子", false)),
    btn("参加者を増やす", () => addPerson("参加者 " + S.people.length)),
    btn("参加者の一覧", () => openPeople(!S.peopleOpen)),
    btn("筋書きを流す", runScenario)
  );

  // ---------- shim=1: 拡張を入れずに、このページで content script を動かす ----------
  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = () => reject(new Error("読めない: " + src));
      document.head.append(s);
    });
  }
  async function startShim() {
    await loadScript("/test/chrome_shim.js");
    await loadScript("/config.js");
    if (q.get("fast") === "1") {
      const fast = await (await fetch("/test/fast_config.json")).json();
      globalThis.KIKIMIMI_CONFIG = Object.freeze({ ...globalThis.KIKIMIMI_CONFIG, ...fast });
    }
    await loadScript("/meet_selectors.js");
    await loadScript("/content.js");
  }

  render();
  const ready = q.get("shim") === "1" ? startShim() : Promise.resolve();
  ready.then(() => {
    if (q.get("scenario") === "auto") runScenario();
  });
})();
