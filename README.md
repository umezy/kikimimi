# ききみみ（kikimimi）

**kikimimi は、自分だけに見える会議中アシスタントです。会話に出たことを頼まれる前に調べ、会議が終わったら議事録も書きます。**

会議の最中から音を聞き取り、要点と議事録を書く Claude Code のスキル（Claude Code に足す手順書と、PC の中で動く小さなプログラム）。Windows と Mac で動く。PC から出る音とマイクをそのまま聞くので、会議のサービスを選ばない。

入れるときにすることは、Claude に頼みの文を 1 つ貼るだけ（下の「はじめる」）。入れたあと、会議のたびに自分ですることは 3 つ。

1. 会議の前に、Claude のデスクトップアプリの Code タブで「/kikimimi」と打つ。
2. 会議が始まったら「始めて」ボタンをおす。
3. 会議が終わったら「終わった」と書く。

この 3 つをする間に、次のことが起きる。

![会議の音を速記係が文字にし、連絡係が増えた発言をまとめて Claude に届け、Claude が要点を書いて画面の右の欄に出すまでの流れ](docs/figs/how-it-works-short.svg)

始まりから終わりまでのくわしい図は、[仕組み](docs/architecture.md)にある。

PC が出す音を、まるごと相手の音として取るので、Google Meet に限らず Discord などでも使用可能。

## ききみみの特長

- **ただのスキルなので、いつもの環境のまま使える。** いつものフォルダの資料・ほかのスキル・つないだアプリ（Slack や Google ドライブなど）を、会議中も使える。モデルも選べる。会議が終わったら、そのまま続きの作業を頼める。
- **会議の最中も、何を話したかが見える。** いま話していること・やることと決まったこと・ここまでの話の順に、15・30・60 秒のうち、選んだ間隔で書き換わる。会議が終わると、議事録まで書かれる。
- **言われる前に調べる。** 「あれ何だっけ」「前に見た図を探している」のような話が出ると、Web と手元のファイルを調べて、出どころのリンクつきで要点に載せる。会議中に質問すれば、その場で答える。
- **速くて軽い。** 話し終えてから 1 秒ほどで文字になる。会議の無い間に使うメモリは約 80 MB。
- **音は PC の外に出ない。** 文字起こしは、PC の中でする。Claude（Anthropic）に渡るのは、文字にした物だけ。音声ファイルは、30 日たつと、次に使うときに消える。
- **API キーも、文字起こしのサービスの料金もいらない。** 要点と議事録は、会議用のセッション（Claude Code）が書く。使うのは、Claude Code が使える Claude のプランの使用量だけ。

## 会議中の画面でできること

会議の間は、Claude のデスクトップアプリに 2 つの欄が並ぶ。左が、Claude と話すセッション（1〜2）。右が、Claude が会議の要点を書いていく欄（3〜5）。会議が始まるまでは、右の欄のいちばん上に「始めて」ボタンが出ている。

![会議の最中の画面。左の欄で Claude に質問し、右の欄に会議の要点が書かれていく。いま話していることの中に、Claude が調べたことが、虫めがねの印と出どころのリンクつきで載っている。できることに 1 から 5 の番号が付いている](docs/figs/screen.svg)

1. 会議の話について、その場で質問できる。
2. ファイルを渡して、話の中身と見比べてもらえる。
3. 要点の更新の間隔を選べる。
4. 会議が進むと、Claude が自動で要点を書き足し、古くなった所は直す。
5. 頼まなくても Claude が調べた物が、出どころのリンクつきで載る。

会議のあとは、次のこともできる。

- 右の欄に出た議事録の時刻を押して、その前後の文字起こしを確かめる。
- 左の欄に「もっと正確に」と書いて、録ってある音から議事録を直してもらう（30 日以内）。

## ほかの会議 AI との違い

会議中に働く AI を 4 つ並べた。いちばん近いのは Hedy。

- ききみみの印は、作者が自分の PC で確かめたことで付けた。ほかの 4 つの印は、公式ページに書いてあったことで付けた（2026-12-23 時点）。使い比べてはいない。

| | ききみみ<br>（スキル） | Hedy<br>（アプリ） | Fireflies<br>（アプリかボット） | Claude Meetings<br>（Meet に入る Claude） | Google Meet の Gemini<br>（Meet の機能） |
|---|---|---|---|---|---|
| 頼&NoBreak;ま&NoBreak;な&NoBreak;く&NoBreak;て&NoBreak;も&NoBreak;調&NoBreak;べ&NoBreak;る | ○ Web と PC の中を調べて、答えを出す | △ 質問の案と話す材料を出す | △ 話題の候補を出す | － 書いてあるのは、頼んだときの答えだけ | － |
| 自&NoBreak;分&NoBreak;の&NoBreak;資&NoBreak;料&NoBreak;を&NoBreak;使&NoBreak;え&NoBreak;る | ○ PC の中のファイルを探して読む。頼めば、そのファイルを直す | △ 渡したファイルと過去の会議 | △ 登録した資料（営業向けの機能） | △ Claude につないだツール | △ Gmail・カレンダーなど |
| 自&NoBreak;分&NoBreak;だ&NoBreak;け&NoBreak;に&NoBreak;見&NoBreak;え&NoBreak;る | ○ 会議に入らず、相手に何も出ない | ○ 会議に入らず、相手に何も送らない | △ ふつうはボットが入る（PC のアプリなら入らない） | × 参加者として入り、答えは全員に見える | △ 答えは自分だけ。自動メモを使うと、全員に通知される |
| 使&NoBreak;え&NoBreak;る&NoBreak;会&NoBreak;議&NoBreak;ア&NoBreak;プ&NoBreak;リ | ○ PC から音が出れば何でも | ○ Zoom・Teams・Webex・Meet など | ○ Meet・Zoom・Teams・Discord など | △ Meet だけ | △ Meet が中心（自動メモは対面や Zoom でも） |
| 対&NoBreak;応&NoBreak;言&NoBreak;語 | △ 日本語だけ | ○ 日本語も | △ 英語が中心（ほかの言葉はベータ版） | － | ○ 日本語も |
| 無&NoBreak;料&NoBreak;で&NoBreak;使&NoBreak;え&NoBreak;る | ○（ただし、Claude のプランの使用量を使う） | × 無料は月 5 時間まで | × 無料プランはあるが、話題の候補は有料 | △ Claude の Team・Enterprise プランが要る | △ 対象の Google Workspace などが要る |

出どころ: Hedy（[自動の提案](https://www.hedy.ai/help/automatic-suggestions/)・[音声](https://www.hedy.ai/help/speech-recognition-providers-in-hedy/)・[料金](https://www.hedy.ai/pricing)）、Fireflies（[会議中の機能](https://guide.fireflies.ai/articles/2679406774-live-assist-sales-assist-fireflies-desktop-app-real-time-notes-answers-suggestions)・[ボットなしの録音](https://guide.fireflies.ai/articles/6666374717-how-to-record-meetings-without-a-bot-on-the-fireflies-desktop-app)）、Claude Meetings（[発表](https://claude.com/resources/articles/claude-meetings)・[ヘルプ](https://support.claude.com/en/articles/18325154)）、Google Meet（[Gemini に相談](https://support.google.com/meet/answer/16024610?hl=ja)・[自動メモ](https://support.google.com/meet/answer/14754931?hl=ja)）。

ききみみが弱い所:

- 日本語だけ。スマホでは使えない。
- Claude のプランの使用量を使う。
- 会議の相手に知らせる仕組みも、チームで共有する仕組みも無い。

## はじめる

Claude のデスクトップアプリを使う。

Code タブ（Claude Code）で新しいセッションを開き（どのフォルダで開いてもよい）、次を貼る。

```text
https://github.com/umezy/kikimimi のスキル「ききみみ」を入れてください。
- ホームのフォルダの kikimimi に clone し、docs/setup.md の「入れる」のとおりに入れる。
- 入れ終わったら、skills/kikimimi/SKILL.md の「入れた直後に 1 分試す」をする。
```

文字起こしのモデル（約 630 MB）と Python の環境（約 130 MB）がなければダウンロードされます。

## 使う前に

- **会議の相手への知らせと、録音の決まりは、自分で確かめる。** 録音や文字起こしに相手の同意が要るかは、国や地域の法律・所属先・会議の場（Discord のサーバーなど）の決まりに従う。
- **Windows 11 か、macOS 14.2 以降の Mac で使う。**
- **日本語の会議だけ。** 文字起こしのモデルが日本語版なので、英語の発言はうまく文字にならない。
- **PC が出す音は、まるごと相手の音として取る。** ほかのタブの動画や通知音も、相手の発言として混ざる。
- **Claude は、手元のファイルと、つないである道具も読む。**

## アドオン

無くても使える。Google Meet と Discord（PC アプリ）では、アドオンを足すと、会議に入るだけで記録が始まり、出ると終わる。話した人の名前も付く（付かない人もいる）。会議の前に「/kikimimi」と打つのは同じ。

足すときは、Claude に次のように書く。Claude が 1 手ずつ案内する。

- **「ききみみの Meet のアドオンを入れて」** Chrome か Edge に、ききみみの拡張を入れる（[手順](docs/setup.md)）。
- **「ききみみの Discord のアドオンを入れて」** Discord の開発者のページで、自分用の登録を 1 つ作る（[手順](docs/discord.md)）。

## 詳しく

| ページ | ひとことで |
|---|---|
| [仕組み](docs/architecture.md) | 部品と流れ、名前の付け方、PC の外に出るもの、試した結果 |
| [入れ方と使い方](docs/setup.md) | 手で入れる手順、入れた直後の試し、アドオンの足し方、設定、コマンド、困ったとき |
| [Discord のアドオン](docs/discord.md) | 開発者アプリの登録、仕組み、規約について |
| [Meet のアドオン（拡張）](extension/README.md) | 入れ方、Meet のページから何を読んでいるか、壊れたときの直し方 |
| [速記係の受け口](docs/recorder-api.md) | 拡張から速記係へ送る知らせの形 |
| [スキルの手順](skills/kikimimi/SKILL.md) | 会議用のセッションの Claude が読む手順 |

## 新しい知らせと感想

更新の知らせと、使い方の小ネタは、作者の X（[@umezu_y](https://x.com/umezu_y)）に書いている。使ってみた感想も、そこで受け付けている。うまく動かないときは、[Issues](https://github.com/umezy/kikimimi/issues) に書いてほしい。

## ライセンス

このリポジトリは MIT（[LICENSE](LICENSE)）。Meet のアドオンの一部は、[anarlog](https://github.com/fastrepl/anarlog)（MIT）のコードをもとにした（[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。

文字起こしのモデル（NVIDIA の [Parakeet 日本語版](https://huggingface.co/nvidia/parakeet-tdt_ctc-0.6b-ja)、CC BY 4.0）とライブラリは、このリポジトリには入っていない。入れるときに配布元から取ってくるので、それぞれのライセンスに従う。
