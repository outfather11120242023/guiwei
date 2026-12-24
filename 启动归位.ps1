# 归位 · 桌面收纳盒 —— 原生桌面版启动入口
#
# 本机开启了 Windows「智能应用控制」：旧版的 .vbs（wscript.exe）、.cmd 与带隐藏参数的
# 快捷方式入口都曾被拦截。本入口不经过脚本宿主，也不创建快捷方式或写入注册表；
# 它由系统自带的 powershell.exe 直接调用随应用内置的 pythonw.exe 打开原生窗口。
#
# 用法：右键本文件 →「使用 PowerShell 运行」，或在终端执行：
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\启动归位.ps1

$ErrorActionPreference = 'Stop'
$app = $PSScriptRoot
$pythonw = Join-Path $app 'runtime\python\pythonw.exe'
$appfile = Join-Path $app 'desktop.pyw'
$data = Join-Path $app 'data'

try {
    if (-not (Test-Path -LiteralPath $pythonw)) { throw 'Bundled Python runtime not found.' }
    if (-not (Test-Path -LiteralPath $appfile)) { throw 'app.pyw not found.' }
    Start-Process -FilePath $pythonw -ArgumentList ('"' + $appfile + '"') -WorkingDirectory $app
}
catch {
    try {
        if (-not (Test-Path -LiteralPath $data)) { New-Item -ItemType Directory -Path $data -Force | Out-Null }
        $message = '[' + (Get-Date -Format o) + '] ' + $_.Exception.Message
        Add-Content -LiteralPath (Join-Path $data 'launch-error.log') -Value $message -Encoding UTF8
    }
    catch { }
    exit 1
}
