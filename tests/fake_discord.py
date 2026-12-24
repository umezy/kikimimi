"""Discord のアドオン（recorder/discord_rpc.py）の試し。本物の Discord の代わりに、偽の連携口（名前付きパイプ）を立てて知らせを流す。

  python tests/fake_discord.py unit                 アドオンだけを、偽の速記係につないで試す（音もモデルも使わない。30 秒ほど）
  python tests/fake_discord.py drive <台本のフォルダ>  本物の速記係（serve --test-audio）を偽の連携口につなぎ、通しで試す

drive の台本のフォルダは、tests/fake_meet.py make で作った物（mic.wav・others.wav・timeline.json）。
drive は速記係を 127.0.0.1:8799 で立て、会議のフォルダを <台本のフォルダ>/meetings に作る。終わったら
python tests/fake_meet.py check <会議のフォルダ> <台本のフォルダ> で名前を数える（drive の最後にも自動で数える）。

偽の連携口は、本物で見た形をまねる: 通話に入った直後の GET_CHANNEL は参加者 0 人で返し、
SPEAKING_START / STOP には user_id だけを入れる。本物の Discord・本物のトークンには触らない。
"""
from __future__ import annotations

import asyncio
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

PIPE = r"\\.\pipe\kikimimi-fake-discord-ipc-0"
PIPE_PREFIX = r"\\?\pipe\kikimimi-fake-discord-ipc-"
if os.name != "nt":  # Mac では Unix ソケット
    PIPE_PREFIX = os.path.join(tempfile.mkdtemp(prefix="kikimimi-"), "discord-ipc-")
    PIPE = PIPE_PREFIX + "0"
# 設定に Discord の開発者アプリが無い PC でも試せるように、無ければ偽の ID を入れて速記係を動かす
SERVE = """
import sys
from recorder import __main__, config
load = config.load
def with_id():
    c = load()
    c.discord_client_id, c.discord_client_secret = c.discord_client_id or "1", c.discord_client_secret or "s"
    return c
config.load = with_id
sys.exit(__main__.main(sys.argv[1:]))
"""
GUILD = {"id": "900", "name": "テストの鯖"}


def use_fake_pipe_and_token() -> Path:
    """アドオンが本物の Discord と本物のトークンに触らないように、偽の連携口と使い捨てのトークンを指す。"""
    tmp = Path(tempfile.mkdtemp(prefix="kikimimi-fake-discord-"))
    tok = tmp / "token.json"
    tok.write_text(json.dumps({"access_token": "fake", "refresh_token": "fake", "expires_at": int(time.time()) + 30 * 86400}), encoding="utf-8")
    os.environ["KIKIMIMI_DISCORD_PIPE"] = PIPE_PREFIX
    os.environ["KIKIMIMI_DISCORD_TOKEN"] = str(tok)
    return tok


def user(uid: str, nick: str, username: str) -> dict:
    return {"id": uid, "nick": nick, "username": username}


class Proto(asyncio.Protocol):
    def __init__(self, fake: "FakeDiscord"):
        self.fake = fake
        self.buf = b""

    def connection_made(self, transport):
        self.transport = transport

    def data_received(self, data: bytes):
        self.buf += data
        while len(self.buf) >= 8:
            op, n = struct.unpack("<II", self.buf[:8])
            if len(self.buf) < 8 + n:
                return
            body = json.loads(self.buf[8 : 8 + n].decode("utf-8"))
            self.buf = self.buf[8 + n :]
            self.fake.on_frame(self, op, body)

    def connection_lost(self, exc):
        if self.fake.conn is self:
            self.fake.conn = None

    def send(self, op: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.transport.write(struct.pack("<II", op, len(body)) + body)


class FakeDiscord:
    """偽の Discord の PC 版。join / leave / speak / drop で、本物が送る知らせをまねる。"""

    def __init__(self, me: dict):
        self.me = me
        self.servers = []
        self.conn: Proto | None = None
        self.channels: dict[str, dict] = {}  # ID → {"name", "type", "guild_id", "members": [user]}
        self.current: str | None = None
        self.fresh = False  # 入った直後（GET_CHANNEL を 0 人で返す）
        self.subs: set[tuple[str, str]] = set()
        self.calls: list[str] = []

    async def serve(self) -> None:
        loop = asyncio.get_running_loop()
        if os.name == "nt":
            self.servers = await loop.start_serving_pipe(lambda: Proto(self), PIPE)
        else:
            self.servers = [await loop.create_unix_server(lambda: Proto(self), PIPE)]

    def stop_serving(self) -> None:
        for s in self.servers:
            s.close()
        if os.name != "nt":
            Path(PIPE).unlink(missing_ok=True)  # Unix ソケットは、閉じてもファイルが残る
        self.servers = []
        self.drop()

    def drop(self) -> None:
        if self.conn:
            self.conn.transport.close()
            self.conn = None

    def _vs(self, u: dict) -> dict:
        return {"nick": u["nick"], "mute": False, "voice_state": {}, "user": {"id": u["id"], "username": u["username"], "global_name": u["nick"]}}

    def _channel(self, cid: str) -> dict:
        ch = self.channels[cid]
        members = [] if (self.fresh and cid == self.current) else ch["members"]
        self.fresh = False
        out = {"id": cid, "name": ch["name"], "type": ch["type"], "voice_states": [self._vs(u) for u in members]}
        if ch.get("guild_id"):
            out["guild_id"] = ch["guild_id"]
        return out

    def on_frame(self, p: Proto, op: int, body: dict) -> None:
        if op == 0:
            self.conn = p
            p.send(1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "config": {"environment": "fake"}, "user": self.me}})
            return
        cmd, nonce = body.get("cmd"), body.get("nonce")
        self.calls.append(cmd + (" " + body["evt"] if body.get("evt") else ""))
        args = body.get("args") or {}
        data: dict | None = {}
        if cmd == "AUTHENTICATE":
            data = {"user": {"id": self.me["id"], "username": self.me["username"], "global_name": self.me["nick"]}, "scopes": ["rpc", "rpc.voice.read", "identify"]}
        elif cmd == "SUBSCRIBE":
            self.subs.add((body["evt"], args.get("channel_id", "")))
            data = {"evt": body["evt"]}
        elif cmd == "UNSUBSCRIBE":
            self.subs.discard((body["evt"], args.get("channel_id", "")))
            data = {"evt": body["evt"]}
        elif cmd == "GET_SELECTED_VOICE_CHANNEL":
            data = self._channel(self.current) if self.current else None
        elif cmd == "GET_CHANNEL":
            data = self._channel(args["channel_id"])
        elif cmd == "GET_GUILD":
            data = GUILD
        p.send(1, {"cmd": cmd, "evt": body.get("evt"), "nonce": nonce, "data": data})

    def _event(self, evt: str, data: dict, channel_id: str = "") -> None:
        if self.conn and (evt, channel_id) in self.subs:
            self.conn.send(1, {"cmd": "DISPATCH", "evt": evt, "data": data})

    def add_channel(self, cid: str, name: str, type_: int, members: list[dict], guild: bool) -> None:
        self.channels[cid] = {"name": name, "type": type_, "members": list(members), "guild_id": GUILD["id"] if guild else None}

    def join(self, cid: str) -> None:
        self.current, self.fresh = cid, True
        self._event("VOICE_CHANNEL_SELECT", {"channel_id": cid, "guild_id": self.channels[cid].get("guild_id")})

    def after_join(self) -> None:
        # 本物は、受け始めた直後に自分の VOICE_STATE_CREATE を送ってくる
        self._event("VOICE_STATE_CREATE", {**self._vs(self.me), "channel_id": self.current}, self.current)

    def member_join(self, u: dict) -> None:
        self.channels[self.current]["members"].append(u)
        self._event("VOICE_STATE_CREATE", {**self._vs(u), "channel_id": self.current}, self.current)

    def leave(self) -> None:
        self.current = None
        self._event("VOICE_CHANNEL_SELECT", {"channel_id": None, "guild_id": None})

    def speak(self, uid: str, on: bool) -> None:
        self._event("SPEAKING_START" if on else "SPEAKING_STOP", {"user_id": uid}, self.current)


# ---------- unit: アドオンだけ ----------
class FakeMeeting:
    def __init__(self, info: dict):
        self.info = dict(info)
        self.code = info["code"]
        self.ended = False
        self.speakers: list[list[str]] = []
        self.participants: list[list[str]] = []

    def on_speakers(self, t, names):
        self.speakers.append(list(names))

    def on_participants(self, t, names, self_name=""):
        self.participants.append(list(names))

    def update_info(self, **kw):
        self.info.update(kw)

    def log_health(self, problem, detail=""):
        pass


class FakeState:
    def __init__(self):
        self.meeting: FakeMeeting | None = None
        self.log: list[str] = []

    def start(self, info):
        m = self.meeting
        if m and not m.ended and m.code == info["code"]:
            return m
        if m and not m.ended:
            m.ended = True
        self.meeting = FakeMeeting(info)
        self.log.append(f"start {info['code']} {info['title']}")
        return self.meeting

    def end(self, code):
        m = self.meeting
        if not m or m.ended or code != m.code:
            return False
        m.ended = True
        self.log.append(f"end {code}")
        return True

    def current(self, code):
        m = self.meeting
        return m if m and not m.ended and m.code == code else None


async def wait_for(cond, timeout: float, what: str) -> None:
    t = time.monotonic()
    while not cond():
        if time.monotonic() - t > timeout:
            raise AssertionError(f"{timeout} 秒待っても来ない: {what}")
        await asyncio.sleep(0.05)


async def unit() -> int:
    use_fake_pipe_and_token()
    from recorder import discord_rpc as d
    from recorder.config import Config

    d.RETRY_SEC, d.LOST_GRACE_SEC, d.REQUERY_SEC, d.HEARTBEAT_SEC = 0.5, 3, 0.5, 1.0
    me = user("1", "Suzuki Taro", "suzuki")  # Discord の表示名は設定の self_name と違う
    a, b, a2, dm = user("2", "Aさん", "a_user"), user("3", "Bさん", "b_user"), user("4", "Aさん", "a_other"), user("5", "Dさん", "d_user")
    fake = FakeDiscord(me)
    fake.add_channel("100", "作業部屋", 2, [me, a, b], guild=True)
    fake.add_channel("200", "", 1, [me, dm], guild=False)
    await fake.serve()
    state = FakeState()
    watcher = d.DiscordWatcher(Config(discord_client_id="1", discord_client_secret="s", self_name="鈴木"), state)
    task = asyncio.create_task(watcher.run_forever())
    ok = 0

    def check(cond: bool, what: str) -> None:
        nonlocal ok
        print(("OK " if cond else "NG ") + what, flush=True)
        if not cond:
            raise AssertionError(what)
        ok += 1

    try:
        await wait_for(lambda: watcher.status == "connected", 10, "つながる")
        check(state.log == [], "通話にいないあいだは会議を始めない")

        fake.join("100")
        await wait_for(lambda: state.meeting is not None, 5, "会議が始まる")
        fake.after_join()
        m = state.meeting
        check(m.code == "discord:100" and m.info["platform"] == "discord", "code は discord:<チャンネルの ID>・platform は discord")
        check(m.info["title"] == "テストの鯖 / 作業部屋", f"会議名はサーバー名 / チャンネル名（{m.info['title']}）")
        check(m.info["self"] == "鈴木" and m.info["url"] == "https://discord.com/channels/900/100", "自分の名前は設定の self_name にそろえる・URL")
        await wait_for(lambda: m.participants and set(m.participants[-1]) >= {"Aさん", "Bさん"}, 5, "入った直後の 0 人を、問い合わせ直しで補う")
        check(True, f"参加者を問い合わせ直しで補った（{m.participants[-1]}）")
        check(m.info["participants"] == m.participants[-1], "会議の情報（meeting.json）の参加者も書き直す")
        check("鈴木" in m.participants[-1] and "Suzuki Taro" not in m.participants[-1], "参加者の欄の自分も設定の名前（Discord の表示名ではない）")

        fake.speak("2", True)
        await asyncio.sleep(2.3)
        fake.speak("2", False)
        await asyncio.sleep(0.3)
        check(m.speakers[0] == ["Aさん"] and m.speakers[-1] == [] and m.speakers.count(["Aさん"]) >= 2, f"話している間は 1 秒おきに伝え直し、止んだら空を送る（{m.speakers}）")
        n = len(m.speakers)
        fake.speak("1", True)
        await asyncio.sleep(0.3)
        fake.speak("1", False)
        check(len(m.speakers) == n, "自分の「話し始めた」は伝えない（自分の声はマイクの行になる）")

        fake.member_join(a2)
        await asyncio.sleep(0.3)
        check("Aさん (a_other)" in m.participants[-1], f"同じ名前の人が来たら、後ろにユーザー名を足す（{m.participants[-1]}）")

        fake.join("200")
        await wait_for(lambda: state.meeting is not m, 5, "別の通話へ移ると新しい会議")
        m2 = state.meeting
        check(m.ended and state.log[-2] == "end discord:100", "前の会議は終わる")
        check(m2.info["title"] == "Discord の DM 通話", f"DM の相手が分からないうちは仮の会議名（{m2.info['title']}）")
        await wait_for(lambda: m2.info["title"] == "DM Dさん", 5, "DM の会議名を相手の名前に直す")
        check(True, "DM の会議名を、問い合わせ直しで「DM Dさん」に直した")

        fake.drop()
        await wait_for(lambda: watcher.status == "disconnected", 5, "切れたことに気づく")
        await wait_for(lambda: watcher.status == "in_call", 10, "つなぎ直す")
        check(state.meeting is m2 and not m2.ended, "つなぎ直して同じ通話にいれば、同じ会議のまま続ける")

        fake.leave()
        await wait_for(lambda: m2.ended, 5, "通話から出ると会議が終わる")
        check(state.log[-1] == "end discord:200", "通話から出たら会議を終える")

        fake.join("100")
        await wait_for(lambda: state.meeting is not m2 and state.meeting.code == "discord:100", 5, "また入る")
        m3 = state.meeting
        fake.stop_serving()
        t = time.monotonic()
        await wait_for(lambda: m3.ended, 10, "Discord が落ちたまま戻らないと会議を閉じる")
        check(time.monotonic() - t >= 2.5, f"Discord が落ちても {d.LOST_GRACE_SEC} 秒は会議を閉じずに待つ")
        stray_sound_checks(check)
        print(f"\nすべて通った（{ok} 件）", flush=True)
        return 0
    except AssertionError as e:
        print(f"\n止まった: {e}\n偽の連携口が受けた問い合わせ: {fake.calls}", flush=True)
        return 1
    finally:
        task.cancel()
        fake.stop_serving()


def stray_sound_checks(check) -> None:
    """速記係の名前付け（Meeting.add_utterance）を、音も装置も使わずに直接呼ぶ。"""
    import threading

    from recorder.config import Config
    from recorder.meeting import Meeting

    def meeting(platform: str) -> Meeting:
        m = Meeting.__new__(Meeting)  # 音の装置を開かないように、__init__ を通さずに作る
        m.cfg = Config(self_name="鈴木")
        m.info = {"platform": platform}
        m.t0 = 1000.0
        m.lock = threading.Lock()
        m.speakers, m.participants, m.self_display = [], ["鈴木"], "鈴木"
        m.others_segments_without_names, m.name_warning, m.lines = 0, False, 0
        m.workers, m.devices, m.others_opened_t = {}, {}, 1000.0  # 相手の音が届いているかの確かめ（add_utterance が見る）
        m.mic_line_times, m.silent_warned_t = [], 0.0
        m.dir = Path(tempfile.mkdtemp(prefix="kikimimi-stray-"))
        return m

    def lines(m: Meeting) -> list[str]:
        f = m.dir / "record.txt"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []

    m = meeting("discord")
    m.add_utterance("others", 0.46, 1.0, "うん")  # 入ったときの効果音（本物の通話で見た長さ）
    check(lines(m) == [] and (m.dir / "skipped.jsonl").exists(), "Discord: 誰も話していない時の 1 秒より短い相手の音は書かず、skipped.jsonl に残す")
    m.add_utterance("others", 3.0, 5.0, "こんにちは聞こえますか")
    check(len(lines(m)) == 1, "Discord: 1 秒以上の相手の音は、話している人がいなくても書く")
    m.speakers.append((int((m.t0 + 8.0) * 1000), ["Aさん"]))
    m.add_utterance("others", 8.2, 8.6, "はい")
    check(lines(m)[-1].endswith("Aさん: はい"), "Discord: 短くても「話している人」がいれば書く")
    m.add_utterance("mic", 10.0, 10.4, "うん")
    check(lines(m)[-1].endswith("鈴木: うん"), "Discord: 自分の短い声（マイクの行）は書く")
    m2 = meeting("meet")
    m2.add_utterance("others", 0.46, 1.0, "うん")
    check(len(lines(m2)) == 1, "Meet: 短い相手の音もいままでどおり書く")


# ---------- drive: 本物の速記係と通しで ----------
def get_status(port: int) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as r:
        return json.loads(r.read())


async def drive(script_dir: Path) -> int:
    port = 8799
    tl = json.loads((script_dir / "timeline.json").read_text(encoding="utf-8"))
    names = sorted({it["name"] for it in tl})
    self_name = "鈴木"
    users = {n: user(str(10 + i), n, f"user{i}") for i, n in enumerate(names)}
    me = users[self_name]
    fake = FakeDiscord(me)
    fake.add_channel("777", "定例", 2, list(users.values()), guild=True)
    await fake.serve()
    meetings = script_dir / "meetings"
    use_fake_pipe_and_token()
    env = dict(os.environ, PYTHONUTF8="1")
    proc = subprocess.Popen(
        [sys.executable, "-c", SERVE, "serve", "--test-audio", str(script_dir), "--port", str(port), "--meetings-dir", str(meetings)],
        cwd=str(REPO), env=env,
    )
    try:
        for _ in range(100):
            await asyncio.sleep(0.2)
            try:
                if get_status(port).get("discord") == "connected":
                    break
            except OSError:
                pass
        else:
            print("速記係が偽の連携口につながらない")
            return 1
        fake.join("777")
        for _ in range(100):
            await asyncio.sleep(0.05)
            st = get_status(port)
            if st.get("recording"):
                break
        t0 = time.time()
        fake.after_join()
        print("会議が始まった:", st.get("folder"), flush=True)
        events = sorted([(it["start"], users[it["name"]]["id"], True) for it in tl] + [(it["end"], users[it["name"]]["id"], False) for it in tl])
        for at, uid, on in events:
            await asyncio.sleep(max(0.0, t0 + at - time.time()))
            fake.speak(uid, on)
        await asyncio.sleep(max(0.0, t0 + tl[-1]["end"] + 3.0 - time.time()))
        fake.leave()
        for _ in range(600):
            await asyncio.sleep(0.5)
            if not get_status(port).get("recording"):
                break
        folder = meetings / st["folder"]
        print("会議が終わった。名前を数える:", flush=True)
        subprocess.run([sys.executable, str(REPO / "tests" / "fake_meet.py"), "check", str(folder), str(script_dir)], check=False)
        return 0
    finally:
        proc.terminate()
        fake.stop_serving()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "unit":
        raise SystemExit(asyncio.run(unit()))
    if sys.argv[1] == "drive":
        raise SystemExit(asyncio.run(drive(Path(sys.argv[2]))))
    print(__doc__)
