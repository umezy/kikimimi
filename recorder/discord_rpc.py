"""Discord のアドオン。Discord の PC 版の連携口（RPC）から、通話の出入り・参加者・話している人を受け取り、速記係に伝える。

設計は docs/discord.md。速記係（python -m recorder serve）の中で、別のスレッドとして動く。
設定に discord_client_id が無ければ動かない。

  - 通話に入った        → 会議を始める（platform は discord、code は discord:<チャンネルの ID>）
  - 別の通話へ移った    → 前の会議を終え、新しい会議を始める
  - 通話から出た        → 会議を終える
  - 参加者が増えた・減った → 参加者を伝える（一度でも見えた人を全部）
  - 話し始めた・話し終えた → いま話している人（自分は除く）を伝える。誰かが話している間は 2 秒おきにも

連携口とのやり取りは自分で書く（外の部品は使わない）。Windows の名前付きパイプ \\\\?\\pipe\\discord-ipc-0〜9 につなぐ。
Mac では、同じ番号の Unix ソケット（$TMPDIR/discord-ipc-0〜9 など。https://docs.discord.com/developers/topics/rpc ）につなぐ。
トークンは %USERPROFILE%\\.kikimimi\\discord_token.json（scripts/discord_rpc_probe.py と同じ形）。

試しのときだけ使う環境変数（tests/fake_discord.py が使う）:
  KIKIMIMI_DISCORD_PIPE    つなぐ名前付きパイプ（Mac では Unix ソケット）の名前の頭（既定 \\\\?\\pipe\\discord-ipc-）
  KIKIMIMI_DISCORD_TOKEN   トークンのファイル
"""
from __future__ import annotations

import asyncio
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import config
from .config import Config

SCOPES = ["rpc", "rpc.voice.read"]
TOKEN_URL = "https://discord.com/api/oauth2/token"
REDIRECT_URI = "http://127.0.0.1"
OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 3, 4
VOICE_EVENTS = ["VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP"]
CHANNEL_DM, CHANNEL_GROUP = 1, 3

RETRY_SEC = 5  # 連携口につながらないとき・切れたときに、つなぎ直すまで
LOST_GRACE_SEC = 30  # 通話の途中で連携口が切れたとき、会議を閉じずに待つ時間
NOT_AUTHORIZED_WAIT_SEC = 300  # 許可が無いときに、次に試すまで
AUTHORIZE_EVERY_SEC = 3600  # 許可の画面を出すのは、この間に 1 回まで
HEARTBEAT_SEC = 2.0  # 誰かが話している間、話している人を伝え直す間隔（速記係は 3 秒で途切れたとみなす）
REQUERY_SEC = 2.0  # 通話に入ってから、参加者をもう一度問い合わせるまで（入った瞬間は 0 人で返るため）


def pipe_prefix() -> str:
    default = r"\\?\pipe\discord-ipc-"
    if os.name != "nt":  # Discord が置き場を決める順（公式の資料のとおり）
        base = next((os.environ[k] for k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP") if os.environ.get(k)), "/tmp")
        default = os.path.join(base, "discord-ipc-")
    return os.environ.get("KIKIMIMI_DISCORD_PIPE") or default


async def open_pipe(protocol, path: str):
    loop = asyncio.get_running_loop()
    if os.name == "nt":
        return await loop.create_pipe_connection(protocol, path)
    return await loop.create_unix_connection(protocol, path)


def token_path() -> Path:
    p = os.environ.get("KIKIMIMI_DISCORD_TOKEN")
    return Path(p) if p else config.HOME / "discord_token.json"


def log(msg: str) -> None:
    print(f"[discord] {time.strftime('%H:%M:%S')} {msg}", flush=True)


class NotRunning(Exception):
    """Discord の PC 版が動いていない（連携口が無い）。"""


class NotAuthorized(Exception):
    """許可が無い・通らない。"""


class RpcError(Exception):
    pass


class Rpc:
    """連携口とのやり取り。読むのは 1 つの係（_reader）だけで、問い合わせの返事は待っている所へ、知らせは events へ渡す。"""

    def __init__(self) -> None:
        self.reader: asyncio.StreamReader | None = None
        self.transport = None
        self.waiting: dict[str, asyncio.Future] = {}
        self.events: asyncio.Queue = asyncio.Queue()
        self.closed = asyncio.Event()
        self.close_reason = ""
        self.task: asyncio.Task | None = None

    async def connect(self) -> int:
        for i in range(10):
            reader = asyncio.StreamReader()
            try:
                transport, _ = await open_pipe(lambda r=reader: asyncio.StreamReaderProtocol(r), f"{pipe_prefix()}{i}")
            except OSError:
                continue
            self.reader, self.transport = reader, transport
            return i
        raise NotRunning("Discord の PC 版の連携口が見つからない")

    def _write(self, op: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.transport.write(struct.pack("<II", op, len(body)) + body)

    async def _read(self) -> tuple[int, dict]:
        op, n = struct.unpack("<II", await self.reader.readexactly(8))
        body = await self.reader.readexactly(n)
        return op, (json.loads(body.decode("utf-8")) if body else {})

    async def handshake(self, client_id: str) -> dict:
        self._write(OP_HANDSHAKE, {"v": 1, "client_id": client_id})
        while True:
            op, msg = await self._read()
            if op == OP_PING:
                self._write(OP_PONG, msg)
                continue
            if op == OP_CLOSE:
                raise RpcError(f"あいさつが断られた: code={msg.get('code')} {msg.get('message')}")
            if msg.get("evt") != "READY":
                raise RpcError(f"あいさつの返事が READY でない: {msg}")
            self.task = asyncio.create_task(self._reader_loop())
            return msg.get("data") or {}

    async def _reader_loop(self) -> None:
        try:
            while True:
                op, msg = await self._read()
                if op == OP_PING:
                    self._write(OP_PONG, msg)
                elif op == OP_CLOSE:
                    self.close_reason = f"Discord が連携口を閉じた: code={msg.get('code')} {msg.get('message')}"
                    break
                elif msg.get("nonce") and msg["nonce"] in self.waiting:
                    fut = self.waiting.pop(msg["nonce"])
                    if not fut.done():
                        fut.set_result(msg)
                elif msg.get("evt"):
                    await self.events.put(msg)
        except (asyncio.IncompleteReadError, ConnectionError, OSError) as e:
            self.close_reason = f"連携口が切れた: {e!r}"
        finally:
            self.closed.set()
            for fut in self.waiting.values():
                if not fut.done():
                    fut.set_exception(ConnectionError(self.close_reason or "連携口が切れた"))
            self.waiting.clear()
            await self.events.put(None)  # 知らせを待っている所を起こす

    async def call(self, cmd: str, args: dict | None = None, evt: str | None = None, timeout: float = 30.0) -> dict:
        if self.closed.is_set():
            raise ConnectionError(self.close_reason or "連携口が切れた")
        nonce = str(uuid.uuid4())
        fut = asyncio.get_running_loop().create_future()
        self.waiting[nonce] = fut
        req = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            req["evt"] = evt
        self._write(OP_FRAME, req)
        try:
            msg = await asyncio.wait_for(fut, timeout)
        finally:
            self.waiting.pop(nonce, None)
        if msg.get("evt") == "ERROR":
            d = msg.get("data") or {}
            raise RpcError(f"{cmd}{' ' + evt if evt else ''} が断られた: code={d.get('code')} {d.get('message')}")
        return msg.get("data") or {}

    def close(self) -> None:
        if self.task:
            self.task.cancel()
        if self.transport:
            self.transport.close()


# --- トークン ---
def post_token(form: dict) -> dict:
    req = urllib.request.Request(
        TOKEN_URL,
        data=urllib.parse.urlencode(form).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "kikimimi-recorder/0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise NotAuthorized(f"トークンの引き換えが断られた: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:200]}") from None
    except urllib.error.URLError as e:
        raise NotAuthorized(f"トークンの引き換えができない（ネットにつながらない？）: {e.reason}") from None


def save_token(tok: dict) -> dict:
    tok = dict(tok)
    tok["expires_at"] = int(time.time()) + int(tok.get("expires_in", 0))
    p = token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.touch(mode=0o600)
    p.chmod(0o600)  # Mac で、同じ Mac のほかの利用者に読ませない（Windows では、もともと本人のフォルダの中）
    p.write_text(json.dumps(tok, ensure_ascii=False, indent=2), encoding="utf-8")
    return tok


def load_token() -> dict | None:
    p = token_path()
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


async def authorize(rpc: Rpc, cfg: Config) -> dict:
    """許可の画面を出し、返ってきた code をトークンに替える。"""
    log("許可を頼む。Discord の PC 版に出る画面で「認証」を押す")
    data = await rpc.call("AUTHORIZE", {"client_id": cfg.discord_client_id, "scopes": SCOPES}, timeout=300)
    base = {"client_id": cfg.discord_client_id, "client_secret": cfg.discord_client_secret, "grant_type": "authorization_code", "code": data["code"]}
    try:
        tok = await asyncio.to_thread(post_token, {**base, "redirect_uri": REDIRECT_URI})
    except NotAuthorized:
        tok = await asyncio.to_thread(post_token, base)
    return save_token(tok)


async def authenticate(rpc: Rpc, cfg: Config, allow_authorize: bool, on_authorize=None) -> dict:
    """とっておいたトークンで入る。期限切れなら更新し、それも駄目なら（許されていれば）許可からやり直す。"""
    tok = load_token()
    if tok and tok.get("expires_at", 0) < time.time() + 3600 and tok.get("refresh_token"):
        try:
            tok = save_token(await asyncio.to_thread(post_token, {
                "client_id": cfg.discord_client_id, "client_secret": cfg.discord_client_secret,
                "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
            }))
        except NotAuthorized as e:
            log(f"トークンを更新できなかった: {e}")
            tok = None
    if tok and tok.get("access_token"):
        try:
            return await rpc.call("AUTHENTICATE", {"access_token": tok["access_token"]})
        except RpcError as e:
            log(f"とっておいたトークンで入れなかった: {e}")
    if not allow_authorize:
        raise NotAuthorized("トークンが無いか使えない。python -m recorder discord-login で許可を取り直す")
    if on_authorize:
        on_authorize()
    try:
        tok = await authorize(rpc, cfg)
        return await rpc.call("AUTHENTICATE", {"access_token": tok["access_token"]})
    except (RpcError, asyncio.TimeoutError) as e:
        raise NotAuthorized(f"許可が通らなかった: {e}") from None


# --- 通話に気づく所 ---
class DiscordWatcher:
    """速記係（server.State）に、Discord の通話を会議として伝える。"""

    def __init__(self, cfg: Config, state) -> None:
        self.cfg = cfg
        self.state = state
        self.status = "starting"
        self.detail = ""
        self.self_id = ""
        self.channel_id: str | None = None  # いま会議にしている通話
        self.code = ""
        self.channel_type: int | None = None
        self.title_is_fallback = False
        self.names: dict[str, str] = {}  # ユーザーの ID → 表示名
        self.usernames: dict[str, str] = {}
        self.seen: dict[str, None] = {}  # この会議で一度でも見えた人（入った順）
        self.speaking: set[str] = set()  # いま話している人（自分は除く）
        self.next_beat = 0.0
        self.guild_names: dict[str, str] = {}
        self.lost_at: float | None = None
        self.last_authorize = 0.0
        self.thread: threading.Thread | None = None

    # 速記係から
    def start(self) -> None:
        self.thread = threading.Thread(target=lambda: asyncio.run(self.run_forever()), daemon=True, name="kikimimi-discord")
        self.thread.start()

    def status_dict(self) -> dict:
        return {"discord": self.status, "discord_detail": self.detail}

    def _set_status(self, status: str, detail: str = "") -> None:
        if (status, detail) != (self.status, self.detail):
            log(f"{status}{': ' + detail if detail else ''}")
        self.status, self.detail = status, detail

    # 名前
    def name_of(self, uid: str) -> str:
        if uid and uid == self.self_id and self.cfg.self_name:
            return self.cfg.self_name  # 自分は、マイクの行と同じ設定の名前にそろえる（参加者の欄・meeting.json の self）
        base = self.names.get(uid) or self.usernames.get(uid) or uid
        same = [u for u in self.seen if u != uid and self.names.get(u) == base]
        if same and self.usernames.get(uid) and self.usernames[uid] != base:
            return f"{base} ({self.usernames[uid]})"
        return base

    def _note(self, vs: dict) -> str:
        u = vs.get("user") or {}
        uid = str(u.get("id", ""))
        if uid:
            self.names[uid] = vs.get("nick") or u.get("global_name") or u.get("username") or uid
            self.usernames[uid] = u.get("username") or ""
        return uid

    def _participants(self) -> list[str]:
        return [self.name_of(u) for u in self.seen]

    # 速記係へ伝える
    def _meeting(self):
        return self.state.current(self.code) if self.code else None

    def _send_participants(self) -> None:
        m = self._meeting()
        if m:
            names = self._participants()
            m.on_participants(int(time.time() * 1000), names, self.name_of(self.self_id))
            # 議事録の「参加者」は meeting.json から書くので、入った瞬間の人だけで終わらないように書き直す
            m.update_info(participants=names)

    def _send_speakers(self) -> None:
        m = self._meeting()
        if m:
            m.on_speakers(int(time.time() * 1000), [self.name_of(u) for u in sorted(self.speaking)])
        self.next_beat = time.monotonic() + HEARTBEAT_SEC

    async def _end_meeting(self, why: str) -> None:
        if not self.code:
            return
        code = self.code
        self.channel_id, self.code, self.channel_type = None, "", None
        self.speaking.clear()
        log(f"会議を終える（{why}）")
        await asyncio.to_thread(self.state.end, code)

    def _title(self, ch: dict) -> str:
        others = [self.name_of(u) for u in self.seen if u != self.self_id]
        t = ch.get("type")
        self.title_is_fallback = False
        if ch.get("guild_id"):
            return f"{self.guild_names.get(ch['guild_id'], '')} / {ch.get('name', '')}".strip(" /")
        if t == CHANNEL_DM:
            if others:
                return f"DM {others[0]}"
            self.title_is_fallback = True
            return "Discord の DM 通話"
        if ch.get("name"):
            return ch["name"]
        if others:
            return "、".join(others)
        self.title_is_fallback = True
        return "Discord のグループ通話"

    async def _enter(self, rpc: Rpc, channel_id: str) -> None:
        ch = await rpc.call("GET_CHANNEL", {"channel_id": channel_id})
        gid = ch.get("guild_id")
        if gid and gid not in self.guild_names:
            try:
                self.guild_names[gid] = (await rpc.call("GET_GUILD", {"guild_id": gid})).get("name", "")
            except RpcError as e:
                log(f"サーバー名を問い合わせられなかった: {e}")
        new = channel_id != self.channel_id
        if new:
            if self.channel_id:
                await self._end_meeting("別の通話へ移った")
            self.seen.clear()
            self.speaking.clear()
        for vs in ch.get("voice_states") or []:
            uid = self._note(vs)
            if uid:
                self.seen.setdefault(uid)
        self.seen.setdefault(self.self_id)
        for evt in VOICE_EVENTS:
            try:
                await rpc.call("SUBSCRIBE", {"channel_id": channel_id}, evt=evt)
            except RpcError as e:
                log(f"{evt} の知らせを受けられない: {e}")
                m = self._meeting()
                if m:
                    m.log_health("discord_subscribe_error", str(e))
        if not new:
            return
        self.channel_id, self.channel_type = channel_id, ch.get("type")
        self.code = f"discord:{channel_id}"
        info = {
            "platform": "discord",
            "code": self.code,
            "title": self._title(ch),
            "url": f"https://discord.com/channels/{gid or '@me'}/{channel_id}",
            "self": self.name_of(self.self_id),
            "participants": self._participants(),
            "t": int(time.time() * 1000),
        }
        log(f"会議を始める: {info['title']}")
        try:
            await asyncio.to_thread(self.state.start, info)
        except Exception as e:  # 音の装置が開けないなど。次の通話では試し直す
            log(f"会議を始められなかった: {e!r}")
            self.channel_id, self.code = None, ""
            return
        asyncio.create_task(self._requery(rpc, channel_id))

    async def _requery(self, rpc: Rpc, channel_id: str) -> None:
        """入った瞬間の問い合わせは参加者が 0 人で返ることがあるので、少し待ってからもう一度聞く。"""
        await asyncio.sleep(REQUERY_SEC)
        if self.channel_id != channel_id:
            return
        try:
            ch = await rpc.call("GET_CHANNEL", {"channel_id": channel_id})
        except (RpcError, ConnectionError, asyncio.TimeoutError):
            return
        for vs in ch.get("voice_states") or []:
            uid = self._note(vs)
            if uid:
                self.seen.setdefault(uid)
        if self.title_is_fallback:
            title = self._title(ch)
            m = self._meeting()
            if m and not self.title_is_fallback:
                m.update_info(title=title)
        self._send_participants()

    async def _unsubscribe(self, rpc: Rpc, channel_id: str) -> None:
        for evt in VOICE_EVENTS:
            try:
                await rpc.call("UNSUBSCRIBE", {"channel_id": channel_id}, evt=evt)
            except (RpcError, ConnectionError, asyncio.TimeoutError):
                pass

    async def handle(self, rpc: Rpc, msg: dict) -> None:
        evt, data = msg.get("evt"), msg.get("data") or {}
        if evt == "VOICE_CHANNEL_SELECT":
            cid = data.get("channel_id")
            if cid == self.channel_id:
                return
            if self.channel_id:
                await self._unsubscribe(rpc, self.channel_id)
            if cid:
                await self._enter(rpc, str(cid))
                self._set_status("in_call")
            else:
                await self._end_meeting("通話から出た")
                self._set_status("connected")
        elif evt in ("SPEAKING_START", "SPEAKING_STOP"):
            if str(data.get("channel_id") or self.channel_id) != self.channel_id:
                return
            uid = str(data.get("user_id", ""))
            if not uid or uid == self.self_id:
                return
            before = set(self.speaking)
            (self.speaking.add if evt == "SPEAKING_START" else self.speaking.discard)(uid)
            if uid not in self.seen:
                self.seen.setdefault(uid)
                self._send_participants()
            if self.speaking != before:
                self._send_speakers()
        elif evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE"):
            if data.get("channel_id") and str(data["channel_id"]) != self.channel_id:
                return
            uid = str((data.get("user") or {}).get("id", ""))
            before = self.name_of(uid) if uid in self.names else None
            uid = self._note(data)
            if not uid:
                return
            if evt == "VOICE_STATE_DELETE" and uid in self.speaking:
                self.speaking.discard(uid)
                self._send_speakers()
            # 出ていった人も参加者から消さない（Meet と同じ）。新しい人か、名前が変わったときだけ伝える
            if uid not in self.seen or self.name_of(uid) != before:
                self.seen.setdefault(uid)
                self._send_participants()

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            if self.speaking and time.monotonic() >= self.next_beat:
                self._send_speakers()

    async def session(self, rpc: Rpc) -> None:
        """1 回つないでいる間。切れたら戻る。"""
        await rpc.connect()
        await asyncio.wait_for(rpc.handshake(self.cfg.discord_client_id), 15)
        allow = time.time() - self.last_authorize > AUTHORIZE_EVERY_SEC

        def mark() -> None:
            self.last_authorize = time.time()

        auth = await authenticate(rpc, self.cfg, allow_authorize=allow, on_authorize=mark)
        user = auth.get("user") or {}
        self.self_id = str(user.get("id", ""))
        if "rpc.voice.read" not in (auth.get("scopes") or []):
            raise NotAuthorized("rpc.voice.read の権限が無い。python -m recorder discord-login で許可を取り直す")
        self.names.setdefault(self.self_id, user.get("global_name") or user.get("username") or "")
        self.usernames.setdefault(self.self_id, user.get("username") or "")
        await rpc.call("SUBSCRIBE", {}, evt="VOICE_CHANNEL_SELECT")
        cur = await rpc.call("GET_SELECTED_VOICE_CHANNEL")
        cid = str(cur["id"]) if cur and cur.get("id") else None
        self.lost_at = None
        if cid:
            await self._enter(rpc, cid)  # 切れる前と同じ通話なら、同じ会議のまま知らせを受け直す
            self._set_status("in_call")
        else:
            await self._end_meeting("つなぎ直したら通話にいなかった")
            self._set_status("connected")
        while True:
            msg = await rpc.events.get()
            if msg is None:
                raise ConnectionError(rpc.close_reason or "連携口が切れた")
            await self.handle(rpc, msg)

    async def run_forever(self) -> None:
        if not (self.cfg.discord_client_id and self.cfg.discord_client_secret):
            self._set_status("off", "設定に discord_client_id と discord_client_secret が無い")
            return
        beat = asyncio.create_task(self._heartbeat())
        try:
            while True:
                rpc = Rpc()
                wait = RETRY_SEC
                try:
                    await self.session(rpc)
                except NotRunning as e:
                    self._set_status("not_running", str(e))
                except NotAuthorized as e:
                    self._set_status("not_authorized", str(e))
                    wait = NOT_AUTHORIZED_WAIT_SEC
                except (RpcError, ConnectionError, OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
                    self._set_status("disconnected", str(e))
                except Exception as e:  # 思わぬ形の知らせなど。アドオンは止めない
                    self._set_status("disconnected", f"思わぬ誤り: {e!r}")
                finally:
                    rpc.close()
                self.speaking.clear()
                if self.code:
                    if self.lost_at is None:
                        self.lost_at = time.monotonic()
                    if time.monotonic() - self.lost_at >= LOST_GRACE_SEC:
                        await self._end_meeting(f"連携口が {LOST_GRACE_SEC} 秒以上つながらない")
                await asyncio.sleep(min(wait, RETRY_SEC) if self.code else wait)
        finally:
            beat.cancel()


async def login(cfg: Config) -> int:
    """python -m recorder discord-login: 許可の画面を出して、トークンを取り直す。"""
    if not (cfg.discord_client_id and cfg.discord_client_secret):
        print("設定（%USERPROFILE%\\.kikimimi\\config.toml）に discord_client_id と discord_client_secret を書いてから動かす")
        return 1
    rpc = Rpc()
    try:
        await rpc.connect()
        await asyncio.wait_for(rpc.handshake(cfg.discord_client_id), 15)
        await authorize(rpc, cfg)
        auth = await authenticate(rpc, cfg, allow_authorize=False)
        user = auth.get("user") or {}
        print(f"許可が取れた: {user.get('global_name') or user.get('username')}（権限: {', '.join(auth.get('scopes') or [])}）")
        return 0
    except (NotRunning, NotAuthorized, RpcError, ConnectionError, asyncio.TimeoutError) as e:
        print(f"許可が取れなかった: {e}")
        return 1
    finally:
        rpc.close()
