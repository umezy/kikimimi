# 入れ方と使い方

[README](../README.md) の「はじめる」の頼みの文を貼れば、Claude がこのページのとおりに入れる。自分の手で入れるときも、このページの順でよい。

ききみみは、入れるだけで使える **土台** と、あとから足す **アドオン** に分かれている。

| | 入れる物 | できること |
|---|---|---|
| 土台 | Python の環境・文字起こしのモデル・スキル | どのサービスの会議でも、「始めて」ボタンを押せば記録が始まり、要点と議事録ができる。相手の名前は付かず、全員「相手」になる |
| Meet のアドオン | Chrome か Edge の拡張 | Meet の会議に入るだけで記録が始まり、出ると終わる。話した人の名前が付く |
| Discord のアドオン | Discord の開発者のページでの、自分用のアプリの登録 | Discord の PC 版の通話に入るだけで記録が始まり、出ると終わる。話した人の名前が付く |

## 要る物

Mac で要る物は、下の「[Mac に入れるとき](#mac-に入れるとき)」。Windows では次の物。

- Windows 11（ほかの Windows では試していない）
- Python 3.12（3.12 で確かめている。`py -3.12 --version` で版が出ること。3.13 など別の版だけが入っていると出ないので、3.12 を足して入れる。別の版と並べて入れられる。無ければ `winget install --id Python.Python.3.12 --exact --scope user`）
- Git（`git --version` で版が出ること。無ければ `winget install --id Git.Git --exact --scope user`）
- Claude のデスクトップアプリ（Code タブ）
- アドオンを足すときだけ: Meet のアドオンには Chrome か Edge、Discord のアドオンには Discord の PC 版
- 下の「本物の会議なしで試す」（作り物の会議を流す、開発用の試し）をするときだけ: 日本語の合成音声「Microsoft Haruka Desktop」（日本語の Windows には入っている。ほかの言語の Windows では試していない）。拡張の試しには Node.js・Edge・openssl も

## 入れる

### Claude が入れるとき

README の頼みの文で入れるときは、Claude がこの決まりで進める。

- **Python 3.12 と Git（Mac では Command Line Tools）が無ければ、Claude が入れる。** コマンドは上の「要る物」と、下の「[Mac に入れるとき](#mac-に入れるとき)」にある。Git がまだ無ければ、このページは GitHub で読む。
  - `winget` には `--silent --accept-package-agreements --accept-source-agreements` も付ける（途中で答えを待って止まらないように）。
  - 入れた直後は、開いているセッションの PATH にまだ無い。Python は `%LOCALAPPDATA%\Programs\Python\Python312\python.exe`、Git は `%LOCALAPPDATA%\Programs\Git\cmd\git.exe` か `%ProgramFiles%\Git\cmd\git.exe` を、場所ごと書いて動かす。
- **ユーザーに頼むのは、本人にしか押せない窓だけ。** 管理者の許可（Windows の「はい」・Mac のパスワード）、Mac の Command Line Tools の「インストール」、Mac の録音の許可。出る前に、何の窓かを伝える。
- **アドオンは、頼まれるまで入れない。** あとから足せる。

### 1. Python の環境・モデル・スキルを入れる

Windows では、PowerShell で、上から順に動かす（Mac は、下の「[Mac に入れるとき](#mac-に入れるとき)」）。

```powershell
git clone https://github.com/umezy/kikimimi "$env:USERPROFILE\kikimimi"
cd "$env:USERPROFILE\kikimimi"
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m recorder setup
New-Item -ItemType Junction -Path "$env:USERPROFILE\.claude\skills\kikimimi" -Target "$env:USERPROFILE\kikimimi\skills\kikimimi"
```

- **1〜2 行目（clone）:** 置き場所は `%USERPROFILE%\kikimimi`。スキルの手順書（[SKILL.md](../skills/kikimimi/SKILL.md)。会議用のセッションの Claude が読む）が、この場所を前提に書いてある。別の場所に clone したら、SKILL.md の中の `~/kikimimi` を、その場所に書き換える（Claude に頼めば書き換える）。
- **3〜5 行目:** Python の環境を作り、モデルを取ってくる。`recorder setup` は、モデル（Parakeet 日本語版 約 630 MB と Silero VAD）を `%USERPROFILE%\.kikimimi\models` に取ってくる。もう有る物は取らない。
- **6 行目:** スキルを入れる。`~/.claude/skills/kikimimi` を、リポジトリの `skills/kikimimi` へのジャンクション（Windows のフォルダの別名。シンボリックリンクに近い）にする。これで、どのフォルダで開いたセッションからでも「/kikimimi」が使える。管理者の権限は要らない。
- **入れ直すとき:** もう有る物の行は飛ばしてよい（clone が有れば、その中で `git pull`。ジャンクションが有れば、そのまま）。有る物を消して作り直さない。

### Mac に入れるとき

Intel の Mac・macOS 14.6 で、入れる所から議事録まで通した。M シリーズの Mac と、ほかの版の macOS では試していない。

要る物: macOS 14.2 以降（それより前の macOS には、Mac から出る音を取る口が無い）・Python 3.12（`python3.12 --version` で版が出ること。無ければ、Homebrew が有る Mac では Homebrew の Python 3.12、無い Mac では python.org の macOS 版）・Apple の Command Line Tools（`xcode-select -p` で場所が出ること。無ければ `xcode-select --install`。Git も一緒に入る）・Claude のデスクトップアプリ。

ターミナルで、上から順に動かす。

```bash
git clone https://github.com/umezy/kikimimi ~/kikimimi
cd ~/kikimimi
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m recorder setup
.venv/bin/python -m recorder audio-check
mkdir -p ~/.claude/skills && ln -s ~/kikimimi/skills/kikimimi ~/.claude/skills/kikimimi
```

- **`recorder setup`** は、モデルを取ってくるほかに、音を取る小さなアプリ「ききみみ」を [mac/](../mac/) のソースからこの Mac の中で組み立て、`~/.kikimimi/KikimimiAudio.app` に置く。
- **`recorder audio-check`** で、macOS の許可の窓が 2 つ出る（マイク・システムオーディオの録音）。どちらも「許可」を押す。小さな音が鳴り、マイクと Mac の音が届けば `OK` が 2 行出る。許可は「ききみみ」にだけ付き、Claude のアプリやターミナルには付かない。画面の収録の許可は要らない。
- **許可の取り直し:** `git pull` で [mac/](../mac/) が変わったあとに `recorder setup` を動かすと、アプリを組み立て直すので、許可の窓がもう 1 回出る。

下の説明の Windows の書き方は、次のように読み替える。

| Windows | Mac |
|---|---|
| `scripts\start-recorder.ps1` | `scripts/start-recorder.sh` |
| `.venv\Scripts\python.exe` | `.venv/bin/python` |
| `%USERPROFILE%\.kikimimi\` | `~/.kikimimi/` |
| 速記係を止めるコマンド | `pkill -f "recorder serve"` |
| 試しの合成音声（Haruka） | macOS の日本語の声（Kyoko） |

### 2. 設定を変えたいときだけ、設定のファイルを作る

`%USERPROFILE%\.kikimimi\config.toml` をメモ帳などで作る（UTF-8 で保存。中身は下の「設定」）。無ければ既定値で動く。

## 入れたら、その場で 1 分試す

本物の会議も、アドオンも要らない。Claude のデスクトップアプリで新しいセッションを開き、「/kikimimi を試して」と書く（README の頼みの文で入れたときは、Claude が続けてやる）。

1. Claude が速記係を起動し、アプリの右の欄に要点のページを開いて、記録を始める。
2. 30 秒ほど、何か話すか、日本語で人が話している動画を流す。
3. 1 分ほどで、右の欄に要点が出る。マイクの声は「自分」、PC から出た音は「相手」と書かれる。
4. 「終わった」と書くと、Claude が議事録を書く。

Claude が読む手順は、[SKILL.md](../skills/kikimimi/SKILL.md) の「入れた直後に 1 分試す」。うまく出ないときは、下の「困ったとき」。

## 会議のたびに

1. **速記係が動いていること。** 「/kikimimi」と打つと、会議用のセッションの Claude が速記係の様子を見て、動いていなければ `scripts\start-recorder.ps1` で起動する（窓は出ない。速記係は `pythonw.exe` という名前で動く）。なので、ふだんは手で動かさなくてよい。一度動かした速記係は、会議が終わっても動き続ける。止めたければ止めてよい（次に「/kikimimi」と打ったときに、また起動する）。会議に入ったあとで起動すると、それより前の分は録れない。手で動かすときは次のとおり（もう動いていれば何もしない）。

    ```powershell
    powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\kikimimi\scripts\start-recorder.ps1"
    ```

    ログオンのたびに起動させるなら、スタートアップにこのスクリプトのショートカットを置く（書き方はスクリプトの頭にある）。

2. **会議の前に、Claude のアプリで新しいセッションを開き、「/kikimimi」と打つ。** このセッションが「会議用のセッション」になる。アプリの右の欄に要点のページ（`http://127.0.0.1:8765/`）が自動で開き、「会議の始まりを待っています」と出る。このセッションは会議が終わるまで開いておく。
3. **会議が始まったら、要点のページの上の「始めて」ボタンを押す。** 会議用のセッションに「始めて」と書いてもよい。記録が始まり、30 秒おきに要点のページの要点が書き換わる。会議名は、初めは押した時刻の仮の名前（「会話 12/24 10:30」）で、Google カレンダーをつないであり、いまの予定が 1 つに決まれば、少しあとにその題に替わる。アドオンを足してある Meet と Discord（PC 版）は、押さなくても、入るだけで始まる。ページの上のボタンで、書き方を「会議」（話した人の名前・決まったこと・担当も書く）と「雑談」（話の中身だけを書く）から選べる。会議の前に押すと次の 1 つの会議に効き、途中でも替えられる。その下の「更新の間隔」のボタンで、要点を書き直す間隔を選べる: 「ふつう 30 秒」のほかに、要点が早く出る「こまめ 15 秒」（Claude の使用量は約 2 倍）と、使用量が約半分の「ゆっくり 60 秒」がある。これも次の 1 つの会議に効き、途中でも替えられる。Discord は、通話チャンネルに入ってから出るまでが 1 つの会議（黙っている時間があっても途中で分けない）。
4. **会議が終わったら、「終わった」と書く。** 会議用のセッションが議事録を書き、場所と、決まったこと・ToDo・要確認事項の数を伝える。アドオンで始まった会議は、出るだけで終わる。書き忘れても、30 分だれも話さなければ、速記係が自分で記録を終える（設定の `manual_idle_end_min`）。

## アドオン

あとから足す物。無くても使える。Claude に「ききみみの Meet のアドオンを入れて」「ききみみの Discord のアドオンを入れて」と頼めば、下の手順を 1 手ずつ案内する。アドオンの対象でない会議（Zoom など）は、足したあとも、これまでどおり「始めて」で記録できる。

### Meet のアドオン（Chrome・Edge の拡張）

足すと、Meet の会議に入るだけで記録が始まり、出ると終わる。話した人の名前が付く（付かない人がいることもある。そのときの行は「相手」）。

1. Chrome なら `chrome://extensions`、Edge なら `edge://extensions` を開く
2. 「デベロッパー モード」（Edge は「開発者モード」）をオンにする
3. 「パッケージ化されていない拡張機能を読み込む」（Edge は「展開して読み込み」）を押し、リポジトリの `extension` フォルダを選ぶ
4. 入れる前から開いていた Meet のタブは、読み込み直す

詳しくは [extension/README.md](../extension/README.md) の「入れ方」。

### Discord のアドオン（開発者アプリの登録）

足すと、Discord の PC 版の通話に入るだけで記録が始まり、出ると終わる。話した人の名前が付く。Discord の開発者のページで、自分用の開発者アプリを登録する（審査には出さない）。手順は [discord.md](discord.md) の「最初の 1 回の準備」。

## 設定（`%USERPROFILE%\.kikimimi\config.toml`）

書いた項目だけが既定値から変わる。

```toml
self_name = "鈴木"              # マイクの行に付ける名前
loopback_device = "USB Audio"   # 相手の音を取る出力装置の名前の一部
```

| 項目 | 既定 | 中身 |
|---|---|---|
| `self_name` | 空 | マイク（自分）の行に付ける名前。空なら、Meet で読めた自分の表示名（Discord は Discord の名前）、それも無ければ「自分」 |
| `loopback_device` | 空 | 相手の音を取る出力装置の名前の一部。空なら PC の既定の出力で、会議の途中で既定が変わっても付いていく。Meet や Discord の設定で、スピーカーを PC の既定と違う物にしているときに書く |
| `mic_device` | 空 | マイクの名前の一部。空なら PC の既定のマイク |
| `meetings_dir` | リポジトリの `meetings` | 会議のフォルダの置き場。既定のままだと、リポジトリを消すと記録も消える |
| `keep_audio_days` | 30 | 会議が終わってから音声ファイルを消すまでの日数（記録の文字・要点・議事録は消さない） |
| `manual_idle_end_min` | 30 | 「始めて」で始めた会議を、この分数だれも話さなければ、速記係が自分で終える（「終わった」を書き忘れたまま、マイクを取り続けないため）。0 なら終えない。アドオンで始まった会議には効かない |
| `discord_client_id`・`discord_client_secret` | 空 | Discord のアドオン: 開発者アプリの ID と秘密の鍵（[discord.md](discord.md)）。空なら Discord は見張らない |
| `asr_threads` | 2 | 文字起こしに使う CPU のスレッドの数 |
| `recheck_threads` | 0 | 会議のあとの聞き直しに使う CPU のスレッドの数。0 なら 4（CPU が少ない PC では、その半分）。増やしても速くならなかった |
| `min_silence_sec`・`max_speech_sec` | 0.5・20 | 1 発言の区切り（この秒数黙ったら区切る・この秒数を超えたら区切る） |
| `port` | 8765 | 速記係の番号。拡張（`extension/manifest.json`・`extension/config.js`）とスキルも 8765 で書いてあるので、変えない |

設定を変えたら、速記係を起動し直す。速記係が動いているかは、ブラウザで `http://127.0.0.1:8765/api/status` を開けば分かる（何か出れば動いている）。止めるのは次のコマンドで、そのあと上の `start-recorder.ps1` を動かす。

```powershell
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like '*recorder serve*' } | ForEach-Object { Stop-Process -Id $_.ProcessId }
```

## コマンド

リポジトリの一番上で、`.venv\Scripts\python.exe -m recorder <コマンド>` の形で動かす。

| コマンド | すること |
|---|---|
| `serve` | 速記係を動かす（`127.0.0.1:8765`）。ふだんは `scripts\start-recorder.ps1` から動かす |
| `setup` | モデルを取ってくる（入れるときの 1 回） |
| `setup --recheck` | 会議のあとの聞き直しに使うモデルも取ってくる（約 4.4 GB。使う人だけ） |
| `recheck <会議のフォルダ名> [--apply]` | 終わった会議の音を聞き直し、会議中の記録と並べる。`--apply` は、Claude が選んだ行だけを直した記録を作る。「もっと正確に」と頼むと会議用のセッションの Claude が動かすので、自分で打つことはない（[仕組み](architecture.md)の「会議のあとの聞き直し」） |
| `watch [--every 30] [--chat-every 120]` | 記録が増えた・会議が始まった／終わったを 1 行ずつ知らせる連絡係。`--chat-every` は、会議のチャットの欄も読む回の間隔（秒。その回の知らせに `チャットも読む` が付く）。会議用のセッションの Claude が回すので、自分で打つことはない |
| `find <言葉>…` | 前の会議の要点・議事録・記録から、言葉が全部入っている行を探す（会議名・日付・ファイル名つき）。要点のページの「過去の会議」（`http://127.0.0.1:8765/list`）でも同じ物を探せる |
| `cleanup` | 期限を過ぎた音声ファイルを消す（速記係も、起動したときと会議が始まるたびに消している） |
| `discord-login` | Discord のアドオン: 許可を取り直す（Discord の PC 版に許可の画面が出る） |

## 本物の会議なしで試す

開発用の試し。入れたあとに動くかを見るだけなら、上の「入れたら、その場で 1 分試す」で足りる。Claude に「本物の会議なしで試して」と頼めば、この節の手順を代わりに動かす。

3 人の作り話の会議（台本は `tests/fake_meet.py` の中。約 80 秒）を合成音声で音のファイルにし、速記係に本物の装置の代わりに流す。拡張の代わりの道具が「話している人」を送り、最後に名前が台本どおりかを数える。スピーカーからは何も鳴らない。

いつもの速記係（8765 番）が動いていてもぶつからないように、試しの速記係は 8766 番で動かし、会議のフォルダも別の所に置く。PowerShell の窓を 2 つ使う。窓 1 の最後のコマンド（試しの速記係）は、止めるまで動き続ける。動き出したら、窓 2 に移る。

**窓 1**（作って、試しの速記係を動かす）:

```powershell
cd "$env:USERPROFILE\kikimimi"
.venv\Scripts\python.exe tests\fake_meet.py make "$env:TEMP\kikimimi-test"
.venv\Scripts\python.exe -m recorder serve --test-audio "$env:TEMP\kikimimi-test" --meetings-dir "$env:TEMP\kikimimi-test\meetings" --port 8766 --no-discord
```

**窓 2**（会議を流して、数える）:

```powershell
cd "$env:USERPROFILE\kikimimi"
$env:KIKIMIMI_BASE = "http://127.0.0.1:8766"
.venv\Scripts\python.exe tests\fake_meet.py drive "$env:TEMP\kikimimi-test"
$m = Get-ChildItem "$env:TEMP\kikimimi-test\meetings" -Directory | Sort-Object Name | Select-Object -Last 1
.venv\Scripts\python.exe tests\fake_meet.py check $m.FullName "$env:TEMP\kikimimi-test"
```

- `make` は台本を音のファイル（自分の声 `mic.wav`・相手の声 `others.wav`）と時刻の表にする。声は全員同じなので、名前は「話している人」の知らせだけで決まる。
- `check` は、行ごとに `OK`・`NG` と、名前が合った行の数、発言の終わりから 1 行になるまでの遅れを出す。
- 自分の行の名前は、設定に `self_name` があればその名前、無ければ台本の「鈴木」になっていれば `OK`。すべての行が `OK` なら通っている。
- 終わったら、窓 1 を Ctrl+C で止める。

Discord のアドオンは、本物の Discord の代わりに偽の連携口を立てて試す（本物の Discord とトークンには触らない）。

```powershell
.venv\Scripts\python.exe tests\fake_discord.py unit
.venv\Scripts\python.exe tests\fake_discord.py drive "$env:TEMP\kikimimi-test"
```

`unit` は Discord のアドオンだけを試す（音もモデルも使わない。30 秒ほど）。`drive` は `make` で作ったフォルダを使い、Discord の試し用の速記係を自分で 8799 番に立てて（自分で止める）、会議を通しで試す。

拡張の試しは [extension/README.md](../extension/README.md) の「確かめ方」。

## 困ったとき

| 様子 | すること |
|---|---|
| 要点のページが「会議の始まりを待っています」のまま | アドオンの対象でない会議は、「始めて」ボタンを押すか、会議用のセッションに「始めて」と書くまで始まらない。アドオンを足した Meet・Discord で始まらないときは、下の行 |
| ボタンの横に「Claude がまだ待っていません」と出る | 会議用のセッションが、会議を待っていない。Claude のアプリで「/kikimimi」と打つと、15 秒ほどで消える。先にボタンを押しても記録は始まり、あとから「/kikimimi」と打てば、初めからの分の要点が出る |
| 「始めて」から 1 分半たっても、要点が出ない | `http://127.0.0.1:8765/api/status` の `recording` が `true` か、`lines` が増えているかを見る。`lines` が 0 のままなら、音が取れていない。`devices` に、いま音が出ている装置とマイクの名前があるかを見る |
| 要点のページの上に「相手の音が取れていません」 | 相手が話しているのに、相手の音が 30 秒以上届いていない。Meet や Discord のスピーカーが PC の既定と違う物なら、設定の `loopback_device` にその名前を書いて、速記係を起動し直す |
| 要点のページの上に「相手の名前が届いていません」（Meet） | 拡張が Meet の「話している」印を読めていない。拡張のボタンのポップアップで「読めている手がかり」を見て、[extension/README.md](../extension/README.md) の「壊れたとき」の順に直す。記録は続いていて、相手の行は、相手が 1 人ならその人、ほかは「相手」になる |
| 要点のページの上に「相手の名前が届いていません」（Discord） | 相手の「話し始めた」が連携口から届いていない（[discord.md](discord.md) の「まだ確かめていないこと」）。記録は続く |
| Discord の通話に入っても始まらない（アドオンを足してあるとき） | `http://127.0.0.1:8765/api/status` の `discord` を見る（[discord.md](discord.md) の「壊れたとき」） |
| 速記係が起動しない | `%USERPROFILE%\.kikimimi\recorder.log` を読む |
| 速記係が会議の途中で落ちた | `start-recorder.ps1` で起動し直す。その会議の記録は、落ちた所までで止まる |

## 置き場

| 場所 | 中身 |
|---|---|
| `<リポジトリ>\meetings\<日付>_<時刻>_meet\`（Discord は `_discord`、「始めて」で始めた会議は `_other`） | 1 つの会議の記録。GitHub には上げない（`.gitignore`）。中身は [architecture.md](architecture.md) の「会議のフォルダ」 |
| `%USERPROFILE%\.kikimimi\config.toml` | 設定 |
| `%USERPROFILE%\.kikimimi\models\` | モデル |
| `%USERPROFILE%\.kikimimi\recorder.log` | 速記係の記録（窓なしで動かしたとき） |
| `%USERPROFILE%\.kikimimi\discord_token.json` | Discord のトークン（速記係が書く） |
