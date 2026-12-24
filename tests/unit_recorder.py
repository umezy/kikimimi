"""速記係の中の決まりだけを試す（音の装置も文字起こしのモデルも使わない。数秒で終わる）。

  python tests/unit_recorder.py

- 名前: 「話している」印が発言の大部分（7 割以上）に重なったときだけ、その人の名前を付ける
- 装置: 会議の途中で Windows の既定の出力装置が変わったら、相手の音を取る装置を替える
- 書き方: ページのボタンで選んだ「会議」「雑談」を会議ごとに覚え、連絡係の知らせに出す
- 間隔: ページのボタンで選んだ「15 秒」「30 秒」「60 秒」を会議ごとに覚え、連絡係が次の知らせから使う
- ボタン: ページの「始めて」で仮の名前の会議が始まり、記録中には始まり直さず、会議名はあとから入る
- 手で始めた会議: 名前が来なくても注意を出さず、だれも話さない時間が続いたら終える
- 要点: セッションが書く 3 つの部品（now.md・todo.md・past.md）から notes.md を組み立てる
- 過去の会議: 一覧・議事録の無い会議・前回の同じ会議からの持ち越し・言葉で探す
- メモと注意: ページのメモが記録に 1 行で入り、音が取れていないときは連絡係が知らせる
- よそのサイトのページからの知らせは断る
- チャット: 連絡係が、会議のチャットの欄を読む回にだけ印を付ける（初め・間隔が過ぎたあと・最後）
- 予定表: 手で始める会議に付けてきた「招かれていた人」を、会議に入っている人とは分けて残す
- 聞き直し: 会議のあとに音を同じ区切りで文字にし直して並べ、選んだ行だけを直した記録を作る（元の記録と要点には触らない）
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from recorder import meeting as M  # noqa: E402
from recorder.config import Config  # noqa: E402


class FakeVad:
    def accept_waveform(self, x):
        pass

    def empty(self):
        return True

    def flush(self):
        pass


class FakeEngine:
    def new_vad(self):
        return FakeVad()

    def state(self):  # /api/status が見る
        return ""


class World:
    """偽の Windows: 既定の出力装置と、開いた装置の記録。"""

    def __init__(self):
        self.output = "SpeakerA"
        self.mic = "MicA"
        self.broken: set[str] = set()  # 開くと失敗する装置
        self.opened: list[str] = []
        self.now_open: list[str] = []


def fake_source(world: World):
    class Src:
        def __init__(self, kind, on_chunk, device=""):
            self.kind, self.want, self.device_name = kind, device, ""

        def start(self):
            name = self.want or (world.mic if self.kind == "mic" else world.output)
            if name in world.broken:
                raise RuntimeError(f"開けない: {name}")
            self.device_name = name
            world.opened.append(f"{self.kind}:{name}")
            world.now_open.append(f"{self.kind}:{name}")

        def stop(self):
            if self.device_name:
                world.now_open.remove(f"{self.kind}:{self.device_name}")
                self.device_name = ""

    return Src


def new_meeting(world: World, participants=("Aさん", "Bさん", "Cさん"), **cfg) -> M.Meeting:
    M.LiveSource = fake_source(world)
    M.default_output_id = lambda: world.output
    M.OUTPUT_CHECK_SEC = 0.05
    M.OUTPUT_RETRY_SEC = 0.1
    c = Config(meetings_dir=Path(tempfile.mkdtemp(prefix="kikimimi-unit-")), self_name="鈴木", **cfg)
    return M.Meeting(c, FakeEngine(), {"platform": "meet", "code": "tst", "participants": list(participants)})


def wait_for(cond, sec=3.0) -> bool:
    end = time.time() + sec
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def health(m: M.Meeting) -> list[str]:
    f = m.dir / "health.jsonl"
    return [json.loads(x)["problem"] for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


results: list[tuple[bool, str]] = []


def ok(cond: bool, what: str) -> None:
    results.append((bool(cond), what))
    print(("OK  " if cond else "NG  ") + what)


def test_names() -> None:
    m = new_meeting(World())
    # A さんの印: 10.0〜12.0 秒。B さんの印: 20.0〜20.6 秒（相づち）
    for t, names in ((10000, ["Aさん"]), (12000, []), (20000, ["Bさん"]), (20600, []), (30000, ["鈴木"]), (31000, [])):
        m.on_speakers(t, names)
    ok(m.name_for_others(10100, 12200) == "Aさん", "印が発言のほとんどに重なる → その人")
    ok(m.name_for_others(10900, 11300) == "Aさん", "短い発言でも、印が出ていればその人")
    ok(m.name_for_others(19000, 27000) == "相手", "8 秒の発言に 0.6 秒の相づちの印だけ → 「相手」")
    ok(m.name_for_others(30000, 31000) == "相手", "自分の印しか無い → 「相手」")
    ok(m.name_for_others(50000, 52000) == "相手", "印が無い → 「相手」")
    m.end()
    m = new_meeting(World(), participants=("鈴木", "Aさん"))
    ok(m.name_for_others(50000, 52000) == "Aさん", "相手が 1 人だけなら、印が無くてもその人")
    m.end()


def test_follow() -> None:
    w = World()
    m = new_meeting(w)
    ok(w.now_open == ["mic:MicA", "loopback:SpeakerA"], "始まりは、既定のマイクと出力")
    m.audio_warning = True
    w.mic = "SpeakerAMic"  # 既定のマイクも一緒に変わった、という意地悪
    w.output = "USB"
    ok(wait_for(lambda: m.devices["others"] == "USB"), "既定の出力が変わったら、相手の音の装置も替わる")
    ok(w.now_open == ["mic:MicA", "loopback:USB"], "前の装置は閉じ、マイクは会議の始まりと同じ物のまま")
    ok(not m.audio_warning, "「相手の音が取れていません」は消える")
    ok(json.loads((m.dir / "meeting.json").read_text(encoding="utf-8"))["devices"]["others"] == "USB", "meeting.json の装置も替わる")
    ok(health(m) == ["others_device_changed"], "health.jsonl に、替えたことが 1 行だけ残る")

    w.output = ""
    time.sleep(0.2)
    ok(w.now_open == ["mic:MicA", "loopback:USB"], "出力装置が 1 つも無い間は、何もしない")
    n = len(w.opened)
    w.output = "USB"
    ok(wait_for(lambda: len(w.opened) == n + 2), "同じ装置が戻ってきたときも、開き直す")

    w.broken = {"BT"}
    w.output = "BT"
    ok(wait_for(lambda: "others_device_error" in health(m)), "新しい装置を開けないときは、失敗を残す")
    time.sleep(0.4)
    ok(health(m).count("others_device_error") == 1, "試し直しを繰り返しても、同じ失敗は 1 回だけ書く")
    ok("mic:MicA" in w.now_open, "その間も、マイクは録れている")
    w.broken = set()
    ok(wait_for(lambda: m.devices["others"] == "BT"), "開けるようになったら替わる")

    m.end()
    n = len(w.opened)
    w.output = "SpeakerA"
    time.sleep(0.2)
    ok(w.now_open == [] and len(w.opened) == n, "会議が終わったら、閉じたまま")

    w = World()
    m = new_meeting(w, loopback_device="USB")
    w.output = "BT"
    time.sleep(0.2)
    ok(w.now_open == ["mic:MicA", "loopback:USB"], "設定で装置を決めているときは、既定が変わっても替えない")
    m.end()


def test_mode() -> None:
    from recorder import server as S
    from recorder.watch import watch

    class Eng(FakeEngine):
        def acquire(self):
            pass

        release = acquire

    w = World()
    first = new_meeting(w)  # 音の装置を偽物に差し替える
    first.end()
    S.Engine = lambda cfg: Eng()
    st = S.State(first.cfg, None)
    mode = lambda m: json.loads((m.dir / "meeting.json").read_text(encoding="utf-8"))["mode"]
    out: list[str] = []

    m = st.start({"platform": "meet", "code": "a", "title": "定例"})
    ok(mode(m) == "meeting", "何も選ばなければ、会議")
    import builtins

    real, builtins.print = builtins.print, lambda *a, **k: out.append(" ".join(map(str, a)))
    try:
        th = threading.Thread(target=watch, args=(st.cfg.meetings_dir, 0.1), daemon=True)
        th.start()
        wait_for(lambda: out)
        time.sleep(0.2)
        st.set_mode(m.dir.name, "chat")
        wait_for(lambda: any("なった" in x for x in out))
        m.add_utterance("others", 1, 3, "こんにちは")
        wait_for(lambda: any("記録 +1" in x for x in out))
        st.set_mode("", "meeting")
        wait_for(lambda: any("戻った" in x for x in out))
        st.set_mode(m.dir.name, "chat")
        time.sleep(1.2)
        st.end("a")
        th.join(5)
    finally:
        builtins.print = real
    f = m.dir.name
    want = [f"会議が始まった {f}（定例）", f"雑談モードになった {f}", f"記録 +1 行（1〜1 行目） {f} 雑談モード\n[00:01] 相手: こんにちは", f"会議モードに戻った {f}", f"雑談モードになった {f}", f"会議が終わった {f} 雑談モード"]
    ok(out == want, "途中で替えると、連絡係がすぐ知らせ、雑談の間は行の最後に付く" + ("" if out == want else f"\n    {out}"))
    ok(mode(m) == "chat", "終わっても、選んだ書き方が残る")

    st.set_mode("", "chat")
    ok(mode(m) == "chat" and st.next_mode == "chat", "会議の外で選ぶと、次の会議の分になる")
    m2 = st.start({"platform": "meet", "code": "b"})
    ok(mode(m2) == "chat" and st.next_mode == "meeting", "次の会議は雑談で始まり、その次は会議に戻る")
    ok(st.set_mode(f, "meeting") and mode(m) == "meeting" and mode(m2) == "chat", "前の会議の書き方だけを替えられる")
    ok(not st.set_mode("../" + f, "chat") and not st.set_mode("無い", "chat"), "会議のフォルダでない名前は断る")
    m3 = st.start({"platform": "other", "code": "c", "mode": "chat"})
    ok(mode(m3) == "chat", "手で始めるときは、始める知らせに書き方を入れられる")
    st.end("c")


def test_watch_text() -> None:
    """連絡係の「記録 +N 行」の知らせに、増えた行が載る。長すぎるときと、書いている途中の行は載せない。"""
    import builtins
    import tempfile

    from recorder import watch as W

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = root / "2026-01-01_0000_test"
        d.mkdir()
        (d / "meeting.json").write_text(json.dumps({"title": "試し", "mode": "meeting"}, ensure_ascii=False), encoding="utf-8")
        (root / "latest.json").write_text(json.dumps({"recording": True, "folder": d.name}), encoding="utf-8")
        rec = d / "record.txt"
        out: list[str] = []
        real, builtins.print = builtins.print, lambda *a, **k: out.append(" ".join(map(str, a)))
        try:
            th = threading.Thread(target=W.watch, args=(root, 0.1), daemon=True)
            th.start()
            wait_for(lambda: out)
            rec.write_text("[00:01] Aさん: 一つ目\n[00:05] Bさん: 二つ目\n[00:09] Aさん: 書いている途", encoding="utf-8")
            wait_for(lambda: len(out) >= 2)
            long = [f"[01:{i:02d}] Aさん: " + "長い話" * 20 for i in range(40)]
            with rec.open("a", encoding="utf-8") as f:
                f.write("中\n" + "\n".join(long) + "\n")
            wait_for(lambda: len(out) >= 3)
            with rec.open("a", encoding="utf-8") as f:
                f.write("[02:00] Bさん: 最後\n")
            (d / "ended").write_text("", encoding="utf-8")
            th.join(5)
        finally:
            builtins.print = real
    n = d.name
    want = [
        f"会議が始まった {n}（試し）",
        f"記録 +2 行（1〜2 行目） {n}\n[00:01] Aさん: 一つ目\n[00:05] Bさん: 二つ目",
        f"記録 +41 行（3〜43 行目） {n}\n{W.LONG}",
        f"記録 +1 行（44〜44 行目） {n}\n[02:00] Bさん: 最後",
        f"会議が終わった {n}",
    ]
    ok(out == want, "連絡係の知らせに増えた行が載り、長すぎる分と書いている途中の行は載せない" + ("" if out == want else f"\n    {out}"))
    ok(sum(len(x) for x in long) > W.MAX_TEXT, "長い分は、上限より長い")


def test_watch_chat() -> None:
    """会議のチャットの欄を読む回にだけ、「記録 +N 行」の行の最後に印が付く。"""
    import builtins

    from recorder import watch as W

    c = W.CHAT
    ok(W._chat_mark(None, 0.0, 100.0, False) == ("", 0.0) and W._chat_mark(None, 0.0, 100.0, True) == ("", 0.0), "間隔を渡さなければ、印は付かない（前のまま）")
    ok(W._chat_mark(120, 0.0, 100.0, False) == (c, 220.0), "会議の初めの知らせには付き、次は間隔のあと")
    ok(W._chat_mark(120, 220.0, 130.0, False) == ("", 220.0) and W._chat_mark(120, 220.0, 219.9, False) == ("", 220.0), "間隔の途中の知らせには付かない")
    ok(W._chat_mark(120, 220.0, 220.0, False) == (c, 340.0), "間隔が過ぎたあとの知らせに付く")
    ok(W._chat_mark(120, 220.0, 130.0, True) == (c, 250.0), "会議の最後の知らせには、間隔の途中でも付く")
    ok(W._chat_mark(0, 0.0, 100.0, False) == (c, 100.0) and W._chat_mark(0, 100.0, 100.5, False) == (c, 100.5), "間隔が 0 なら、毎回付く")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = root / "2026-01-01_0000_test"
        d.mkdir()
        (d / "meeting.json").write_text(json.dumps({"title": "試し", "mode": "chat"}, ensure_ascii=False), encoding="utf-8")
        (root / "latest.json").write_text(json.dumps({"recording": True, "folder": d.name}), encoding="utf-8")
        rec = d / "record.txt"
        out: list[str] = []
        real, builtins.print = builtins.print, lambda *a, **k: out.append(" ".join(map(str, a)))
        try:
            th = threading.Thread(target=W.watch, args=(root, 0.1), kwargs={"chat_every": 60}, daemon=True)
            th.start()
            wait_for(lambda: out)
            rec.write_text("[00:01] Aさん: 一つ目\n", encoding="utf-8")
            wait_for(lambda: len(out) >= 2)
            with rec.open("a", encoding="utf-8") as f:
                f.write("[00:05] Bさん: 二つ目\n")
            wait_for(lambda: len(out) >= 3)
            with rec.open("a", encoding="utf-8") as f:
                f.write("[00:09] Aさん: 最後\n")
            (d / "ended").write_text("", encoding="utf-8")
            th.join(5)
        finally:
            builtins.print = real
    n = d.name
    want = [
        f"会議が始まった {n}（試し） 雑談モード",
        f"記録 +1 行（1〜1 行目） {n} 雑談モード{c}\n[00:01] Aさん: 一つ目",
        f"記録 +1 行（2〜2 行目） {n} 雑談モード\n[00:05] Bさん: 二つ目",
        f"記録 +1 行（3〜3 行目） {n} 雑談モード{c}\n[00:09] Aさん: 最後",
        f"会議が終わった {n} 雑談モード",
    ]
    ok(out == want, "連絡係は、初めと最後の知らせにだけ印を付ける（雑談モードの印のあと）" + ("" if out == want else f"\n    {out}"))


def test_every() -> None:
    """要点のページで選んだ間隔が会議ごとに残り、連絡係は、動かし直さなくても次の知らせから使う。"""
    import builtins
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from recorder import server as S
    from recorder import watch as W

    ok(W._every({}, 60, 30) == 60, "meeting.json を書いている途中に当たったら、間隔は前のまま")
    ok(W._every({"mode": "chat"}, 60, 30) == 30, "間隔が選ばれていない会議では、--every を使う（古い速記係の会議も）")
    ok(W._every({"every": 15}, 60, 30) == 15 and W._every({"every": "15"}, 60, 30) == 30 and W._every({"every": 0}, 60, 30) == 30, "選ばれていればその間隔。数でない物と 0 は使わない")

    class Eng(FakeEngine):
        def acquire(self):
            pass

        release = acquire

    first = new_meeting(World())  # 音の装置を偽物に差し替える
    first.end()
    S.Engine = lambda cfg: Eng()
    st = S.State(first.cfg, None)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(st))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(**kw) -> int:
        try:
            return urllib.request.urlopen(urllib.request.Request(base + "/api/meeting/every", json.dumps(kw).encode("utf-8")), timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    live = lambda folder="": json.loads(urllib.request.urlopen(base + "/api/live" + (f"/{folder}" if folder else ""), timeout=5).read())["every"]
    saved = lambda m: json.loads((m.dir / "meeting.json").read_text(encoding="utf-8")).get("every")

    ok(live() == 30, "何も選ばなければ、ページは 30 秒を選んだ見た目")
    ok([post(folder="", every=v) for v in (20, "15", True, None)] == [400] * 4 and live() == 30, "3 つのほかの値は断る")
    ok(post(folder="", every=60) == 200 and live() == 60, "会議の前に選べる")
    m = st.start({"platform": "meet", "code": "a", "title": "定例"})
    ok(saved(m) == 60 and live() == 60 and st.next_every is None, "会議の前に選んだ間隔で、次の会議が始まる")
    ok(post(folder="無い会議", every=15) == 404 and saved(m) == 60, "いまの会議でない名前は断る")
    ok(post(folder=m.dir.name, every=15) == 200 and saved(m) == 15 and live() == 15, "会議の途中で替えられる")
    st.end("a")
    ok(live() == 30 and post(folder=m.dir.name, every=60) == 200 and live() == 60, "終わった会議が出ている間に押すと、次の会議の分になる")
    ok(saved(m) == 15 and live(m.dir.name) == 15, "終わった会議には、その会議で最後に使った間隔が残る")
    m2 = st.start({"platform": "meet", "code": "b"})
    st.end("b")
    m3 = st.start({"platform": "meet", "code": "c", "every": 99})
    ok(saved(m2) == 60 and saved(m3) is None and live() == 30, "効くのは次の 1 つの会議だけで、その次は 30 秒に戻る")

    out: list[tuple[float, str]] = []
    real, builtins.print = builtins.print, lambda *a, **k: out.append((time.time(), " ".join(map(str, a))))
    count = lambda: sum(x.startswith("記録 +") for _, x in out)
    try:
        th = threading.Thread(target=W.watch, args=(st.cfg.meetings_dir, 60), daemon=True)
        th.start()
        wait_for(lambda: out)
        m3.add_utterance("others", 1, 2, "一つ目")
        time.sleep(2.2)
        slow = count()
        st.set_every("", 1)
        ok_fast = wait_for(lambda: count() == 1)
        st.set_every("", 60)
        time.sleep(1.2)
        m3.add_utterance("others", 3, 4, "二つ目")
        time.sleep(2.2)
        again = count()
        st.end("c")
        th.join(5)
    finally:
        builtins.print = real
        srv.shutdown()
    ok(slow == 0 and ok_fast, "途中で短くすると、動いている連絡係が、溜まっていた行をすぐ知らせる")
    ok(again == 1 and count() == 2, "途中で長くすると、次の知らせまでの間が空く。会議の最後の行は、間隔の途中でも知らせる")
    ok(len(out) == 4, "間隔を替えたこと自体は、知らせない" + f"\n    {out}" * (len(out) != 4))


def test_invited() -> None:
    """予定表で招かれていた人は meeting.json に残すが、会議に入っている人としては数えない。"""
    w = World()
    new_meeting(w).end()  # 音の装置を偽物に差し替える
    c = Config(meetings_dir=Path(tempfile.mkdtemp(prefix="kikimimi-unit-")), self_name="鈴木")
    m = M.Meeting(c, FakeEngine(), {"platform": "other", "code": "other:9", "title": "週次定例", "participants": [], "invited": ["Aさん", " Bさん ", "a@example", "", 3, "Aさん", "長" * 41]})
    info = json.loads((m.dir / "meeting.json").read_text(encoding="utf-8"))
    ok(info.get("invited") == ["Aさん", "Bさん"], "招かれていた人の名前だけを残す（メールアドレス・空・文字でない物・同じ名前・長すぎる物は外す）")
    ok(m.participants == [] and m.status()["participants"] == 0, "招かれていた人は、会議に入っている人に数えない")
    one = M.Meeting(c, FakeEngine(), {"platform": "other", "code": "other:10", "title": "1on1", "invited": ["Aさん"]})
    ok(one.name_for_others(0, 1000) == "相手", "招かれていた人が 1 人でも、相手の行にその人の名前は付けない")
    ok(M.invited_names([f"{i}さん" for i in range(30)]) == [f"{i}さん" for i in range(M.INVITED_MAX)] and M.invited_names("Aさん") == [], "人数は上限まで。一覧でない物は空にする")
    plain = M.Meeting(c, FakeEngine(), {"platform": "other", "code": "other:11", "title": "試し"})
    ok("invited" not in json.loads((plain.dir / "meeting.json").read_text(encoding="utf-8")), "付けてこなければ、項目を作らない")
    for x in (m, one, plain):
        x.end()


def test_button() -> None:
    """要点のページの「始めて」ボタン。押すと始まり、会議用のセッションにそれと分かる形で届き、会議名はあとから入る。"""
    import builtins
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from recorder import server as S
    from recorder import watch as W

    class Eng(FakeEngine):
        held = 0

        def acquire(self):
            Eng.held += 1

        def release(self):
            Eng.held -= 1

    first = new_meeting(World())  # 音の装置を偽物に差し替える
    first.end()
    S.Engine = lambda cfg: Eng()
    root = Path(tempfile.mkdtemp(prefix="kikimimi-unit-"))
    st = S.State(Config(meetings_dir=root), None)
    old = _folder(root, "2026-01-05_1000_other", "週次定例", "# 週次定例\n\n## ToDo\n\n- 見積もりを出す\n")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(st))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def post(path: str, origin: str = "", **kw) -> tuple[int, dict]:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(kw).encode("utf-8"), {"Origin": origin} if origin else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, {}

    status = lambda: json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
    saved = lambda d: json.loads((root / d / "meeting.json").read_text(encoding="utf-8"))
    out: list[str] = []
    real, builtins.print = builtins.print, lambda *a, **k: out.append(" ".join(map(str, a)))
    try:
        before = status()["watched"]
        th = threading.Thread(target=W.watch, args=(root, 60), kwargs={"port": port}, daemon=True)
        th.start()
        seen = wait_for(lambda: status()["watched"])
        far = post("/api/meeting/start", origin="https://evil.example", by="button")[0]
        post("/api/meeting/mode", folder="", mode="chat")
        code, r = post("/api/meeting/start", origin=f"http://127.0.0.1:{port}", by="button")
        name = r["folder"]
        again = [post("/api/meeting/start", by="button")[1]["folder"] for _ in range(2)]
        wait_for(lambda: out)
        info = saved(name)
        named = post("/api/meeting/info", folder=name, title=" 週次  定例\n", invited=["Aさん", "b@example"])
        same = post("/api/meeting/info", folder=name, title="週次定例")
        lost = [post("/api/meeting/info", folder=f, title="x")[0] for f in ("", old.name, "..")]
        kept = post("/api/meeting/info", folder=name)[1]
        after = saved(name)
        post("/api/meeting/end", code=info["code"])
        th.join(5)
        held, over = Eng.held, status()["watched"]
        st.start({"platform": "meet", "code": "abc", "title": "Meet の会議"})
        meet = post("/api/meeting/start", by="button")[1]["folder"]
        meet_code = st.meeting.code
        st.end("abc")
        st.watch_t = time.time() - S.WATCHED_SEC
        gone = status()["watched"]
    finally:
        builtins.print = real
        srv.shutdown()
    ok(not before and seen and not over and not gone, "連絡係が会議を待っている間だけ、ページは「Claude が待っている」とみなす")
    ok(far == 403, "よそのサイトのページからは、ボタンの代わりに始められない")
    ok(code == 200 and name.endswith("_other") and info["by"] == "button" and info["title"].startswith("会話 ") and info["code"].startswith("other:") and info["mode"] == "chat", "押すと、仮の名前と、ページで選んだ書き方で始まる" + f"\n    {info}")
    ok(again == [name, name] and held == 0, "記録中にもう 1 度押しても、いまの会議のまま")
    ok(out and out[0] == f"会議が始まった {name}（{info['title']}） ボタンで始めた 雑談モード", "ボタンで始まったことが、会議用のセッションに届く" + f"\n    {out[:1]}")
    ok(named[1]["title"] == "週次 定例" and named[1]["invited"] == ["Aさん"] and named[1]["previous"] is None, "会議名と招かれていた人を、あとから入れられる" + f"\n    {named}")
    ok(same[1]["previous"]["folder"] == old.name and "見積もり" in same[1]["previous"]["text"], "入れた名前と同じ前回の会議があれば、持ち越す物が返る")
    ok(lost == [404] * 3 and kept["title"] == "週次定例" and after["title"] == "週次定例" and after["invited"] == ["Aさん"], "ほかの会議の名前は変えない。空の名前では上書きしない")
    ok(meet.endswith("_meet") and meet_code == "abc", "アドオンで始まった会議の最中に押しても、その会議を終わらせない")


def test_manual() -> None:
    from recorder import server as S

    class Eng(FakeEngine):
        def acquire(self):
            pass

        release = acquire

    w = World()
    first = new_meeting(w)  # 音の装置を偽物に差し替える
    for i in range(3):
        first.add_utterance("others", i * 2, i * 2 + 1, "こんにちは")
    ok(first.name_warning and "no_names" in health(first), "アドオンの会議は、名前の無い相手の発言が 3 つ続いたら注意を出す")
    first.end()
    S.Engine = lambda cfg: Eng()
    st = S.State(first.cfg, None)

    m = st.start({"platform": "other", "code": "other:1", "title": "試し"})
    for i in range(3):
        m.add_utterance("others", i * 2, i * 2 + 1, "こんにちは")
    ok(m.manual and not m.name_warning and "no_names" not in health(m), "手で始めた会議は、名前が来なくても注意を出さない")
    ok(st.meeting.status()["manual"] is True, "手で始めた会議かどうかが、状態に出る")
    ok(not st.end_if_idle() and not m.ended, "話したばかりなら、終えない")
    m.last_voice_t = time.time() - st.cfg.manual_idle_end_min * 60 - 1
    ok(st.end_if_idle() and m.ended and "idle_end" in health(m), "だれも話さない時間が続いたら、手で始めた会議を終える")
    ok((m.dir / "ended").exists() and not st.end_if_idle(), "終えると「終わった」の合図を置き、2 度は終えない")

    m2 = st.start({"platform": "meet", "code": "b"})
    m2.last_voice_t = time.time() - st.cfg.manual_idle_end_min * 60 - 1
    ok(not m2.manual and not st.end_if_idle() and not m2.ended, "アドオンの会議は、静かでも終えない（終わりの知らせが来るため）")
    st.end("b")

    ok(S.addons(st.cfg) == {"meet": True, "discord": False}, "Meet の会議のフォルダがあれば、Meet 用の拡張が入っているとみなす")
    empty = Config(meetings_dir=Path(tempfile.mkdtemp(prefix="kikimimi-unit-")), discord_client_id="1")
    ok(S.addons(empty) == {"meet": False, "discord": True}, "設定に Discord の開発者アプリがあれば、Discord のアドオンが入っているとみなす")

    st.cfg.manual_idle_end_min = 0
    m3 = st.start({"platform": "other", "code": "other:2"})
    m3.last_voice_t = time.time() - 86400
    ok(not st.end_if_idle() and not m3.ended, "設定が 0 なら、手で始めた会議も終えない")
    st.end("other:2")


def _folder(root: Path, name: str, title: str, minutes: str | None = None, lines: int = 0, ended: bool = True, **info) -> Path:
    d = root / name
    d.mkdir(parents=True)
    date = name[:10]
    (d / "meeting.json").write_text(json.dumps({"title": title, "started_at": f"{date}T10:00:00", "mode": "meeting", **info}, ensure_ascii=False), encoding="utf-8")
    (d / "record.txt").write_text("".join(f"[00:{i:02d}] Aさん: 発言 {i}\n" for i in range(lines)), encoding="utf-8")
    if minutes is not None:
        (d / "minutes.md").write_text(minutes, encoding="utf-8")
    if ended:
        (d / "ended").write_text("ended\n", encoding="utf-8")
    return d


def test_notes_parts() -> None:
    """要点の部品から notes.md を組み立てる。ここまでの話は、足した順の逆（新しい順）に並べる。"""
    from recorder import notes as N

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = _folder(root, "2026-01-05_1000_meet", "定例", ended=False)
        ok(N.compose(d) is None and not N.sync(d) and not (d / "notes.md").exists(), "部品が無い会議には、notes.md を作らない")
        (d / "notes.md").write_text("# 前の作りで書いた要点\n", encoding="utf-8")
        ok(not N.sync(d) and (d / "notes.md").read_text(encoding="utf-8").startswith("# 前の作り"), "部品が無ければ、直に書かれた notes.md に触らない")

        (d / "now.md").write_text("**いまは A の話。** Aさんが説明している。\n", encoding="utf-8")
        ok(N.sync(d), "部品ができたら、notes.md を組み立てる")
        text = (d / "notes.md").read_text(encoding="utf-8")
        ok(text == "# 定例 の要点 - 2026-01-05\n\n## いま話していること\n\n**いまは A の話。** Aさんが説明している。\n", "題と日付は meeting.json から付け、まだ無い節は出さない" + ("" if text.startswith("# 定例") else f"\n    {text!r}"))
        ok(not N.sync(d), "部品が変わっていなければ、書き直さない")

        (d / "todo.md").write_text("- [ ] 資料を送る · Aさん · 1/9\n\n決まったこと: まだ無し\n", encoding="utf-8")
        with (d / "past.md").open("a", encoding="utf-8") as f:
            f.write("\n### 一つ目の話\n\n一つ目の本文。\n")
            f.write("\n### 二つ目の話\n\n二つ目の本文。\n\n```\n### 囲みの中は見出しにしない\n```\n")
        ok(N.sync(d), "部品が変わったら、組み立て直す")
        text = (d / "notes.md").read_text(encoding="utf-8")
        pos = [text.find(x) for x in ("## いま話していること", "## やること・決まったこと", "## ここまでの話（新しい順）", "### 二つ目の話", "### 囲みの中", "### 一つ目の話")]
        ok(all(a >= 0 for a in pos) and pos == sorted(pos), "節はいま・やること・ここまでの順で、話題は新しい順に並ぶ" + ("" if pos == sorted(pos) else f"\n    {pos}"))
        ok(len(N.topics((d / "past.md").read_text(encoding="utf-8"))) == 2, "コードの囲みの中の ### では、話題を分けない")

        info = json.loads((d / "meeting.json").read_text(encoding="utf-8"))
        (d / "meeting.json").write_text(json.dumps({**info, "mode": "chat"}, ensure_ascii=False), encoding="utf-8")
        ok(N.sync(d) and "## 作ってみたいと出た物" in (d / "notes.md").read_text(encoding="utf-8"), "雑談モードでは、やることの節の見出しが替わる")


def test_history() -> None:
    """過去の会議: 一覧・議事録の無い会議・前回の同じ会議からの持ち越し・言葉で探す。"""
    import builtins

    from recorder import history as H
    from recorder import watch as W

    minutes = (
        "# 定例 議事録（2026-01-05 10:00〜10:30）\n\n## 概要\n予算の話をした。\n\n## 決定事項\n- 予算は据え置き\n\n"
        "## ToDo\n| 担当 | 内容 | 期限 | 根拠 |\n|---|---|---|---|\n| Aさん | 見積もりを送る | 1/9 | [05:10] |\n\n"
        "## 保留事項\n- 会場をどこにするか\n\n## 要確認事項\n- なし\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        today = time.strftime("%Y-%m-%d")
        old = _folder(root, "2026-01-05_1000_meet", "定例", minutes, lines=40)
        _folder(root, "2026-01-06_1000_meet", "別の会議", "# 別の会議 議事録\n\n## ToDo\n| 担当 | 内容 | 期限 | 根拠 |\n|---|---|---|---|\n\n## 保留事項\nなし\n", lines=12)
        _folder(root, f"{today}_0900_other", "議事録の無い会議", lines=8)
        _folder(root, f"{today}_0930_other", "短すぎる会議", lines=2)
        now = _folder(root, f"{today}_1000_meet", "定例 ", lines=3, ended=False)

        rows = H.list_meetings(root)
        ok([r["folder"] for r in rows] == sorted((p.name for p in root.iterdir()), reverse=True), "一覧は新しい順")
        ok(rows[0]["ended"] is False and rows[-1]["minutes"] is True and rows[-1]["lines"] == 40, "一覧に、記録中か・議事録があるか・行数が出る")
        ok([r["title"] for r in H.no_minutes(root)] == ["議事録の無い会議"], "議事録の無い会議は、終わっていて、発言が 5 行以上ある物だけ" + f"\n    {H.no_minutes(root)}" * (len(H.no_minutes(root)) != 1))

        prev = H.previous(root, now.name, "定例 ")
        ok(prev and prev["folder"] == old.name and prev["date"] == "2026-01-05", "同じ名前の前回の会議を見つける（前後の空白は無視）")
        ok(prev and "見積もりを送る" in prev["text"] and "会場をどこにするか" in prev["text"] and "予算は据え置き" not in prev["text"] and "|---" not in prev["text"], "持ち越すのは ToDo と保留事項だけ" + ("" if prev else "\n    None"))
        ok(H.previous(root, now.name, "別の会議") is None, "前回の ToDo も保留も空なら、持ち越さない")
        ok(H.previous(root, now.name, "初めての会議") is None and H.previous(root, old.name, "定例") is None, "同じ名前の前回が無ければ、何も返さない")
        ok(len(H.carry_over("## ToDo\n" + "- 長いやること\n" * 300)) < H.CARRY_MAX + 60, "長い持ち越しは、上限で切る")

        out: list[str] = []
        real, builtins.print = builtins.print, lambda *a, **k: out.append(" ".join(map(str, a)))
        try:
            (root / "latest.json").write_text(json.dumps({"recording": True, "folder": now.name}), encoding="utf-8")
            th = threading.Thread(target=W.watch, args=(root, 0.1), daemon=True)
            th.start()
            wait_for(lambda: out)
            (now / "ended").write_text("", encoding="utf-8")
            th.join(5)
        finally:
            builtins.print = real
        ok(out and out[0].startswith(f"会議が始まった {now.name}（定例 ）\n前回（2026-01-05・{old.name}）の議事録から:\n【ToDo】") and "見積もりを送る" in out[0], "会議が始まった知らせに、前回の持ち越しが続く" + ("" if out else "\n    知らせが無い"))

        hits = H.find(root, "見積もり　ａさん")
        ok(len(hits) == 1 and hits[0]["folder"] == old.name and hits[0]["file"] == "minutes.md", "言葉をいくつか書くと全部が入った行だけを返し、全角・半角は区別しない" + f"\n    {hits}" * (len(hits) != 1))
        ok(len(H.find(root, "発言", per_meeting=3)) == 3 * 4 + 2 and H.find(root, "どこにも無い言葉") == [] and H.find(root, " ") == [], "1 つの会議から返す行には上限があり、無ければ空")


def test_mark_and_warn() -> None:
    """ページのメモが記録に 1 行で入る。相手の音が届かないときは注意を残し、連絡係が知らせる。"""
    import builtins

    from recorder import watch as W

    w = World()
    m = new_meeting(w, participants=(), )
    m.t0 -= 65
    line = m.add_mark("  ここ大事。\n あとで確かめる  ")
    ok(line.startswith("[01:0") and line.endswith(f"{M.MARK_NAME}: ここ大事。 あとで確かめる"), "メモは、押した時刻と印の名前で 1 行になる（改行はつめる）" + f"\n    {line}" * (M.MARK_NAME not in line))
    ok(m.add_mark("").endswith(f"{M.MARK_NAME}: （印だけ）") and m.lines == 2, "何も書かずに押すと、印だけの行になる")
    rec = [json.loads(x) for x in (m.dir / "record.jsonl").read_text(encoding="utf-8").splitlines()]
    ok([r["stream"] for r in rec] == ["mark", "mark"] and (m.dir / "record.txt").read_text(encoding="utf-8").count("\n") == 2, "メモは発言と別の種類で残る")
    voice = m.last_voice_t
    m.add_mark("x")
    ok(m.last_voice_t == voice, "メモは発言に数えない（終え忘れの確認を延ばさない）")
    ages = m.audio_ages()
    ok(ages == {"mic": None, "others": None}, "音が 1 度も届いていなければ、印は「まだ」")
    m.workers["others"].last_audio_t = time.time() - 12
    ok(11 < m.audio_ages()["others"] < 14 and "audio" in m.status(), "最後に音が届いてからの秒数が、状態に出る")

    out: list[str] = []
    real, builtins.print = builtins.print, lambda *a, **k: out.append(" ".join(map(str, a)))
    try:
        (m.cfg.meetings_dir / "latest.json").write_text(json.dumps({"recording": True, "folder": m.dir.name}), encoding="utf-8")
        m.log_health("no_names", "始まる前からあった物")
        th = threading.Thread(target=W.watch, args=(m.cfg.meetings_dir, 0.1), daemon=True)
        th.start()
        wait_for(lambda: out)
        time.sleep(0.3)
        for i in range(3):
            m.add_utterance("mic", 70 + i, 71 + i, "聞こえますか")
        ok("others_silent" not in health(m), "相手の音が届いたばかりなら、注意を残さない")
        m.workers["others"].last_audio_t = time.time() - M.OTHERS_SILENT_SEC - 5
        m.others_opened_t = time.time() - M.OTHERS_SILENT_SEC - 5
        m.add_utterance("mic", 80, 81, "もしもし")
        m.add_utterance("mic", 82, 83, "もしもし")
        ok(health(m).count("others_silent") == 1, "自分の発言が続いているのに相手の音が 2 分届かなければ、注意を 1 回だけ残す")
        m.log_health("asr_error", "1 回目")
        m.log_health("asr_error", "2 回目")
        wait_for(lambda: sum(x.startswith("注意:") for x in out) >= 2)
        time.sleep(1.2)
        m.end()
        th.join(5)
    finally:
        builtins.print = real
    warns = [x for x in out if x.startswith("注意:")]
    ok(len(warns) == 2 and W.WARN["others_silent"] in warns[0] and m.dir.name in warns[0] and W.WARN["asr_error"] in warns[1], "連絡係は、ユーザーが動かないと直らない注意だけを、同じ物は 1 回だけ知らせる" + f"\n    {warns}" * (len(warns) != 2))
    ok(not any("no_names" in x or "始まる前" in x for x in out), "連絡係を途中から動かしたときは、それより前の注意を知らせない")


def test_origin() -> None:
    from recorder import server as S

    ok(not S.foreign_origin("") and not S.foreign_origin("http://127.0.0.1:8765") and not S.foreign_origin("http://localhost:8765"), "Origin の無い知らせと、この PC のページからの知らせは受ける")
    ok(not S.foreign_origin("chrome-extension://abcdefghijklmnop") and not S.foreign_origin("https://meet.google.com"), "Meet 用の拡張からの知らせは受ける")
    ok(S.foreign_origin("https://example.com") and S.foreign_origin("null") and S.foreign_origin("http://127.0.0.1.example.com"), "よそのサイトのページからの知らせは断る")
    ok(not S.foreign_host("") and not S.foreign_host("127.0.0.1:8765") and not S.foreign_host("localhost:8765") and not S.foreign_host("[::1]:8765"), "この PC を指す名前で開いたときは受ける")
    ok(S.foreign_host("example.com:8765") and S.foreign_host("127.0.0.1.example.com") and S.foreign_host("192.168.0.5:8765"), "ほかの名前で開かれたときは断る（名前をこの PC に向け直したページ）")


def test_recheck() -> None:
    import numpy as np
    import soundfile as sf

    from recorder import history as H
    from recorder import recheck as R

    root = Path(tempfile.mkdtemp(prefix="kikimimi-recheck-"))
    cfg = Config(meetings_dir=root)
    d = root / "2026-12-18_1400_meet"
    d.mkdir()
    t0 = 1_800_000_000_250
    said = [("mic", 1.2, 3.0, "鈴木", "来週の提例は水曜に"), ("others", 3.1, 5.0, "佐藤", "はい、わかりました"), ("mark", 6.0, 6.0, M.MARK_NAME, "あとで確認"),
            ("others", 7.0, 9.0, "佐藤", "資料は富久間に"), ("others", 9.2, 9.9, "佐藤", "うん")]
    rows = [{"start_ms": t0 + int(a * 1000), "end_ms": t0 + int(b * 1000), "stream": k, "name": n, "text": x} for k, a, b, n, x in said]
    (d / "record.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    (d / "record.txt").write_text("".join(f"[00:{int(a):02d}] {n}: {x}\n" for _, a, _, n, x in said), encoding="utf-8")
    (d / "meeting.json").write_text(json.dumps({"title": "定例", "t0_ms": t0}), encoding="utf-8")
    (d / "minutes.md").write_text("# 定例 議事録\n提例は水曜\n", encoding="utf-8")
    (d / "notes.md").write_text("提例は水曜\n", encoding="utf-8")
    # 音の代わりに、何秒目かが分かる値を入れておく（文字にする役が、渡された音の位置を確かめられるように）
    ramp = np.repeat(np.arange(110, dtype=np.float32) / 200, M.SR // 10)
    for k in ("mic", "others"):
        sf.write(str(d / f"{k}.flac"), ramp, M.SR, format="FLAC")
    before = {f: (d / f).read_bytes() for f in ("record.txt", "record.jsonl", "notes.md", "meeting.json")}

    texts = ["来週の定例は、水曜に", "はい、わかりました。", "資料はフィグマに", ""]
    heard: list[tuple[float, float]] = []
    loads: list[int] = []
    langs: list[tuple[str, str]] = []

    class Rec:
        def create_stream(self):
            class S:
                def set_option(self, k, v):
                    langs.append((k, v))

                def accept_waveform(self, sr, x):
                    heard.append((round(float(x[0]) * 20, 1), round(len(x) / sr, 1)))
                    self.result = type("T", (), {"text": "language Japanese<asr_text>" + texts[len(heard) - 1]})()

            return S()

        def decode_stream(self, s):
            pass

    def load(_cfg):
        loads.append(1)
        return Rec()

    def stopped(f) -> str:
        try:
            f()
        except R.Stop as e:
            return str(e)
        return ""

    ok("終わっていない" in stopped(lambda: R.recheck(cfg, d.name, load, lambda p: False)), "聞き直しは、会議が終わるまで始めない")
    (d / "ended").write_text("ended\n", encoding="utf-8")
    ok("無い" in stopped(lambda: R.recheck(cfg, "../" + d.name, load)), "会議のフォルダの外は読まない")

    # 記録の途中では、モデルを持たずに待つ
    busy = [True, True, False]
    R.WAIT_SEC = 0
    with socket.socket() as free:  # 本物の聞き直しが動いていても試せるように、空いている番号を使う
        free.bind(("127.0.0.1", 0))
        R.LOCK_PORT = free.getsockname()[1]
    first = R._only_one()
    ok("ほかの会議" in stopped(lambda: R.recheck(cfg, d.name, load, lambda p: False)) and not loads, "聞き直しは、同時に 1 つだけ動く")
    first.close()
    out = R.recheck(cfg, d.name, load, lambda p: busy.pop(0) if busy else False).read_text(encoding="utf-8")
    ok(not busy and len(loads) == 1, "別の会議を記録している間は、終わるまで待ってからモデルを読み込む")
    ok([h[0] for h in heard] == [0.8, 2.7, 6.6, 9.1], f"発言の位置の音を、前後に少し足して渡す（隣の発言には掛からない）{heard}")
    ok("1 [00:01] 鈴木:\n    会議中: 来週の提例は水曜に\n    聞き直し: 来週の定例は、水曜に\n" in out, "違う行は、会議中と聞き直しを並べる")
    ok("2 [00:03] 佐藤: はい、わかりました\n3 [00:06] " in out and "違う行は 2 / 5" in out, "句読点だけの違いは 1 行で出し、メモの行も番号に数える")
    ok(set(langs) == {("language", "Japanese")}, "聞き直しは日本語に決めて文字にする（決めないと相づちが中国語になる）")
    ok(R._same("うん", "ふん。") and R._same("はあ", "はい。"), "相づちどうしの違いは、違いに数えない")
    ok(not R._same("何それ", "なぜ。") and not R._same("うん", "うん、送ります"), "中身のある言葉が入る行は、違いに数える")
    ok(R.NO_TEXT in out.splitlines()[-1], "聞き直しで文字にならなかった行は、そう書く")

    # 途中で止まっていたら、続きから
    done = (d / "recheck.jsonl").read_text(encoding="utf-8").splitlines()
    (d / "recheck.jsonl").write_text("\n".join(done[:2]) + "\n" + done[2][:9], encoding="utf-8")
    heard.clear()
    texts[:] = texts[2:]
    ok(R.recheck(cfg, d.name, load, lambda p: False).read_text(encoding="utf-8") == out and len(heard) == 2, "途中で止まっていたら、残りだけを聞き直す")
    for k in ("mic", "others"):
        (d / f"{k}.flac").unlink()
    ok(R.recheck(cfg, d.name, load, lambda p: False).exists() and len(heard) == 2, "全部済んでいれば、音が消えたあとでも並べ直せる")

    # 直す
    fix = d / "fix.txt"
    fix.write_text("1 =\n3 あ\n5 =\n9 い\n4\n1 う\n", encoding="utf-8")
    msg = stopped(lambda: R.apply(cfg, d.name))
    ok(all(f"{i} 行目" in msg for i in range(2, 7)) and "1 行目" not in msg and not (d / R_FIXED).exists(), "直し方の書き間違い（メモの行・聞き直しの無い行・無い番号・形・2 回）を全部挙げ、何も書かない" + f"\n{msg}")
    fix.write_text("# 直す行\n1 =\n4 資料は Figma に # 資料の表記\n", encoding="utf-8")
    R.apply(cfg, d.name)
    fixed = (d / R_FIXED).read_text(encoding="utf-8")
    ok(fixed == "[00:01] 鈴木: 来週の定例は、水曜に\n[00:03] 佐藤: はい、わかりました\n[00:06] ★メモ: あとで確認\n[00:07] 佐藤: 資料は Figma に\n[00:09] 佐藤: うん\n", "選んだ行だけを直し、ほかの行・時刻・名前・行の数は元のまま")
    listed = (d / "fixes.md").read_text(encoding="utf-8")
    ok("2 / 5 行" in listed and "- 1 [00:01] 鈴木: 来週の提例は水曜に\n  → 来週の定例は、水曜に（聞き直し）" in listed and "（資料の表記）" in listed, "直した所の一覧に、行番号・前・後・根拠が載る")
    ok({f: (d / f).read_bytes() for f in before} == before and "提例" in (d / "minutes_before_recheck.md").read_text(encoding="utf-8"), "会議中の記録と要点は変えず、直す前の議事録の写しを残す")
    (d / "minutes.md").write_text("# 定例 議事録\n定例は水曜\n", encoding="utf-8")
    R.apply(cfg, d.name)
    ok("提例" in (d / "minutes_before_recheck.md").read_text(encoding="utf-8"), "もう 1 度直しても、初めの議事録の写しを上書きしない")
    ok("[00:01] 鈴木: 来週の定例は、水曜に" in H.around(d, 1, 0) and [h["file"] for h in H.find(root, "Figma")] == [R_FIXED], "直した記録があれば、議事録の時刻を押したときと言葉の検索は、そちらを読む")

    # t0_ms を書いていない前の会議
    (d / "meeting.json").write_text("{}", encoding="utf-8")
    ok(0 <= R.start_of(d, R.read_lines(d)) - t0 <= 200, "音の先頭の時刻が書かれていない会議では、記録の行から求める")


def test_page_safety() -> None:
    """ほかの人が書いた文字（会議名・名前・チャット）が、要点のページで動かないか。置き場の外を読ませないか。"""
    import hashlib
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from recorder import models as MD
    from recorder import server as S

    bad = ["# 定例<img src=x onerror=alert(1)> の要点", "<script>alert(1)</script>", "<div onclick=alert(1)>\n\n中身\n\n</div>", "- **<b onmouseover=alert(1)>名前**", "| a |\n|---|\n| <svg onload=alert(1)> |"]
    out = "".join(S.to_html(b) for b in bad)
    ok(not any(tag in out for tag in ("<img", "<script", "<div", "<b ", "<svg")) and "&lt;img src=x" in out and "中身" in out, "会議名やチャットの中の HTML は、文字のまま出る" + f"\n    {out}")
    links = ["[押す](javascript:alert(1))", "[押す](JaVaScript:alert(1))", "[押す](java\\script:alert(1))", "[押す](&#106;avascript:alert(1))", "[押す](data:text/html,x)", "![絵](file:///C:/x)", "[押す][a]\n\n[a]: javascript:alert(1)"]
    out = "".join(S.to_html(x) for x in links)
    ok("href" not in out and "src=" not in out and "押す" in out, "Web のページを指さないリンクは、文字だけになる" + f"\n    {out}")
    good = S.to_html("> 💬 **鈴木** a<br>💬 **佐藤** b < c & d\n\n[出どころ](https://example.com/?a=1&b=2)\n\n| 左 | 右 |\n|---|--:|\n| 1 | 2 |\n\n`<br>`")
    ok("a<br" in good and "b &lt; c &amp; d" in good and 'href="https://example.com/?a=1&amp;b=2"' in good and "<table>" in good and "<code>&lt;br&gt;</code>" in good, "改行・Web のリンク・表は、これまでどおり出る" + f"\n    {good}")

    root = Path(tempfile.mkdtemp(prefix="kikimimi-safe-"))
    cfg = Config(meetings_dir=root / "meetings")
    d = cfg.meetings_dir / "2026-12-18_1400_meet"
    d.mkdir(parents=True)
    (d / "meeting.json").write_text(json.dumps({"title": "定例<img src=x>"}, ensure_ascii=False), encoding="utf-8")
    (root / "minutes.md").write_text("外の物", encoding="utf-8")
    (root / "meeting.json").write_text("{}", encoding="utf-8")
    refused = ["", ".", "..", ".. ", "../meetings", "a/b", "a\\b", "\\\\evil.example\\share", "//evil.example/share", "C:", "C:/x", "x:y", "a\0b"]
    ok(all(S.meeting_dir(cfg, f) is None for f in refused) and S.meeting_dir(cfg, d.name) == d, "会議のフォルダの名前でない物は、ディスクを見る前に断る")

    st = S.State(cfg, None)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(st))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def get(path: str, **head) -> tuple[int, str, dict]:
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, headers={k.replace("_", "-"): v for k, v in head.items()}), timeout=5) as r:
                return r.status, r.read().decode("utf-8"), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, "", {}

    try:
        ok(all("外の物" not in get("/api/live/" + p)[1] and json.loads(get("/api/live/" + p)[1])["folder"] == "" for p in ("..", "%2E%2E", "..%2F", "%5C%5Cevil.example%5Cshare")), "要点の口は、置き場の外を読まない")
        ok(all(get(p)[0] == 404 for p in ("/api/text/../minutes", "/api/text/%2E%2E/minutes", "/api/record/..?at=1", "/api/record/%5C%5Cevil.example%5Cshare?at=1")), "議事録と記録の口も、置き場の外を読まない")
        ok(json.loads(get("/api/live/" + d.name)[1])["title"] == "定例<img src=x>", "名前が正しければ、これまでどおり読める")
        far = {"Sec_Fetch_Site": "cross-site"}
        ok([get(p, **far)[0] for p in ("/api/meetings", "/api/live", "/api/text/" + d.name + "/notes")] == [403] * 3 and get("/api/meetings", Sec_Fetch_Site="same-origin")[0] == 200, "よそのサイトのページからは、会議の中身を読めない")
        ok([get(p, **far)[0] for p in ("/", "/list", "/m/" + d.name, "/api/status")] == [200] * 4, "ページは、ほかの所のリンクからも開ける（拡張が見る /api/status も）")
        for p in ("/", "/list"):
            _, html, head = get(p)
            csp = head.get("Content-Security-Policy", "")
            nonce = csp.partition("'nonce-")[2].partition("'")[0]
            ok(len(nonce) > 16 and html.count("<script") == 1 and f'<script nonce="{nonce}">' in html and "connect-src 'self'" in csp and nonce not in get(p)[2]["Content-Security-Policy"], f"{p} で動くのは、ページに元からあるスクリプトだけ（合い言葉は毎回変わる）")
    finally:
        srv.shutdown()

    src = root / "src.bin"
    src.write_bytes(b"model")
    MD._download(src.as_uri(), root / "good.bin", hashlib.sha256(b"model").hexdigest())
    try:
        MD._download(src.as_uri(), root / "bad.bin", "0" * 64)
        stopped = False
    except SystemExit:
        stopped = True
    ok((root / "good.bin").read_bytes() == b"model" and stopped and not (root / "bad.bin").exists() and not list(root.glob("*.part")), "取ったモデルの中身が違えば、置かずに止まる")


R_FIXED = "record_fixed.txt"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # 出力をファイルに流しても、絵文字で止まらないように
    # 名前を付けると、その試しだけを動かす（例: python tests/unit_recorder.py watch_text every）
    every = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    picked = [globals()["test_" + n] for n in sys.argv[1:]] or every
    for test in picked:
        test()
    bad = [w for good, w in results if not good]
    print(f"{len(results) - len(bad)} / {len(results)} 通った")
    sys.exit(1 if bad else 0)
