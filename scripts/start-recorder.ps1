# 速記係を窓なしで起動する（もう動いていれば何もしない）。記録は %USERPROFILE%\.kikimimi\recorder.log
# スタートアップに置くなら、このファイルを指すショートカットを作る:
#   powershell -WindowStyle Hidden -ExecutionPolicy Bypass -File <このファイル>
$repo = Split-Path -Parent $PSScriptRoot
try {
    Invoke-WebRequest -Uri 'http://127.0.0.1:8765/health' -UseBasicParsing -TimeoutSec 2 | Out-Null
    Write-Output '速記係はもう動いています'
    exit 0
} catch {}
# 出力の管を渡さないように、リダイレクトは使わない（呼んだ側が速記係の終わりを待ってしまうため）
Start-Process -FilePath (Join-Path $repo '.venv\Scripts\pythonw.exe') -ArgumentList '-m', 'recorder', 'serve' -WorkingDirectory $repo
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 1
    try {
        Invoke-WebRequest -Uri 'http://127.0.0.1:8765/health' -UseBasicParsing -TimeoutSec 2 | Out-Null
        Write-Output '速記係を起動しました（http://127.0.0.1:8765/）'
        exit 0
    } catch {}
}
Write-Output '速記係が 40 秒たっても返事をしません。%USERPROFILE%\.kikimimi\recorder.log を見てください'
exit 1
