// 拡張を入れずに content script を動かすための、作り物の chrome（テスト用。拡張には入れない）。
// chrome.runtime.sendMessage で裏側へ渡される知らせを window.__kikimimiSent に残し、ページの下の欄に出す。
// 裏側の代わりの返事: start → { excluded }（URL の ?exclude=言葉 が会議名に含まれれば true）、ほかは {}。
(function () {
  "use strict";
  const q = new URLSearchParams(location.search);
  const exclude = q.get("exclude") || "";
  const sent = (window.__kikimimiSent = []);
  const listeners = [];
  let excluded = false;

  function show(entry) {
    const log = document.getElementById("log");
    const count = document.getElementById("count");
    if (count) count.textContent = String(sent.length);
    if (!log) return;
    const m = entry.msg;
    const what = m.kind === "event" ? m.path : m.kind;
    const body = m.body || { code: m.code, title: m.title };
    log.textContent += `${new Date(entry.at).toLocaleTimeString("ja-JP")}  ${what}  ${JSON.stringify(body)}\n`;
    log.scrollTop = log.scrollHeight;
  }

  globalThis.chrome = {
    runtime: {
      id: "kikimimi-test-shim",
      sendMessage(msg) {
        const entry = { at: Date.now(), msg: JSON.parse(JSON.stringify(msg)) };
        sent.push(entry);
        show(entry);
        let res = {};
        const title = (msg.body && msg.body.title) || msg.title || "";
        if (msg.kind === "start" || msg.kind === "title") {
          excluded = excluded || (!!exclude && title.includes(exclude));
          res = { excluded, started: !excluded };
        }
        return Promise.resolve(res);
      },
      onMessage: {
        addListener(fn) {
          listeners.push(fn);
        },
      },
    },
    storage: {
      sync: {
        get(defaults) {
          return Promise.resolve({ ...defaults });
        },
      },
      onChanged: { addListener() {} },
    },
  };

  // ポップアップの代わりに、点検の答えを取り出す: await window.__kikimimiDiag()
  window.__kikimimiDiag = () =>
    new Promise((resolve) => {
      for (const fn of listeners) fn({ kind: "diag" }, {}, resolve);
    });
})();
