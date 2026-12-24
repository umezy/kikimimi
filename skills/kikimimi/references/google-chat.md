# 会議のチャットを読む（Google Chat）

Google Workspace の会議では、Meet の右の欄のチャットが Google Chat のスペースになっていることがある。Claude in Chrome で同じスペースを別のタブに開くと、会議の画面に触らずに読める。読むだけで、投稿はしない。

## 開く

1. 会議に入っているアカウントの Chrome の窓を選び、`https://chat.google.com/` を新しいタブで開く。会議のタブは動かさない。
2. 左の一覧から、会議と同じ名前のスペースを探す。一覧の項目の `data-group-id` 属性から ID を取り、`https://chat.google.com/app/chat/<ID>` を開く。

一覧に無ければ、その会議のチャットは Meet の画面の中だけにある。Meet のタブの右の欄を読む。ミュートや退出を誤って押さないように、会議の画面は操作しない（チャットの欄が閉じていれば、ユーザーに開いてもらう）。

## 読む

初めの 1 回だけ、`javascript_tool` で読み取りの関数を置く。

```js
window.__chat=(since=0)=>[...document.querySelectorAll('div[data-topic-id][data-local-sort-time-msec]')].map(w=>{const t=+w.getAttribute('data-local-sort-time-msec');const s=w.querySelector('span[data-message-id][data-name]')||w.querySelector('span[data-message-id]');const n=s?(s.getAttribute('data-name')||s.innerText):'';const x=(w.innerText||'').split('\n').map(a=>a.trim()).filter(a=>a&&a!==','&&a!==n&&!/^(たった今|\d+ 分|\d+:\d+)$/.test(a)).join(' / ');return{t,line:new Date(t).toTimeString().slice(0,8)+' '+n+': '+x.slice(0,300)}}).filter(o=>o.t>since).sort((a,b)=>a.t-b.t)
```

行の最後に `チャットも読む` が付いた `記録 +N 行` が来たら（会議の初め・そのあとは 2 分おき・会議の最後）、`window.__chat(<前に読んだ最後の t>)` で新しい投稿だけを読む。印の無い回は読まない（読むときの決まりは、SKILL.md の 3 の「チャットの欄を読む回」）。返る `t` は投稿の時刻（ミリ秒）で、`meeting.json` の `t`（記録の始まり）を引くと `record.txt` の `[分:秒]` と並べられる。

- 前の投稿は、`div[jsname="iyUusd"]` を上へスクロールすると読み込まれる。会議に途中から入ったときは、始めまで読む。
- Google Chat のページの作りが変わると、上の関数は空の配列を返す。そのときは `get_page_text` で読む。
- リンクや画像の投稿は本文が短く出る。話の中心になっていれば、そのリンクを開いて中身を見る。
