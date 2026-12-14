# 一键打包：生成单文件绿色版 dist\TopMostPro.exe
# 具体排除项、Tcl 编码表裁剪都在 TopMostPro.spec 里，改打包参数请改那个文件。
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "未找到 .venv，请先执行：" -ForegroundColor Yellow
    Write-Host "  python -m venv .venv"
    Write-Host "  .\.venv\Scripts\pip install pyinstaller"
    exit 1
}

& $py -m PyInstaller --noconfirm --clean --upx-dir tools "TopMostPro.spec"

if (Test-Path "dist\TopMostPro.exe") {
    $size = [math]::Round((Get-Item "dist\TopMostPro.exe").Length / 1MB, 2)
    Write-Host "打包完成：dist\TopMostPro.exe ($size MB)" -ForegroundColor Green
}
