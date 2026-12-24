"""速記係の待ち受け（127.0.0.1 だけ）。拡張からの知らせを受け、会議中の要点のページを出す。

決まりは docs/recorder-api.md。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import markdown
from markdown.inlinepatterns import SubstituteTagInlineProcessor
from markdown.treeprocessors import Treeprocessor

from . import history, notes
from .config import Config
from .meeting import Engine, Meeting, cleanup_old_audio, invited_names, now_ms

PAGE = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
LIST_PAGE = (Path(__file__).parent / "list.html").read_text(encoding="utf-8")
TEXT_FILES = {"notes": "notes.md", "minutes": "minutes.md"}  # ページの「コピー」で渡す物
# この PC の中の物と、Meet 用の拡張からの知らせだけを受ける。よそのサイトのページが、開いているだけで
# 記録を始めたりメモを書き込んだりできないようにする（Origin の無い物は curl や速記係の中からなので通す）
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
MODES = ("meeting", "chat")  # 要点と議事録の書き方: 会議・雑談
EVERY = (15, 30, 60)  # 連絡係が増えた発言を知らせる間隔（秒）: こまめ・ふつう・ゆっくり
EVERY_DEFAULT = 30
WATCHED_SEC = 40  # 連絡係が最後に見に来てから、この秒数までは「Claude が待っている」とみなす（見に来るのは 15 秒おき）


class State:
    def __init__(self, cfg: Config, test_audio: Path | None):
        self.cfg = cfg
        self.test_audio = test_audio
        self.engine = Engine(cfg)
        self.meeting: Meeting | None = None
        self.lock = threading.Lock()
        self.discord = None  # Discord のアドオン（設定があるときだけ）
        self.next_mode = "meeting"  # 会議が始まる前にページで選んだ書き方。次の 1 つの会議にだけ使う
        self.next_every: int | None = None  # 会議の外で選んだ、連絡係の間隔。これも次の 1 つの会議にだけ使う
        self.watch_t = 0.0  # 連絡係が最後に見に来た時刻

    def write_latest(self) -> None:
        m = self.meeting
        data = {"folder": m.dir.name if m else "", "recording": bool(m and not m.ended), "t": now_ms()}
        p = self.cfg.meetings_dir / "latest.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def start(self, info: dict, only_idle: bool = False) -> Meeting:
        with self.lock:
            m = self.meeting
            if m and not m.ended and (only_idle or m.code == info.get("code")):
                return m  # 同じ会議の知らせが重なっただけ（only_idle なら、いまの会議を終えてまで始めない）
            # 新しい会議の分を先に取る（前の会議を閉じても、モデルを手放して読み直さないように）
            self.engine.acquire()
            if m and not m.ended:
                m.end()
                self.engine.release()
                self.watch_t = 0.0  # 前の会議の連絡係は、その会議の終わりで止まる
            cleanup_old_audio(self.cfg)
            mode = info.get("mode") if info.get("mode") in MODES else self.next_mode
            info = {**info, "mode": mode}
            every = info.pop("every", None)
            if (every := every if is_every(every) else self.next_every) is not None:
                info["every"] = every  # 選ばれたときだけ書く。無ければ、連絡係は動かしたときの --every を使う
            try:
                self.meeting = Meeting(self.cfg, self.engine, info, self.test_audio)
            except Exception:
                self.engine.release()
                raise
            self.next_mode = "meeting"  # 雑談のまま、次の仕事の会議に入らないように戻す
            self.next_every = None
            self.write_latest()
            return self.meeting

    def start_by_button(self) -> Meeting:
        """要点のページの「始めて」ボタン。記録中なら何も始めない（続けて押した・ちょうどアドオンで始まった、など）。

        会議名は、押した時点では分からない。仮の名前で始め、会議用のセッションがあとから set_info で入れる。
        """
        now = datetime.now()
        return self.start({"platform": "other", "code": f"other:{now:%Y%m%d-%H%M%S}", "title": f"会話 {now.month}/{now.day} {now.hour}:{now:%M}",
                           "participants": [], "by": "button"}, only_idle=True)

    def set_info(self, folder: str, title: str, invited: list | None) -> dict | None:
        """始めたあとに分かった会議名と、招かれていた人を入れる。同じ名前の前回の会議から持ち越す物があれば返す。"""
        with self.lock:
            m = self.meeting
            if not m or m.dir.name != folder:
                return None
            new = {"title": title} if title else {}
            if invited is not None:
                new["invited"] = invited_names(invited)
            m.update_info(**new)
        return {"title": m.info.get("title", ""), "invited": m.info.get("invited", []), "previous": history.previous(self.cfg.meetings_dir, folder, title)}

    def watched(self) -> bool:
        return time.time() - self.watch_t < WATCHED_SEC

    def end(self, code: str) -> bool:
        with self.lock:
            m = self.meeting
            if not m or m.ended or (code and m.code and code != m.code):
                return False
            m.end()
            self.engine.release()
            self.watch_t = 0.0  # 連絡係は会議の終わりで止まる。次の会議を待ち始めたら、また見に来る
            self.write_latest()
            return True

    def end_if_idle(self) -> bool:
        """手で始めた会議を、だれも話さない時間が続いたら終える。終えたら True。

        手で始めた会議には、終わりの知らせが来ない。終わりを伝え忘れたまま、マイクを取り続けないようにする。
        """
        m = self.meeting
        limit = self.cfg.manual_idle_end_min * 60
        if not (limit > 0 and m and not m.ended and m.manual and time.time() - m.last_voice_t > limit):
            return False
        m.log_health("idle_end", f"{self.cfg.manual_idle_end_min} 分だれも話さなかったので、記録を終えた")
        return self.end(m.code)

    def set_mode(self, folder: str, mode: str) -> bool:
        """書き方を替える。folder が空なら、いま記録している会議、無ければ次の会議。終わった会議も替えられる。"""
        with self.lock:
            m = self.meeting
            if m and (m.dir.name == folder or (not folder and not m.ended)):
                m.update_info(mode=mode)
                return True
            if not folder:
                self.next_mode = mode
                return True
            d = meeting_dir(self.cfg, folder)
            p = d / "meeting.json" if d else None
            if not p or not p.exists():
                return False
            info = json.loads(p.read_text(encoding="utf-8"))
            info["mode"] = mode
            p.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
            return True

    def set_every(self, folder: str, every: int) -> bool:
        """連絡係の間隔を替える。folder が空か、終わったばかりの会議なら、次の会議の分になる（終わった会議には、もう使わない）。"""
        with self.lock:
            m = self.meeting
            if folder and not (m and m.dir.name == folder):
                return False
            if m and not m.ended:
                m.update_info(every=every)
            else:
                self.next_every = every
            return True

    def current(self, code: str) -> Meeting | None:
        m = self.meeting
        if m and not m.ended and (not code or not m.code or code == m.code):
            return m
        return None


def is_every(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v in EVERY


def addons(cfg: Config) -> dict:
    """入っているアドオン。Meet 用の拡張は、知らせが 1 度でも届いたか（Meet の会議のフォルダがあるか）で見る。"""
    return {"meet": any(cfg.meetings_dir.glob("*_meet*")), "discord": bool(cfg.discord_client_id)}


def meeting_dir(cfg: Config, folder: str) -> Path | None:
    """会議のフォルダ。名前が、置き場のすぐ下の 1 つを指す形でなければ None。

    ディスクを見る前に断る（Windows では「\\\\名前\\共有」を見に行くだけで、よその PC につながるため）。
    """
    if not folder.strip(". ") or re.search(r"[/\\:\x00-\x1f]", folder):
        return None
    return cfg.meetings_dir / folder


class _SafeLinks(Treeprocessor):
    """Web のページとページの中のほかを指すリンク（javascript: など）は、文字だけにする。"""

    def run(self, root):
        for el in root.iter():
            for attr in ("href", "src"):
                v = el.get(attr)
                if v is not None and not re.match(r"(?:https?://|#)", v, re.I):
                    del el.attrib[attr]


def to_html(text: str) -> str:
    """要点・議事録を HTML にする。文の中の HTML は、<br> のほかは文字のまま出す。

    会議名・参加者の名前・チャットには、ほかの人が書いた文字が入る。Python-Markdown は中の HTML をそのまま残すので、
    ここで止めないと、会議名に書かれたスクリプトがこのページで動き、過去の会議を読めてしまう。
    """
    md = markdown.Markdown(extensions=["tables"])
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    md.inlinePatterns.register(SubstituteTagInlineProcessor(r"<br\s*/?>", "br"), "br", 90)
    md.treeprocessors.register(_SafeLinks(md), "safe_links", -10)  # いちばん最後（記号の書き換えが済んでから見る）
    return md.convert(text)


def live_payload(cfg: Config, folder: str) -> dict:
    d = meeting_dir(cfg, folder)
    if not d or not d.is_dir():
        return {"folder": "", "html": "", "key": "", "updated": "", "lines": 0, "ended": False, "title": "", "mode": "meeting", "every": EVERY_DEFAULT}
    info = {}
    if (d / "meeting.json").exists():
        info = json.loads((d / "meeting.json").read_text(encoding="utf-8"))
    rec = d / "record.txt"
    lines = len(rec.read_text(encoding="utf-8").splitlines()) if rec.exists() else 0
    html, key, updated = "", "", ""
    notes.sync(d)  # セッションが書いた部品（now.md・todo.md・past.md）から組み立て直す
    notes_md = d / "notes.md"
    if notes_md.exists():
        st = notes_md.stat()
        html = to_html(notes_md.read_text(encoding="utf-8"))
        key = str(st.st_mtime_ns)
        updated = time.strftime("%H:%M:%S", time.localtime(st.st_mtime))
    minutes = d / "minutes.md"
    if minutes.exists():
        html += '<div class="end">会議が終わりました。議事録ができています</div><hr>'
        html += to_html(minutes.read_text(encoding="utf-8"))
        key += f"/{minutes.stat().st_mtime_ns}"
    return {
        "folder": d.name,
        "title": info.get("title", ""),
        "html": html,
        "key": key,
        "updated": updated,
        "lines": lines,
        "ended": (d / "ended").exists(),
        "mode": info.get("mode", "meeting"),
        "every": info["every"] if is_every(info.get("every")) else EVERY_DEFAULT,
        "has_notes": notes_md.exists(),
        "has_minutes": minutes.exists(),
    }


def foreign_origin(origin: str) -> bool:
    """よそのサイトのページから送られた物か。"""
    o = (origin or "").strip().lower()
    if not o:
        return False
    if o == "null":
        return True
    if not o.startswith(("http://", "https://")):
        return False  # chrome-extension:// など（Meet 用の拡張）
    host = urlsplit(o).hostname or ""
    return host not in LOCAL_HOSTS and o != "https://meet.google.com"


def foreign_host(host: str) -> bool:
    """この PC を指す名前のほかで開かれたか（よそのサイトが、自分の名前をこの PC に向け直して読みに来るのを断る）。"""
    h = (host or "").strip().lower()
    if not h:
        return False
    try:
        name = urlsplit("//" + h).hostname or ""
    except ValueError:
        return True
    return name not in LOCAL_HOSTS


def foreign_read(path: str, site: str) -> bool:
    """よそのサイトのページが、会議の中身を読む口を開こうとしたか（ブラウザが付ける Sec-Fetch-Site で見る）。

    ページそのもの（/ と /m/…）は、ほかの所のリンクから開けるように断らない。
    """
    return site.strip().lower() == "cross-site" and path.startswith("/api/") and path != "/api/status"


def make_handler(state: State):
    cfg = state.cfg

    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str, csp: str = "default-src 'none'; frame-ancestors 'none'") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            self.wfile.write(body)

        def _page(self, html: str) -> None:
            """ページを返す。動かすのはページに元からあるスクリプト 1 つだけで、読み書きの相手もこの速記係だけにする。"""
            nonce = secrets.token_urlsafe(16)
            csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; "
                   "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self._send(200, html.replace("<script>", f'<script nonce="{nonce}">', 1).encode("utf-8"), "text/html; charset=utf-8", csp)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if foreign_host(self.headers.get("Host", "")):
                return self._json({"error": "この PC の中からだけ開ける"}, 403)
            path = self.path.split("?")[0]
            if foreign_read(path, self.headers.get("Sec-Fetch-Site", "")):
                return self._json({"error": "この PC の中のページからだけ読める"}, 403)
            if path == "/health":
                if self.path.endswith("?by=watch"):
                    state.watch_t = time.time()
                return self._json({"ok": True})
            if path == "/api/status":
                m = state.meeting
                st = m.status() if m else {"recording": False, "folder": "", "lines": 0}
                st["model"] = state.engine.state()
                st["addons"] = addons(cfg)
                st["watched"] = state.watched()
                now = m.dir.name if m and not m.ended else ""
                st["no_minutes"] = [r for r in history.no_minutes(cfg.meetings_dir) if r["folder"] != now]
                st.update(state.discord.status_dict() if state.discord else {"discord": "off", "discord_detail": ""})
                return self._json(st)
            if path == "/api/live":
                m = state.meeting
                p = live_payload(cfg, m.dir.name if m else "")
                if not p["folder"]:
                    p["mode"] = state.next_mode
                if not p["folder"] or p["ended"]:
                    p["every"] = state.next_every or EVERY_DEFAULT  # 会議の外では、次の会議の分を出す
                return self._json(p)
            if path.startswith("/api/live/"):
                return self._json(live_payload(cfg, unquote(path[len("/api/live/"):])))
            if path == "/api/meetings":
                return self._json({"meetings": history.list_meetings(cfg.meetings_dir)})
            if path == "/api/find":
                q = (parse_qs(urlsplit(self.path).query).get("q") or [""])[0]
                return self._json({"q": q, "hits": history.find(cfg.meetings_dir, q)})
            if path.startswith("/api/record/"):
                # 終わった会議の議事録で [分:秒] を押したとき、その前後の記録を出す（会議の最中は、記録そのものは見せない）
                d = meeting_dir(cfg, unquote(path[len("/api/record/"):]))
                at = (parse_qs(urlsplit(self.path).query).get("at") or [""])[0]
                if not d or not at.isdigit() or not (d / "ended").exists():
                    return self._json({"error": "not_found"}, 404)
                return self._json({"at": int(at), "lines": history.around(d, int(at))})
            if path.startswith("/api/text/"):
                folder, _, kind = unquote(path[len("/api/text/"):]).partition("/")
                d = meeting_dir(cfg, folder)
                if not d or kind not in TEXT_FILES or not (d / TEXT_FILES[kind]).exists():
                    return self._json({"error": "not_found"}, 404)
                return self._send(200, (d / TEXT_FILES[kind]).read_bytes(), "text/markdown; charset=utf-8")
            if path == "/" or path.startswith("/m/"):
                return self._page(PAGE)
            if path == "/list":
                return self._page(LIST_PAGE)
            return self._json({"error": "not_found"}, 404)

        def do_POST(self):
            if foreign_origin(self.headers.get("Origin", "")) or foreign_host(self.headers.get("Host", "")):
                return self._json({"error": "この PC の中からの知らせだけを受ける"}, 403)
            n = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads((self.rfile.read(n) or b"{}").decode("utf-8"))
            except ValueError:
                return self._json({"error": "bad_json（UTF-8 の JSON で送る）"}, 400)
            code = data.get("code", "")
            t = int(data.get("t") or now_ms())
            path = self.path.split("?")[0]
            if path == "/api/meeting/start":
                m = state.start_by_button() if data.get("by") == "button" else state.start(data)
                return self._json({"folder": m.dir.name, "recording": True})
            if path == "/api/meeting/info":
                title = " ".join(str(data.get("title") or "").split())[:200]
                r = state.set_info(str(data.get("folder") or ""), title, data.get("invited"))
                return self._json(r) if r else self._json({"error": "その会議は、いちばん新しい会議ではない"}, 404)
            if path == "/api/meeting/end":
                return self._json({"ended": state.end(code)})
            if path == "/api/meeting/mode":
                mode = data.get("mode", "")
                if mode not in MODES:
                    return self._json({"error": "mode は meeting か chat"}, 400)
                if not state.set_mode(str(data.get("folder") or ""), mode):
                    return self._json({"error": "その会議のフォルダが無い"}, 404)
                return self._json({"mode": mode})
            if path == "/api/meeting/every":
                every = data.get("every")
                if not is_every(every):
                    return self._json({"error": f"every は {'・'.join(map(str, EVERY))} のどれか（秒）"}, 400)
                if not state.set_every(str(data.get("folder") or ""), every):
                    return self._json({"error": "その会議は、いま記録していない"}, 404)
                return self._json({"every": every})
            m = state.current(code)
            if m is None:
                return self._json({"ignored": "no_meeting"})
            if path == "/api/mark":
                # 要点のページの「メモ」。記録に 1 行で入り、次の「記録 +N 行」で会議用のセッションに届く
                return self._json({"ok": True, "line": m.add_mark(str(data.get("text") or ""))})
            if path == "/api/speakers":
                m.on_speakers(t, list(data.get("speaking") or []))
            elif path == "/api/participants":
                m.on_participants(t, list(data.get("participants") or []), data.get("self") or "")
            elif path == "/api/health":
                m.log_health(data.get("problem", ""), data.get("detail", ""))
                # 名前は「話している人」の印から取るので、それが読めないときだけ注意を出す
                if data.get("problem") == "no_speaker_indicator":
                    m.name_warning = True
            else:
                return self._json({"error": "not_found"}, 404)
            return self._json({"ok": True})

        def log_message(self, *a):
            pass

    return H


class Server(ThreadingHTTPServer):
    # Windows では SO_REUSEADDR だと同じポートに 2 つ目の速記係が立ててしまうので、独り占めにする。
    # Mac では 2 つ目は立たず、付けないと、止めた直後の 1 分ほど「もう動いています」と間違えて立ち上がらない
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        import socket

        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _idle_watch(state: State, every: float = 20.0) -> None:
    while True:
        time.sleep(every)
        try:
            state.end_if_idle()
            if state.meeting:  # 要点のページを閉じていても、最後の会議の notes.md を部品に合わせておく
                notes.sync(state.meeting.dir)
        except Exception as e:  # この確認が落ちても、速記係は動かし続ける
            print(f"終え忘れの確認で失敗: {e}", flush=True)


def serve(cfg: Config, test_audio: Path | None = None) -> None:
    cfg.meetings_dir.mkdir(parents=True, exist_ok=True)
    try:
        httpd = Server(("127.0.0.1", cfg.port), None)
    except OSError:
        print(f"速記係はもう動いています（127.0.0.1:{cfg.port} が使われている）。2 つ目は立てません", flush=True)
        return
    removed = cleanup_old_audio(cfg)
    state = State(cfg, test_audio)
    missing = state.engine.check_files()
    if missing:
        print("モデルのファイルが無い: " + " / ".join(missing) + "。先に python -m recorder setup を動かす", flush=True)
        httpd.server_close()
        return
    state.write_latest()
    httpd.RequestHandlerClass = make_handler(state)
    if cfg.discord_client_id:
        from .discord_rpc import DiscordWatcher

        state.discord = DiscordWatcher(cfg, state)
        state.discord.start()
    threading.Thread(target=_idle_watch, args=(state,), daemon=True, name="kikimimi-idle").start()
    print(f"kikimimi 速記係: http://127.0.0.1:{cfg.port}/  会議のフォルダ: {cfg.meetings_dir}  古い音を消した数: {len(removed)}", flush=True)
    try:
        httpd.serve_forever()
    finally:
        if state.meeting and not state.meeting.ended:
            state.meeting.end()
            state.write_latest()
