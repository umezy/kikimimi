// ポップアップ（popup.html）を、拡張を入れずに見るための作り物（テスト用）。
// test/serve.mjs で http://127.0.0.1:8790/popup.html?preview=in_call のように開くと、このファイルが先に読まれる。
//   preview=in_call  速記係に繋がっていて、このタブは通話中
//   preview=down     速記係に繋がっていない
//   preview=excluded 記録しない会議
//   preview=other    Meet ではないタブ
// 速記係（127.0.0.1:8765）へは繋がない（fetch を差し替える）。
(function () {
  "use strict";
  const mode = new URLSearchParams(location.search).get("preview") || "in_call";
  const now = Date.now();
  const status = { recording: mode !== "excluded", folder: "2026-12-18_1530_meet", code: "abc-defg-hij", title: "kikimimi テスト会議", lines: 42, last_speaker_t: now - 3000 };
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    if (String(url).endsWith("/api/status")) {
      if (mode === "down") return Promise.reject(new TypeError("Failed to fetch"));
      return Promise.resolve(new Response(JSON.stringify(status), { status: 200, headers: { "Content-Type": "application/json" } }));
    }
    return realFetch(url, opts);
  };
  const diag = {
    code: "abc-defg-hij",
    state: mode === "excluded" ? "excluded" : "in_call",
    title: "kikimimi テスト会議",
    self: "鈴木 テスト",
    selfVia: "data-self-name",
    participants: ["鈴木 テスト", "田中 花子", "Alice Smith"],
    speaking: ["田中 花子"],
    speakingFallback: false,
    strategies: { attr: { trusted: false, broken: false }, ES310d: { trusted: true, broken: false }, IisKdb: { trusted: false, broken: false }, ring: { trusted: false, broken: false } },
    hooks: {
      leave: { found: true, via: 'aria-label="通話から退出"' },
      title: { value: "kikimimi テスト会議", via: "data-meeting-title", isCode: false },
      self: { value: "鈴木 テスト", via: "data-self-name" },
      tiles: { count: 3, named: 3, nameVia: { "tooltip の span.notranslate": 3 } },
      panel: { found: false, count: 0 },
      speaking: { attr: 0, ES310d: 1, IisKdb: 0, ring: 0 },
    },
  };
  globalThis.chrome = {
    runtime: {
      id: "preview",
      sendMessage: async (msg) => (msg.kind === "state" ? { link: { ok: mode !== "down" }, meetings: { "abc-defg-hij": { started: mode === "in_call" } }, pendingEnds: mode === "down" ? 1 : 0 } : {}),
      openOptionsPage: () => {},
    },
    tabs: {
      query: async () => [{ id: 1, url: mode === "other" ? "https://example.com/" : "https://meet.google.com/abc-defg-hij" }],
      sendMessage: async () => diag,
    },
  };
})();
