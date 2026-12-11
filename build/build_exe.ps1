# 打包成 exe（Windows）
#
#   .\build\build_exe.ps1
#
# 产物：
#   dist\WavVolumeTool\WavVolumeTool.exe   可直接运行（onedir，启动快、不需解包）
#   dist\WAV-Volume-Tool.zip               发给别人用的压缩包

param(
    [string]$Python = "python",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (-not $SkipTests) {
        Write-Host "==> 运行自检" -ForegroundColor Cyan
        & $Python test_wav_gain.py
        if ($LASTEXITCODE -ne 0) { throw "自检未通过，已中止打包" }
    }

    Write-Host "==> 准备 PyInstaller" -ForegroundColor Cyan
    & $Python -m pip install --disable-pip-version-check -q --upgrade pyinstaller numpy
    if ($LASTEXITCODE -ne 0) { throw "pip install 失败" }

    Write-Host "==> 打包" -ForegroundColor Cyan
    & $Python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name WavVolumeTool `
        --icon "$PSScriptRoot\app.ico" `
        --distpath "$root\dist" `
        --workpath "$root\build\_work" `
        --specpath "$root\build" `
        --exclude-module matplotlib --exclude-module pandas --exclude-module scipy `
        --exclude-module IPython --exclude-module pytest --exclude-module unittest `
        "$root\wav_gain_gui.py"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

    $zip = Join-Path $root "dist\WAV-Volume-Tool.zip"
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Write-Host "==> 压缩" -ForegroundColor Cyan
    Compress-Archive -Path "$root\dist\WavVolumeTool" -DestinationPath $zip -CompressionLevel Optimal

    $exe = Join-Path $root "dist\WavVolumeTool\WavVolumeTool.exe"
    $mb = [math]::Round((Get-Item $zip).Length / 1MB, 1)
    Write-Host ""
    Write-Host "完成：" -ForegroundColor Green
    Write-Host "  exe : $exe"
    Write-Host "  zip : $zip  ($mb MB)"
}
finally {
    Pop-Location
}
