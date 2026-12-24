// Meet のページで動く部分（content script）。
// ページを読むだけで、速記係（127.0.0.1）へは直接送らない。読んだことは chrome.runtime.sendMessage で
// 拡張の裏側（background.js）に渡し、裏側が速記係へ送る。
// 名前や「話している」印の探し方は meet_selectors.js にまとめてある。ここは「いつ・何を送るか」だけを決める。
(function () {
  "use strict";
  const C = globalThis.KIKIMIMI_CONFIG;
  const M = globalThis.KikimimiMeet;
  if (!C || !M || globalThis.__kikimimiContentStarted) return;
  globalThis.__kikimimiContentStarted = true;

  let alive = true;
  let timer = null;

  // ---------- 裏側へ渡す（失敗は飲み込む） ----------
  function extensionAlive() {
    try {
      return !!(globalThis.chrome && chrome.runtime && chrome.runtime.id);
    } catch (e) {
      return false;
    }
  }
  async function toWorker(msg) {
    if (!extensionAlive()) {
      shutdown();
      return null;
    }
    try {
      return await chrome.runtime.sendMessage(msg);
    } catch (e) {
      // 拡張が読み込み直されると、古いページの content script は二度と送れない
      if (/context invalidated/i.test(String((e && e.message) || e))) shutdown();
      return null;
    }
  }
  function post(path, body) {
    return toWorker({ kind: "event", path, body });
  }

  // ---------- 状態 ----------
  let self = { value: "", via: "" }; // 自分の表示名（一度読めたら覚えておく）
  let pending = null; // 退出ボタンが出て、start を送る前（会議名と自分の名前を待っている）
  let m = null; // 通話中の状態。通話の外では null

  function newMeeting(code, t, title) {
    return {
      code,
      t,
      title: title.value,
      titleVia: title.via,
      excluded: false,
      leaveMissingSince: 0,
      heartbeatAt: 0,
      // 参加者（この会議で一度でも見えた名前。出ていった人は消さない）
      participants: new Set(),
      participantsChangedAt: 0,
      participantsSentKey: "",
      // 話している人
      lit: new Map(), // 名前 → 最後に枠が光っていた時刻
      strategies: {}, // 見分け方の id → { trusted, broken, allLitSince }
      speakingKey: "",
      speakersSentAt: 0,
      // 読めない状態の知らせ
      health: {},
      hidden: false, // Meet のタブが隠れているか（裏のタブ・最小化・ほかの窓に全部覆われた）
    };
  }

  function displayName(name) {
    if (M.isSelfLabel(name)) return self.value || name;
    return name;
  }
  // 枠の名前。自分の枠は自分の表示名にする（分からなければ枠の呼び名「あなた」のまま。速記係はそれも自分として外す）
  function tileSpeakerName(g) {
    if (g.isSelf || M.isSelfLabel(g.name)) return self.value || g.name;
    return g.name;
  }

  // ---------- 1 回分の読み取り ----------
  function tick() {
    if (!alive) return;
    try {
      step(Date.now());
    } catch (e) {
      // ページの作りが想定と違っても止まらない。次の回にまた読む
      if (globalThis.__kikimimiDebug) console.warn("kikimimi:", e);
    }
  }

  function step(now) {
    const code = M.meetingCodeFromPath(location.pathname);
    const leave = M.findLeaveButton(document);
    const s = M.readSelfName(document);
    if (s.value) self = s;

    if (m && code !== m.code) endMeeting(now, "別の会議へ移った・会議のページを離れた");
    if (m) {
      if (leave.el) m.leaveMissingSince = 0;
      else if (!m.leaveMissingSince) m.leaveMissingSince = now;
      else if (now - m.leaveMissingSince >= C.LEAVE_GONE_MS) {
        endMeeting(m.leaveMissingSince, "退出ボタンが消えた");
        return;
      }
    }
    if (!m) {
      if (!leave.el || !code) {
        pending = null;
        return;
      }
      if (!pending || pending.code !== code) pending = { code, t: now };
      const title = M.readTitle(document, code);
      // 記録しない会議を見分けるため、会議名（と自分の名前）が出るのを少し待つ
      if ((!title.isCode && self.value) || now - pending.t >= C.TITLE_WAIT_MS) beginMeeting(pending, title);
      return;
    }
    observe(now);
  }

  function beginMeeting(p, title) {
    pending = null;
    m = newMeeting(p.code, p.t, title);
    const tiles = M.readTiles(document);
    const panel = M.readPanel(document);
    collectParticipants(tiles, panel);
    m.participantsSentKey = keyOf(m.participants);
    const mine = m;
    const body = {
      platform: "meet",
      code: m.code,
      title: m.title,
      url: location.origin + location.pathname,
      self: self.value || "",
      participants: [...m.participants],
      t: m.t,
    };
    toWorker({ kind: "start", body }).then((res) => {
      if (res && res.excluded && m === mine) m.excluded = true;
    });
  }

  function endMeeting(t, reason) {
    const cur = m;
    if (!cur) return;
    m = null;
    toWorker({ kind: "end", body: { code: cur.code, t }, reason });
  }

  function observe(now) {
    // 会議名が後から出た・変わった → 裏側が「記録しない会議」かを見直す
    const title = M.readTitle(document, m.code);
    if (title.value && !title.isCode && title.value !== m.title) {
      m.title = title.value;
      m.titleVia = title.via;
      const mine = m;
      toWorker({ kind: "title", code: m.code, title: m.title }).then((res) => {
        if (res && res.excluded && m === mine) m.excluded = true;
      });
    }
    if (!m.excluded) {
      noteVisibility(now);
      const tiles = M.readTiles(document);
      const panel = M.readPanel(document);
      updateSpeakers(now, tiles);
      updateParticipants(now, tiles, panel);
      updateHealth(now, tiles);
    }
    if (now - m.heartbeatAt >= C.HEARTBEAT_MS) {
      m.heartbeatAt = now;
      toWorker({ kind: "heartbeat", code: m.code });
    }
  }

  // ---------- 話している人 ----------
  // 枠の「話している」印の見分け方を、次の決まりで選ぶ（Meet の字幕は使わない）:
  // - 信じる: 2 枠以上のうち一部だけを光らせた（話している人を見分けられている）
  // - 捨てる: 2 枠以上を全部、ALWAYS_LIT_MS のあいだ光らせ続けた（いつも出ている飾りを拾っている）
  // - その枠だけ外す: ある枠を STUCK_LIT_MS のあいだ途切れずに光らせ続けた（ピン留めの枠の縁取りなど。
  //   話している印は、息つぎで一瞬は消える）。その枠が一度暗くなったら、また使う
  // 信じられる見分け方が無いあいだは、話している人を送らない
  // （速記係は、相手が 1 人ならその人、ほかは「相手」と付ける）。
  function updateSpeakers(now, tiles) {
    const skip = new Set(Object.keys(m.strategies).filter((id) => m.strategies[id].broken));
    const byStrategy = M.readSpeaking(tiles, skip);
    const n = tiles.groups.length;
    const nameOf = new Map(tiles.groups.map((g) => [g.id, tileSpeakerName(g)]));
    const tileNames = new Set();
    for (const [id, lit] of Object.entries(byStrategy)) {
      const st =
        m.strategies[id] ||
        (m.strategies[id] = { trusted: false, broken: false, why: "", allLitSince: 0, litSince: {}, stuck: [], everLit: false });
      if (lit.size) st.everLit = true;
      if (n >= 2 && lit.size >= n) {
        st.allLitSince = st.allLitSince || now;
        if (now - st.allLitSince >= C.ALWAYS_LIT_MS) {
          st.broken = true;
          st.why = "全部の枠を光らせ続けた";
        }
      } else {
        st.allLitSince = 0;
        if (n >= 2 && lit.size > 0) st.trusted = true;
      }
      // 途切れずに光り続ける枠
      for (const gid of Object.keys(st.litSince)) {
        if (!lit.has(gid)) delete st.litSince[gid];
      }
      for (const gid of lit) st.litSince[gid] = st.litSince[gid] || now;
      st.stuck = [...lit].filter((gid) => now - st.litSince[gid] >= C.STUCK_LIT_MS);
      if (st.trusted && !st.broken) {
        for (const gid of lit) {
          if (st.stuck.includes(gid)) continue;
          const x = nameOf.get(gid);
          if (x) tileNames.add(x);
        }
      }
    }
    for (const x of tileNames) m.lit.set(x, now);
    const names = new Set();
    for (const [name, at] of m.lit) {
      if (now - at <= C.SPEAKING_HOLD_MS) names.add(name);
      else m.lit.delete(name);
    }

    const list = [...names].sort();
    const key = list.join("\n");
    if (key !== m.speakingKey || (list.length && now - m.speakersSentAt >= C.SPEAKERS_REPEAT_MS)) {
      m.speakingKey = key;
      m.speakersSentAt = now;
      post("/api/speakers", { code: m.code, t: now, speaking: list });
    }
  }

  function hasTrustedStrategy() {
    return Object.values(m.strategies).some((s) => s.trusted && !s.broken);
  }

  // ---------- 参加者 ----------
  function keyOf(set) {
    return [...set].sort().join("\n");
  }
  function collectParticipants(tiles, panel) {
    const add = (name) => {
      const n = displayName(name);
      if (n && !M.isSelfLabel(n)) m.participants.add(n);
    };
    for (const g of tiles.groups) add(tileSpeakerName(g));
    for (const n of panel.names) add(n);
    if (self.value) add(self.value);
  }
  function updateParticipants(now, tiles, panel) {
    const before = m.participants.size;
    collectParticipants(tiles, panel);
    if (m.participants.size !== before) m.participantsChangedAt = now;
    if (m.participantsChangedAt && now - m.participantsChangedAt >= C.PARTICIPANTS_DEBOUNCE_MS) {
      const key = keyOf(m.participants);
      if (key !== m.participantsSentKey) {
        m.participantsSentKey = key;
        // 自分の名前は会議の途中で読めることがあるので、参加者の知らせに添えて速記係に伝える
        post("/api/participants", { code: m.code, t: m.participantsChangedAt, participants: [...m.participants], self: self.value || "" });
      }
      m.participantsChangedAt = 0;
    }
  }

  // ---------- タブが隠れた・見えた ----------
  // 隠れている間は Meet が画面を描き直さず、「話している」印も参加者も止まるらしい（印が長く止まり、
  // 参加者と印が同じ瞬間にまとめて届いたことがある。確かめるため、変わり目を health.jsonl に残す）。
  function noteVisibility(now) {
    const hidden = document.visibilityState === "hidden";
    if (hidden === m.hidden) return;
    m.hidden = hidden;
    post("/api/health", {
      code: m.code,
      t: now,
      problem: hidden ? "tab_hidden" : "tab_visible",
      detail: hidden ? "Meet のタブが隠れた。この間は「話している」印が届かず、名前が付かないおそれ" : "Meet のタブがまた見えた",
    });
  }

  // ---------- 読めない状態の知らせ ----------
  function check(now, problem, bad, afterMs, detail) {
    const h = m.health[problem] || (m.health[problem] = { since: 0, sentAt: 0 });
    if (!bad) {
      h.since = 0;
      return;
    }
    if (!h.since) h.since = now;
    if (now - h.since >= afterMs && (!h.sentAt || now - h.sentAt >= C.HEALTH_REPEAT_MS)) {
      h.sentAt = now;
      post("/api/health", { code: m.code, t: now, problem, detail: typeof detail === "function" ? detail() : detail });
    }
  }

  function updateHealth(now, tiles) {
    const A = C.HEALTH_AFTER_MS;
    // 話している印が読めない（枠が 2 つ以上あるのに、信じられる見分け方が無いまま）
    const noIndicator = tiles.groups.length >= 2 && !hasTrustedStrategy();
    check(now, "no_speaker_indicator", noIndicator, A.no_speaker_indicator, () => {
      const broken = Object.keys(m.strategies)
        .filter((id) => m.strategies[id].broken)
        .map((id) => `${id}（${m.strategies[id].why}）`);
      const lit = Object.keys(m.strategies).filter((id) => m.strategies[id].everLit);
      return (
        `参加者の枠（[data-participant-id]）: ${tiles.groups.length} 個。` +
        `枠の「話している」印を信じられる見分け方が無い（試した見分け方: ${M.SPEAKING_STRATEGIES.map((s) => s.id).join(", ")}。` +
        `一度でも枠を光らせた見分け方: ${lit.length ? lit.join(", ") : "無し"}` +
        (broken.length ? `。捨てた見分け方: ${broken.join(", ")}` : "") +
        "）。相手の行は、相手が 1 人ならその人、ほかは「相手」になる"
      );
    });

    // 参加者の名前が読めない（自分のほかに枠があるのに、名前が 1 つも読めない）
    const others = tiles.groups.filter((g) => !g.isSelf);
    const noNames = others.length > 0 && others.every((g) => !g.name);
    check(now, "no_participant_names", noNames, A.no_participant_names, `自分のほかの枠が ${others.length} 個あるが、名前が 1 つも読めない`);

    // 自分の表示名が読めない
    check(
      now,
      "no_self_name",
      !self.value,
      A.no_self_name,
      "自分の表示名（[data-self-name]）が読めない。自分の発言を「話している人」から外せないおそれ"
    );
  }

  // ---------- ポップアップへの点検の答え ----------
  function diag() {
    const code = M.meetingCodeFromPath(location.pathname);
    return {
      code,
      state: m ? (m.excluded ? "excluded" : "in_call") : pending ? "joining" : "idle",
      title: m ? m.title : "",
      self: self.value,
      selfVia: self.via,
      participants: m ? [...m.participants] : [],
      speaking: m ? m.speakingKey.split("\n").filter(Boolean) : [],
      speakingFallback: m ? !hasTrustedStrategy() : null,
      strategies: m ? m.strategies : {},
      hooks: M.diagnose(document, code),
    };
  }

  function shutdown() {
    alive = false;
    if (timer) clearInterval(timer);
  }

  // ---------- 始める ----------
  try {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (msg && msg.kind === "diag") {
        try {
          sendResponse(diag());
        } catch (e) {
          sendResponse({ error: String(e) });
        }
      }
      return false;
    });
  } catch (e) {
    /* テスト用の作り物の chrome には無いことがある */
  }
  // ページを閉じる・別のページへ移る → 通話から出た
  addEventListener("pagehide", () => {
    if (m) endMeeting(Date.now(), "ページを閉じた");
  });
  timer = setInterval(tick, C.POLL_MS);
  tick();
})();
