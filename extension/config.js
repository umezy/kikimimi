// kikimimi の拡張で使う数字（送り先・時間など）をここにまとめる。
// content script・service worker・ポップアップ・設定のページのどれからも読む。
// 速記係との決まり: docs/recorder-api.md
globalThis.KIKIMIMI_CONFIG = Object.freeze({
  // 速記係（この PC の中だけ）。変えるときは manifest.json の host_permissions も合わせる。
  RECORDER_BASE: "http://127.0.0.1:8765",

  // --- ページを読む ---
  POLL_MS: 300, // Meet のページを読む間隔
  TITLE_WAIT_MS: 4000, // 退出ボタンが出てから、会議名が出るのを待つ上限（記録しない会議を見分けるため）
  LEAVE_GONE_MS: 3000, // 退出ボタンがこの間ずっと無ければ、通話から出たとみなす

  // --- 話している人 ---
  SPEAKERS_REPEAT_MS: 2000, // 誰かが話している間は、顔ぶれが変わらなくてもこの間隔で送る
  SPEAKING_HOLD_MS: 600, // 話している印が一瞬消えても、この間は話しているとみなす（ちらつき止め）
  ALWAYS_LIT_MS: 10000, // 2 枠以上が全部この間ずっと「話している」なら、その見分け方は壊れているとみなして使わない
  STUCK_LIT_MS: 90000, // ある枠がこの間ずっと途切れずに「話している」なら、話している印ではなく飾り（ピン留めの縁取りなど）とみなし、暗くなるまでその枠を使わない

  // --- 参加者 ---
  PARTICIPANTS_DEBOUNCE_MS: 1000, // 顔ぶれが変わってから、落ち着くのを待って送る

  // --- 読めない状態の知らせ（/api/health） ---
  HEALTH_AFTER_MS: {
    no_speaker_indicator: 120000, // 枠が 2 つ以上あるのに、この間、枠の「話している」印を信じられる見分け方が無い
    no_participant_names: 30000, // 参加者の名前が 1 つも読めない
    no_self_name: 60000, // 自分の表示名が読めない
  },
  HEALTH_REPEAT_MS: 300000, // 同じ知らせを送り直す間隔

  // --- 速記係とのやりとり ---
  HEARTBEAT_MS: 10000, // 通話中、content script から service worker へ「まだ通話中」を知らせる間隔
  FETCH_TIMEOUT_MS: 3000, // 速記係への 1 回の送信の待ち時間の上限
  RETRY_MS: 5000, // 速記係に繋がらなかったあと、次に試すまでの間
});
