// 設定のページ: 記録しない会議の名前（1 行に 1 つ）。chrome.storage.sync に置く。
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const DEFAULTS = { excludeTitles: "" };

  chrome.storage.sync.get(DEFAULTS).then((v) => {
    $("excludeTitles").value = v.excludeTitles || "";
  });

  $("save").addEventListener("click", async () => {
    const excludeTitles = $("excludeTitles")
      .value.split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean)
      .join("\n");
    await chrome.storage.sync.set({ excludeTitles });
    $("excludeTitles").value = excludeTitles;
    $("saved").textContent = "保存しました";
    setTimeout(() => ($("saved").textContent = ""), 2000);
  });
})();
