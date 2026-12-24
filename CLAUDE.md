# kikimimi

会議の最中から音を聞き取り、要点と議事録を書く Claude Code のスキル。人向けの説明は [README](README.md) と [docs](docs/README.md)、会議用のセッションの手順は [skills/kikimimi/SKILL.md](skills/kikimimi/SKILL.md)。

## 鉄則（破らない）

- 会議の音は PC の外に出さない。文字起こしは PC の中で動かし、Claude には速記係が書いた文字だけを渡す。
- 拡張は、この PC の速記係（`127.0.0.1:8765`）にだけ送る。ほかへは通信しない。
- 要点と議事録には、記録に無いことを推測で書かない。分からないことは「要確認事項」に書く。
- 本物の会議のデータ（`meetings/` の中の音・記録・要点・議事録）、本物の人名と発言、Discord の秘密の鍵とトークンをコミットしない。試しと文書の例の名前は作り物にする。
- 個人の PC の絶対パスを書かない（`%USERPROFILE%` か `~` で書く）。

## 開発

```powershell
.venv\Scripts\python.exe tests\fake_discord.py unit
node --test extension/test/unit.test.mjs
node extension/test/e2e_browser.mjs
```

音から名前付きの記録までの通しの試しは、[docs/setup.md](docs/setup.md) の「本物の会議なしで試す」。

- 試しは、本物の速記係（8765）と本物の会議のフォルダを使わない。`--port` と `--meetings-dir` で置き場を分ける。
- ファイル名は英語にする（会議のフォルダの名前も英数字だけ）。
- 文書の書き方は [docs/README.md](docs/README.md) の「書き方」に従う。
