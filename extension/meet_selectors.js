// Meet のページから「退出ボタン・会議名・自分の名前・参加者の枠・話している印」を探す方法を、
// このファイル 1 つにまとめる。Meet のページの作りはよく変わるので、名前が読めなくなったら、まずここを直す。
// Meet の字幕は使わない（字幕を表示していなくても名前が付く作りにする）。
//
// 方針
// - class 名（難読化されていて変わりやすい）より、aria-label・role・data-* 属性・アイコンの文字を先に試す。
//   class 名は最後の予備にだけ使う。
// - 日本語と英語の表示の両方に対応する（LABELS）。
// - 候補ごとに「via」（どの手がかりで見つけたか）を返す。ポップアップの「読めている手がかり」に出るので、
//   本物の Meet で、どれが効いてどれが効いていないかが分かる。
//
// 候補の出典と確からしさ（2026-12-18 時点。本物の Meet ではまだ確かめていない）
//   高 = 2026-11〜12 に更新された公開の拡張が使っている
//   中 = 公開の拡張 1 つが使っている／Google の決まった書き方（notranslate など）
//   低 = 古い例・推測
//   TranscripTonic（vivek-nexus/transcriptonic, 2026-11）・claude-earpiece（brperdomo, 2026-12）・
//   anarlog（fastrepl/anarlog, 2026-12-18）・Amazon LMA（aws-samples/amazon-transcribe-live-meeting-assistant, 2026-12）・
//   dna（AcademySoftwareFoundation/dna, 2026-12）
(function (root) {
  "use strict";

  // 画面の言葉（日本語・英語）。Meet の表示の言葉が変わったら、ここに足す。
  const LABELS = {
    leaveCall: ["通話から退出", "Leave call"], // 退出ボタンの aria-label（日本語は推測・英語は LMA などが使う）
    participantsList: ["参加者", "Participants"], // 参加者の一覧の aria-label（英語は LMA・attendee。日本語は推測）
    selfLabels: ["あなた", "You"], // 自分の枠に付く呼び名
    presentation: ["プレゼンテーション", "Presentation"], // 画面共有の枠に付く言葉
  };

  // アイコンは Google Symbols の文字（合字）で描かれている。文字そのものは変わりにくい（TranscripTonic が使う。高）。
  const ICON_SELECTOR =
    "i, .google-symbols, .google-material-icons, .material-icons-extended, .material-symbols-outlined";
  const ICONS = {
    callEnd: ["call_end"],
  };

  // ---------- 小さな道具 ----------
  const norm = (s) => (s == null ? "" : String(s)).replace(/\s+/g, " ").trim();
  const esc = (s) => String(s).replace(/["\\]/g, "\\$&");

  function isVisible(el) {
    if (!el || typeof el.getBoundingClientRect !== "function") return false;
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    const view = el.ownerDocument && el.ownerDocument.defaultView;
    if (!view) return true;
    const st = view.getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none" && st.opacity !== "0";
  }

  function findIcons(doc, names) {
    const out = [];
    for (const el of doc.querySelectorAll(ICON_SELECTOR)) {
      if (names.includes(norm(el.textContent))) out.push(el);
    }
    return out;
  }

  function firstMatch(doc, candidates) {
    for (const c of candidates) {
      let el = null;
      try {
        el = c.find(doc);
      } catch (e) {
        el = null;
      }
      if (el) return { el, via: c.via };
    }
    return { el: null, via: "" };
  }

  // アイコン・ボタンの中を除いた、最初の意味のある文字
  function firstText(el) {
    if (!el) return "";
    const walker = el.ownerDocument.createTreeWalker(el, 4 /* NodeFilter.SHOW_TEXT */);
    let node;
    while ((node = walker.nextNode())) {
      const p = node.parentElement;
      if (!p || p.closest(ICON_SELECTOR) || p.closest("button, [role='button'], script, style")) continue;
      const t = cleanName(node.nodeValue);
      if (t) return t;
    }
    return "";
  }

  // ---------- 名前の整え方 ----------
  const SELF_SUFFIX_RE = new RegExp(
    "\\s*[（(]\\s*(?:" + LABELS.selfLabels.join("|") + ")\\s*[)）]\\s*$",
    "i"
  );
  const SELF_MARK_RE = new RegExp("[（(]\\s*(?:" + LABELS.selfLabels.join("|") + ")\\s*[)）]", "i");
  const PRESENTATION_RE = new RegExp(
    "\\s*(?:[（(]\\s*(?:" +
      LABELS.presentation.join("|") +
      ")\\s*[)）]|is presenting|がプレゼンテーション中|が画面を共有しています|さんの画面)\\s*$",
    "i"
  );
  // 画面共有の枠では、固定を外すボタンの文が名前の候補に入る
  // （「メイン画面の ○○ さんの共有画面の固定を解除します」を参加者に数えたことがある）。人の名前ではないので捨てる。英語は推測
  const TILE_BUTTON_RE = /(?:共有画面|画面)の?.*固定.*(?:します|する)$|^(?:un)?pin\b.+\b(?:screen|presentation|tile)\b/i;
  // 自分が画面を共有している枠の名前（「○○ さん（あなたの画面共有）」を別の参加者に数えたことがある）。
  // 名前だけを残す。英語は推測
  const SELF_SCREEN_RE = /\s*(?:さん)?\s*[（(]\s*(?:あなたの画面共有|your (?:screen|presentation))\s*[)）]\s*$/i;
  // アイコンの文字が名前に紛れたときに捨てる（more_vert, mic_off など。devices は参加者に数えたことがある）
  const ICON_WORD_RE = /^(?:[a-z]+(?:_[a-z]+)+|devices)$/;

  function cleanName(raw) {
    let s = norm(raw);
    if (!s) return "";
    s = s.replace(SELF_SCREEN_RE, "").replace(SELF_SUFFIX_RE, "").replace(PRESENTATION_RE, "");
    s = norm(s);
    if (!s || s.length > 80 || ICON_WORD_RE.test(s) || TILE_BUTTON_RE.test(s)) return "";
    return s;
  }

  function isSelfLabel(name) {
    const s = norm(name);
    return LABELS.selfLabels.some((l) => l.toLowerCase() === s.toLowerCase());
  }

  // ---------- 会議コード ----------
  const CODE_RE = /^\/(?:meet\/)?([a-z]{3}-[a-z]{4}-[a-z]{3})(?:[/?#]|$)/i;
  function meetingCodeFromPath(pathname) {
    const m = CODE_RE.exec(pathname || "");
    return m ? m[1].toLowerCase() : null;
  }

  // ---------- 退出ボタン（通話に入っているか） ----------
  const LEAVE_CANDIDATES = [
    ...LABELS.leaveCall.map((label) => ({
      via: `aria-label="${label}"`,
      find: (d) => d.querySelector(`button[aria-label="${esc(label)}"], [role="button"][aria-label="${esc(label)}"]`),
    })),
    {
      via: "aria-label が「通話から退出 / Leave call」で始まる",
      find: (d) =>
        d.querySelector(LABELS.leaveCall.map((l) => `button[aria-label^="${esc(l)}"]`).join(", ")),
    },
    {
      // TranscripTonic が会議の始まりを見分けるのに使う（高）
      via: "アイコンの文字 call_end",
      find: (d) => {
        const icon = findIcons(d, ICONS.callEnd)[0];
        return icon ? icon.closest("button, [role='button']") || icon : null;
      },
    },
  ];
  function findLeaveButton(doc) {
    return firstMatch(doc, LEAVE_CANDIDATES);
  }

  // ---------- 会議名 ----------
  function titleFromDocumentTitle(title, code) {
    let s = norm(title).replace(/^\(\d+\)\s*/, ""); // 「(1) Meet - …」のような未読の数を外す
    s = s.replace(/^(?:Google\s+)?Meet\s*[-–—:：|]\s*/i, "").replace(/\s*[-–—|]\s*Google\s+Meet$/i, "");
    s = norm(s);
    if (!s || /^(?:Google\s+)?Meet$/i.test(s)) return "";
    return s;
  }
  function readTitle(doc, code) {
    const isCode = (v) => !!code && v.toLowerCase() === code;
    const cands = [
      // LMA が会議名に使う（中〜高）
      { via: "data-meeting-title", get: () => doc.querySelector("[data-meeting-title]")?.getAttribute("data-meeting-title") },
      // TranscripTonic が使う class（中）
      { via: "class u6vdEc", get: () => doc.querySelector(".u6vdEc")?.textContent },
      // タブの題（「Meet - 会議名」）
      { via: "document.title", get: () => titleFromDocumentTitle(doc.title, code) },
    ];
    let codeHit = null;
    for (const c of cands) {
      let v = "";
      try {
        v = norm(c.get());
      } catch (e) {
        v = "";
      }
      if (!v) continue;
      if (isCode(v)) {
        codeHit = codeHit || { value: v, via: c.via, isCode: true };
        continue;
      }
      return { value: v, via: c.via, isCode: false };
    }
    return codeHit || { value: code || "", via: "会議コード", isCode: true };
  }

  // ---------- 参加者の一覧（右の「ユーザー / People」の欄。開いているときだけ） ----------
  function participantsList(doc) {
    const exact = LABELS.participantsList.map((l) => `[role="list"][aria-label="${esc(l)}"]`).join(", ");
    const el = doc.querySelector(exact);
    if (el) return el;
    const re = new RegExp(LABELS.participantsList.join("|"), "i");
    return [...doc.querySelectorAll('[role="list"][aria-label]')].find((l) => re.test(l.getAttribute("aria-label")));
  }
  function readPanel(doc) {
    const list = participantsList(doc);
    if (!list) return { found: false, names: [], self: "" };
    const names = [];
    let self = "";
    for (const item of list.querySelectorAll('[role="listitem"]')) {
      const name = cleanName(item.getAttribute("aria-label")) || firstText(item);
      if (!name || isSelfLabel(name)) continue;
      names.push(name);
      if (SELF_MARK_RE.test(item.textContent || "")) self = name;
    }
    return { found: true, names, self };
  }

  // ---------- 自分の表示名 ----------
  function readSelfName(doc) {
    // anarlog（2026-12-18）・dna が使う。値が自分の表示名（高）
    const el = doc.querySelector("[data-self-name]");
    const v = cleanName(el && el.getAttribute("data-self-name"));
    if (v && !isSelfLabel(v)) return { value: v, via: "data-self-name" };
    // 参加者の一覧で「（あなた）」が付いている行（一覧が開いているときだけ）
    const panel = readPanel(doc);
    if (panel.self) return { value: panel.self, via: "参加者の一覧の（あなた）" };
    // 参加前の画面の名前（TranscripTonic。中）
    const pre = cleanName(doc.querySelector(".awLEm")?.textContent);
    if (pre && !isSelfLabel(pre)) return { value: pre, via: "class awLEm（参加前の画面）" };
    return { value: "", via: "" };
  }

  // ---------- 参加者の枠 ----------
  // 枠そのもの（anarlog・LMA・dna が使う。高）
  const TILE_SELECTOR = "[data-participant-id]";
  const TILE_NAME_CANDIDATES = [
    { via: "data-participant-name", get: (t) => attrOrText(t.querySelector("[data-participant-name]"), "data-participant-name") }, // anarlog（低〜中）
    { via: "tooltip の span.notranslate", get: (t) => t.querySelector("[data-tooltip-id][data-tooltip-anchor-boundary-type] span.notranslate")?.textContent }, // LMA（中）
    { via: "span.notranslate", get: (t) => t.querySelector("span.notranslate")?.textContent }, // dna（中）
    { via: "class zWGUib", get: (t) => t.querySelector(".zWGUib")?.textContent }, // dna（低）
    { via: "class dwSJ2e", get: (t) => t.querySelector(".dwSJ2e")?.textContent }, // dna（低）
    { via: "枠の aria-label", get: (t) => t.getAttribute("aria-label") }, // anarlog（低）
    { via: "枠の最初の文字", get: (t) => firstText(t) }, // anarlog の最後の予備（低）
  ];
  function attrOrText(el, attr) {
    if (!el) return "";
    return el.getAttribute(attr) || el.textContent;
  }
  function tileName(tile) {
    for (const c of TILE_NAME_CANDIDATES) {
      let v = "";
      try {
        v = cleanName(c.get(tile));
      } catch (e) {
        v = "";
      }
      if (v) return { value: v, via: c.via };
    }
    return { value: "", via: "" };
  }
  // 返す物: groups = [{ id, els, name, nameVia, isSelf }]。同じ人が「カメラ」と「画面共有」の 2 枠で出ることがあるので id でまとめる
  function readTiles(doc) {
    const byId = new Map();
    for (const el of doc.querySelectorAll(TILE_SELECTOR)) {
      const id = el.getAttribute("data-participant-id");
      if (!id) continue;
      let g = byId.get(id);
      if (!g) {
        g = { id, els: [], name: "", nameVia: "", isSelf: false };
        byId.set(id, g);
      }
      // 枠の中に同じ id の要素が入れ子になっていることがあるので、外側だけを数える
      if (g.els.some((outer) => outer.contains(el))) continue;
      g.els = g.els.filter((inner) => !el.contains(inner));
      g.els.push(el);
      if (el.hasAttribute("data-self-name") || el.querySelector("[data-self-name]")) g.isSelf = true;
      if (!g.name) {
        const r = tileName(el);
        if (r.value) {
          g.name = r.value;
          g.nameVia = r.via;
        }
      }
    }
    const groups = [...byId.values()];
    for (const g of groups) if (isSelfLabel(g.name)) g.isSelf = true;
    return { groups };
  }

  // ---------- 話している印 ----------
  // 見分け方を並べ、枠ごとに「光っているか」を調べる。どれを信じるかは content.js が決める
  // （2 枠以上のうち一部だけを光らせた見分け方を信じ、全部を光らせ続ける見分け方は捨てる）。
  const SPEAKING_ATTR =
    '[data-is-speaking="true"], [data-speaking="true"], [aria-label*="話しています"], [aria-label*="is speaking" i]';
  const SPEAKING_STRATEGIES = [
    {
      id: "attr",
      label: "data-is-speaking などの属性・「話しています」の aria-label（推測。低）",
      test: (el) => el.matches(SPEAKING_ATTR) || !!el.querySelector(SPEAKING_ATTR),
    },
    {
      id: "ES310d",
      label: '[jscontroller="ES310d"] が見えている（LMA。中）',
      test: (el) => [...el.querySelectorAll('[jscontroller="ES310d"]')].some(isVisible),
    },
    {
      id: "IisKdb",
      label: "class IisKdb が見えている（dna。古い例。低）",
      test: (el) => [...el.querySelectorAll(".IisKdb")].some(isVisible),
    },
    {
      id: "ring",
      label: "枠の縁取り（outline・border・box-shadow が 2px 以上の色付き）（anarlog。中）",
      test: (el) => ringedWithin(el, 3),
    },
  ];
  // 次の 2 つ（ringed・ringedWithin）は、anarlog の meeting-speakers.js をもとにした（MIT, Copyright (c) 2023-present
  // Fastrepl, Inc.）。ライセンスの全文は、リポジトリの一番上の THIRD_PARTY_NOTICES.md にある。
  function ringed(el) {
    const view = el.ownerDocument && el.ownerDocument.defaultView;
    if (!view) return false;
    const st = view.getComputedStyle(el);
    if (st.visibility === "hidden" || st.display === "none" || st.opacity === "0") return false;
    const transparent = (c) => !c || c === "transparent" || /rgba\([^)]*,\s*0\)$/.test(c);
    const line = (w, kind, color) => parseFloat(w) >= 2 && kind !== "none" && kind !== "hidden" && !transparent(color);
    const shadow = st.boxShadow || "none";
    const spread = parseFloat((shadow.match(/-?\d+(?:\.\d+)?px/g) || [])[3]);
    return (
      line(st.outlineWidth, st.outlineStyle, st.outlineColor) ||
      line(st.borderTopWidth, st.borderTopStyle, st.borderTopColor) ||
      (shadow !== "none" && spread >= 2 && !/^(?:transparent|rgba\([^)]*,\s*0\))/.test(shadow))
    );
  }
  function ringedWithin(tile, depth) {
    const queue = [{ el: tile, d: 0 }];
    while (queue.length) {
      const { el, d } = queue.shift();
      if (ringed(el)) return true;
      if (d < depth) for (const child of el.children) queue.push({ el: child, d: d + 1 });
    }
    return false;
  }
  // 返す物: { [見分け方の id]: Set(光っている枠の id) }
  function readSpeaking(tiles, skip) {
    const out = {};
    for (const s of SPEAKING_STRATEGIES) {
      if (skip && skip.has(s.id)) continue;
      const lit = new Set();
      for (const g of tiles.groups) {
        try {
          if (g.els.some((el) => s.test(el))) lit.add(g.id);
        } catch (e) {
          /* この見分け方は使えない */
        }
      }
      out[s.id] = lit;
    }
    return out;
  }

  // ---------- 点検（ポップアップの「読めている手がかり」） ----------
  function diagnose(doc, code) {
    const leave = findLeaveButton(doc);
    const title = readTitle(doc, code);
    const self = readSelfName(doc);
    const tiles = readTiles(doc);
    const nameVia = {};
    for (const g of tiles.groups) if (g.nameVia) nameVia[g.nameVia] = (nameVia[g.nameVia] || 0) + 1;
    const panel = readPanel(doc);
    // 見分け方ごとに、いま光っている枠の数
    const lit = readSpeaking(tiles);
    const speaking = {};
    for (const s of SPEAKING_STRATEGIES) speaking[s.id] = lit[s.id] ? lit[s.id].size : 0;
    return {
      leave: { found: !!leave.el, via: leave.via },
      title: { value: title.value, via: title.via, isCode: title.isCode },
      self: { value: self.value, via: self.via },
      tiles: { count: tiles.groups.length, named: tiles.groups.filter((g) => g.name).length, nameVia },
      panel: { found: panel.found, count: panel.names.length },
      speaking,
    };
  }

  root.KikimimiMeet = Object.freeze({
    LABELS,
    SPEAKING_STRATEGIES: SPEAKING_STRATEGIES.map(({ id, label }) => ({ id, label })),
    norm,
    cleanName,
    isSelfLabel,
    meetingCodeFromPath,
    titleFromDocumentTitle,
    findLeaveButton,
    readTitle,
    readSelfName,
    readPanel,
    readTiles,
    readSpeaking,
    diagnose,
  });
})(globalThis);
