#!/bin/bash
# 速記係を裏で起動する（もう動いていれば何もしない）。Mac 用。Windows は start-recorder.ps1。記録は ~/.kikimimi/recorder.log
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
url='http://127.0.0.1:8765'
if curl -sf -m 2 "$url/health" >/dev/null; then
    echo '速記係はもう動いています'
    exit 0
fi
mkdir -p "$HOME/.kikimimi"
# 呼んだ側（Claude のセッションやターミナル）を閉じても動き続けるように、別のセッションにして切り離す
"$repo/.venv/bin/python" - "$repo" <<'PY'
import subprocess, sys
from pathlib import Path

repo = Path(sys.argv[1])
with open(Path.home() / ".kikimimi" / "recorder.log", "ab") as log:
    subprocess.Popen([str(repo / ".venv/bin/python"), "-u", "-m", "recorder", "serve"], cwd=repo,
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
PY
for _ in $(seq 40); do
    sleep 1
    if curl -sf -m 2 "$url/health" >/dev/null; then
        echo "速記係を起動しました（$url/）"
        exit 0
    fi
done
echo '速記係が 40 秒たっても返事をしません。~/.kikimimi/recorder.log を見てください'
exit 1
