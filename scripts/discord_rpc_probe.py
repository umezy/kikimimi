"""Discord の PC 版の連携口（RPC）から、通話と「話している人」が届くかを試す（製品には入れない試しの道具）。

設計: docs/discord.md の「連携口の試し」。

使い方（リポジトリの一番上で）:
    .venv\\Scripts\\python.exe scripts\\discord_rpc_probe.py
    .venv\\Scripts\\python.exe scripts\\discord_rpc_probe.py --minutes 3      # 見張る時間（既定 10 分）
    .venv\\Scripts\\python.exe scripts\\discord_rpc_probe.py --reauth         # とっておいたトークンを使わず、許可からやり直す

先に %USERPROFILE%\\.kikimimi\\config.toml へ次の 2 行を書いておく（開発者アプリの登録は設計の「最初の 1 回の準備」）:
    discord_client_id = "..."
    discord_client_secret = "..."

すること:
  1. Discord の PC 版の連携口（名前付きパイプ discord-ipc-0〜9）につなぐ
  2. 許可を取る（初めては PC 版の中に許可の画面が出る。rpc と rpc.voice.read を頼む）
  3. いまいる通話を問い合わせ、通話の出入り・参加者・話し始めた／話し終えたを、時刻つきで画面に出す
  4. 終わったら、確かめたいことの結果をまとめて出す

トークンは %USERPROFILE%\\.kikimimi\\discord_token.json に、届いた知らせはすべて
%USERPROFILE%\\.kikimimi\\discord_probe_<日時>.jsonl に残す（どちらもこの PC の中だけ。リポジトリには入れない）。
後者には通話の人の名前と ID が入るので、不具合の報告などに、そのまま添えない。
外の部品は使わない（Python 3.12 の標準だけ）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import struct
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

HOME = Path.home() / ".kikimimi"
TOKEN_FILE = HOME / "discord_token.json"
SCOPES = ["rpc", "rpc.voice.read"]
TOKEN_URL = "https://discord.com/api/oauth2/token"
REDIRECT_URI = "http://127.0.0.1"
# 連携口の知らせの種類
OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 3, 4
CHANNEL_KIND = {0: "文字のチャンネル", 1: "1 対 1 の DM の通話", 2: "サーバーの通話チャンネル", 3: "グループ通話", 13: "ステージ"}
VOICE_EVENTS = ["VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP"]


def say(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


class ProbeError(Exception):
    pass


class Rpc:
    """連携口とのやり取り。問い合わせを送って返事を待つ間に届いた知らせは、events に貯める。"""

    def __init__(self, log_path: Path):
        self.reader: asyncio.StreamReader | None = None
        self.transport = None
        self.events: list[dict] = []
        self.log = open(log_path, "a", encoding="utf-8")

    async def connect(self) -> int:
        loop = asyncio.get_running_loop()
        for i in range(10):
            path = rf"\\?\pipe\discord-ipc-{i}"
            reader = asyncio.StreamReader()
            try:
                transport, _ = await loop.create_pipe_connection(lambda: asyncio.StreamReaderProtocol(reader), path)
            except OSError:
                continue
            self.reader, self.transport = reader, transport
            return i
        raise ProbeError("Discord の PC 版の連携口が見つからない。Discord の PC 版を起動してから、もう一度動かす")

    def _write(self, op: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.transport.write(struct.pack("<II", op, len(body)) + body)

    async def _read(self) -> tuple[int, dict]:
        head = await self.reader.readexactly(8)
        op, n = struct.unpack("<II", head)
        body = await self.reader.readexactly(n)
        obj = json.loads(body.decode("utf-8")) if body else {}
        self.log.write(json.dumps({"t": int(time.time() * 1000), "op": op, "msg": obj}, ensure_ascii=False) + "\n")
        self.log.flush()
        return op, obj

    async def recv(self) -> dict:
        """知らせを 1 つ受け取る。PING には PONG を返し、CLOSE は ProbeError にする。"""
        while True:
            op, obj = await self._read()
            if op == OP_PING:
                self._write(OP_PONG, obj)
                continue
            if op == OP_CLOSE:
                raise ProbeError(f"Discord が連携口を閉じた: code={obj.get('code')} message={obj.get('message')}")
            return obj

    async def handshake(self, client_id: str) -> dict:
        self._write(OP_HANDSHAKE, {"v": 1, "client_id": client_id})
        msg = await self.recv()
        if msg.get("evt") != "READY":
            raise ProbeError(f"あいさつの返事が READY でない: {msg}")
        return msg.get("data") or {}

    async def call(self, cmd: str, args: dict | None = None, evt: str | None = None, timeout: float = 30.0) -> dict:
        """問い合わせを送り、同じ nonce の返事を待つ。返事が ERROR なら ProbeError。"""
        nonce = str(uuid.uuid4())
        req = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            req["evt"] = evt
        self._write(OP_FRAME, req)
        async with asyncio.timeout(timeout):
            while True:
                msg = await self.recv()
                if msg.get("nonce") == nonce:
                    if msg.get("evt") == "ERROR":
                        d = msg.get("data") or {}
                        raise ProbeError(f"{cmd}{' ' + evt if evt else ''} が断られた: code={d.get('code')} message={d.get('message')}")
                    return msg.get("data") or {}
                self.events.append(msg)

    def close(self) -> None:
        if self.transport:
            self.transport.close()
        self.log.close()


# --- トークン ---
def load_config() -> tuple[str, str]:
    path = HOME / "config.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cid, secret = str(data.get("discord_client_id", "")).strip(), str(data.get("discord_client_secret", "")).strip()
    if not cid or not secret:
        raise ProbeError(
            f"{path} に discord_client_id と discord_client_secret が無い。"
            "Discord の開発者のページで開発者アプリを登録し、Application ID と Client Secret を書いてから動かす"
            "（設計 docs/discord.md の「最初の 1 回の準備」）"
        )
    return cid, secret


def post_token(form: dict) -> dict:
    req = urllib.request.Request(
        TOKEN_URL,
        data=urllib.parse.urlencode(form).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "kikimimi-probe/0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise ProbeError(f"トークンへの引き換えが断られた: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}") from None


def check_secret(cid: str, secret: str) -> None:
    """許可の画面を出す前に、ID と秘密の鍵の組が正しいかを Discord に確かめる（もらったトークンは使わずに捨てる）。"""
    try:
        post_token({"client_id": cid, "client_secret": secret, "grant_type": "client_credentials", "scope": "identify"})
    except ProbeError as e:
        hint = ""
        if len(secret) == 64 and all(c in "0123456789abcdef" for c in secret):
            hint = "。書いてある秘密の鍵は 64 文字の 16 進数で、General Information の Public Key に見える。Client Secret は OAuth2 の所にあり、ふつう 32 文字"
        raise ProbeError(f"開発者アプリの ID か秘密の鍵が違う（{e}）{hint}") from None


def save_token(tok: dict) -> dict:
    tok = dict(tok)
    tok["expires_at"] = int(time.time()) + int(tok.get("expires_in", 0))
    HOME.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.touch(mode=0o600)
    TOKEN_FILE.chmod(0o600)  # Mac で、同じ Mac のほかの利用者に読ませない
    TOKEN_FILE.write_text(json.dumps(tok, ensure_ascii=False, indent=2), encoding="utf-8")
    return tok


def exchange_code(cid: str, secret: str, code: str, results: dict) -> dict:
    base = {"client_id": cid, "client_secret": secret, "grant_type": "authorization_code", "code": code}
    try:
        tok = post_token({**base, "redirect_uri": REDIRECT_URI})
        results["redirect_uri"] = f"{REDIRECT_URI} を付けて引き換えられた"
    except ProbeError as e:
        say(f"リダイレクト先を付けた引き換えは断られた（{e}）。付けずにもう一度試す")
        tok = post_token(base)
        results["redirect_uri"] = "リダイレクト先を付けずに引き換えられた"
    return save_token(tok)


async def get_token(rpc: Rpc, cid: str, secret: str, reauth: bool, results: dict) -> dict:
    if not reauth and TOKEN_FILE.exists():
        tok = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        if tok.get("expires_at", 0) > time.time() + 60:
            say("とっておいたトークンを使う")
            return tok
        if tok.get("refresh_token"):
            say("トークンの期限が切れているので更新する")
            try:
                return save_token(await asyncio.to_thread(post_token, {
                    "client_id": cid, "client_secret": secret, "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                }))
            except ProbeError as e:
                say(f"更新できなかった（{e}）。許可からやり直す")
    say(f"許可を頼む（{', '.join(SCOPES)}）。Discord の PC 版に出る画面で「認証」を押してください（5 分待つ）")
    try:
        data = await rpc.call("AUTHORIZE", {"client_id": cid, "scopes": SCOPES}, timeout=300)
    except ProbeError as e:
        results["authorize"] = f"断られた: {e}"
        raise
    results["authorize"] = "許可の画面で認証された"
    return await asyncio.to_thread(exchange_code, cid, secret, data["code"], results)


# --- 名前 ---
def display_name(vs: dict) -> str:
    u = vs.get("user") or {}
    return vs.get("nick") or u.get("global_name") or u.get("username") or u.get("id", "?")


class Probe:
    def __init__(self, rpc: Rpc, self_id: str, results: dict):
        self.rpc = rpc
        self.self_id = self_id
        self.results = results
        self.channel_id: str | None = None
        self.names: dict[str, str] = {}  # ユーザーの ID → 名前
        self.speaking_counts = {"self": 0, "others": 0}
        self.kinds_seen: set[str] = set()
        self.voice_state_keys: set[str] = set()
        self.user_keys: set[str] = set()
        self.nick_examples: list[str] = []

    def _note_voice_state(self, vs: dict, kind: str) -> None:
        self.voice_state_keys.update(vs.keys())
        self.user_keys.update((vs.get("user") or {}).keys())
        u = vs.get("user") or {}
        if u.get("id"):
            self.names[u["id"]] = display_name(vs)
        if len(self.nick_examples) < 6:
            self.nick_examples.append(f"{kind}: nick={vs.get('nick')!r} global_name={u.get('global_name')!r} username={u.get('username')!r}")

    async def enter(self, channel_id: str) -> None:
        ch = await self.rpc.call("GET_CHANNEL", {"channel_id": channel_id})
        kind = CHANNEL_KIND.get(ch.get("type"), f"type={ch.get('type')}")
        self.kinds_seen.add(kind)
        title = ch.get("name") or ""
        if ch.get("guild_id"):
            try:
                g = await self.rpc.call("GET_GUILD", {"guild_id": ch["guild_id"]})
                title = f"{g.get('name', '')} / {title}"
            except ProbeError as e:
                say(f"サーバー名を問い合わせられなかった: {e}")
        for vs in ch.get("voice_states") or []:
            self._note_voice_state(vs, kind)
        people = [self.names.get((vs.get("user") or {}).get("id"), "?") for vs in ch.get("voice_states") or []]
        say(f"通話に入っている: {title or '(名前なし)'}（{kind}） 参加者 {len(people)} 人: {', '.join(people)}")
        for evt in VOICE_EVENTS:
            try:
                await self.rpc.call("SUBSCRIBE", {"channel_id": channel_id}, evt=evt)
                self.results.setdefault("subscribe_ok", set()).add(evt)
            except ProbeError as e:
                say(f"  {evt} の知らせを受けられない: {e}")
                self.results.setdefault("subscribe_ng", {})[evt] = str(e)
        self.channel_id = channel_id

    async def leave(self) -> None:
        if not self.channel_id:
            return
        for evt in VOICE_EVENTS:
            try:
                await self.rpc.call("UNSUBSCRIBE", {"channel_id": self.channel_id}, evt=evt)
            except ProbeError:
                pass
        self.channel_id = None

    async def handle(self, msg: dict) -> None:
        evt, data = msg.get("evt"), msg.get("data") or {}
        if evt == "VOICE_CHANNEL_SELECT":
            cid = data.get("channel_id")
            await self.leave()
            if cid:
                say("通話に入った（または別の通話へ移った）")
                await self.enter(cid)
            else:
                say("通話から出た")
        elif evt in ("SPEAKING_START", "SPEAKING_STOP"):
            uid = str(data.get("user_id", ""))
            me = uid == self.self_id
            if evt == "SPEAKING_START":
                self.speaking_counts["self" if me else "others"] += 1
            word = "話し始めた" if evt == "SPEAKING_START" else "話し終えた"
            say(f"{word}: {self.names.get(uid, uid)}{'（自分）' if me else ''}")
        elif evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE"):
            self._note_voice_state(data, "参加者の知らせ")
            word = {"VOICE_STATE_CREATE": "入ってきた", "VOICE_STATE_UPDATE": "状態が変わった", "VOICE_STATE_DELETE": "出ていった"}[evt]
            say(f"{word}: {display_name(data)}")
        elif evt == "VOICE_CONNECTION_STATUS":
            pass  # 回数が多いので画面には出さない（ログのファイルには残る）
        else:
            say(f"そのほかの知らせ: {evt}")


def report(results: dict, probe: Probe | None) -> None:
    print("\n==== 試しの結果 ====", flush=True)
    print(f"1. 許可: {results.get('authorize', 'とっておいたトークンを使った（許可の画面は出ていない）')}")
    if "redirect_uri" in results:
        print(f"   トークンへの引き換え: {results['redirect_uri']}")
    scopes = results.get("scopes")
    if scopes is not None:
        ok = "rpc.voice.read" in scopes
        print(f"   もらえた権限: {', '.join(scopes)} → rpc.voice.read は{'もらえた' if ok else 'もらえていない'}")
    sub_ng = results.get("subscribe_ng") or {}
    sub_ok = results.get("subscribe_ok") or set()
    if sub_ok or sub_ng:
        print(f"2. 通話の知らせの受け取り: 受けられた {sorted(sub_ok)} / 断られた {sorted(sub_ng)}")
    if probe:
        c = probe.speaking_counts
        print(f"3. 「話し始めた」が届いた回数: 自分 {c['self']} 回・相手 {c['others']} 回")
        print(f"4. 見た通話の種類: {', '.join(sorted(probe.kinds_seen)) or 'なし（通話に入っていない）'}")
        print(f"5. 参加者の知らせの中身の項目: {sorted(probe.voice_state_keys)}")
        print(f"   ユーザーの項目: {sorted(probe.user_keys)}（global_name が{'ある' if 'global_name' in probe.user_keys else '無い'}）")
        for ex in probe.nick_examples:
            print(f"   例 {ex}")
    print(f"届いた知らせはすべて {results.get('log')} にある。", flush=True)


async def main_async(a: argparse.Namespace) -> int:
    results: dict = {}
    HOME.mkdir(parents=True, exist_ok=True)
    log_path = HOME / f"discord_probe_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    results["log"] = str(log_path)
    cid, secret = load_config()
    if a.client_id:
        cid = a.client_id
    await asyncio.to_thread(check_secret, cid, secret)
    say("開発者アプリの ID と秘密の鍵は正しい")
    rpc = Rpc(log_path)
    probe: Probe | None = None
    try:
        n = await rpc.connect()
        say(f"連携口 discord-ipc-{n} につないだ")
        ready = await rpc.handshake(cid)
        say(f"あいさつが通った（Discord {(ready.get('config') or {}).get('environment', '')}）")
        tok = await get_token(rpc, cid, secret, a.reauth, results)
        try:
            auth = await rpc.call("AUTHENTICATE", {"access_token": tok["access_token"]})
        except ProbeError:
            if a.reauth:
                raise
            say("とっておいたトークンが通らなかった。許可からやり直す")
            tok = await get_token(rpc, cid, secret, True, results)
            auth = await rpc.call("AUTHENTICATE", {"access_token": tok["access_token"]})
        user = auth.get("user") or {}
        results["scopes"] = list(auth.get("scopes") or [])
        say(f"入れた: {user.get('global_name') or user.get('username')}（権限: {', '.join(results['scopes'])}）")
        probe = Probe(rpc, str(user.get("id", "")), results)
        for evt in ("VOICE_CHANNEL_SELECT", "VOICE_CONNECTION_STATUS"):
            try:
                await rpc.call("SUBSCRIBE", {}, evt=evt)
            except ProbeError as e:
                say(f"{evt} の知らせを受けられない: {e}")
        cur = await rpc.call("GET_SELECTED_VOICE_CHANNEL")
        if cur and cur.get("id"):
            await probe.enter(cur["id"])
        else:
            say("いまは通話に入っていない。通話チャンネルに入ると、ここに出る")
        say(f"{a.minutes:g} 分見張る。早く終えるときは Ctrl+C（効かなければ窓を閉じる。結果はログのファイルに残る）")
        deadline = time.monotonic() + a.minutes * 60
        while time.monotonic() < deadline:
            while rpc.events:
                await probe.handle(rpc.events.pop(0))
            try:
                async with asyncio.timeout(max(0.1, deadline - time.monotonic())):
                    msg = await rpc.recv()
            except TimeoutError:
                break
            await probe.handle(msg)
        return 0
    except ProbeError as e:
        say(f"止まった: {e}")
        return 1
    except (asyncio.IncompleteReadError, ConnectionError) as e:
        say(f"連携口が切れた（Discord を閉じた・落ちたなど）: {e!r}")
        return 1
    finally:
        report(results, probe)
        rpc.close()


def main() -> int:
    if sys.platform != "win32":
        print("Windows でだけ動く試しです（Discord の名前付きパイプにつなぐため）")
        return 2
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Discord の PC 版の連携口（RPC）から、通話と話している人が届くかを試す")
    ap.add_argument("--minutes", type=float, default=10.0, help="見張る分数（既定 10）")
    ap.add_argument("--reauth", action="store_true", help="とっておいたトークンを使わず、許可からやり直す")
    ap.add_argument("--client-id", default="", help="設定の discord_client_id の代わりに使う ID（試しの試し用）")
    a = ap.parse_args()
    try:
        return asyncio.run(main_async(a))
    except ProbeError as e:  # 連携口につなぐ前に止まったとき（設定が無いなど）
        say(f"止まった: {e}")
        return 1
    except KeyboardInterrupt:
        print("\nCtrl+C で止めた", flush=True)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
