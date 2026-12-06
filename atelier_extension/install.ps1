# 3DDesigner の AtelIer 拡張を、拡張の置き場へ入れる
# 置き場: C:\ProgramData\AtelIer\extensions\3DDesigner\（本体の load_dropins が読む）
# 途中失敗で半端なインストールを残さないよう、一度ステージングへ全部
# コピーしてから置き場へ移す。拡張が使うのは mesh_core.py だけ
# （visual_hull.py は拡張のどこからも使わないので運ばない）。
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dst = Join-Path $env:ProgramData "AtelIer\extensions\3DDesigner"
$staging = Join-Path $env:TEMP "3DDesigner-extension-staging"
if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
New-Item -ItemType Directory -Force $staging | Out-Null
try {
    Copy-Item (Join-Path $PSScriptRoot "*") $staging -Recurse -Force
    Copy-Item (Join-Path $root "mesh_core.py") $staging -Force
    New-Item -ItemType Directory -Force $dst | Out-Null
    Copy-Item (Join-Path $staging "*") $dst -Recurse -Force
} finally {
    if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
}
Write-Host "3DDesigner 拡張を $dst に入れました。AtelIer を起動すると「3Dデザイン」のメニューが出ます。"
