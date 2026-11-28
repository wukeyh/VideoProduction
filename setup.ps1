$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable exited with code $LASTEXITCODE" }
}

Push-Location $root
try {
    Invoke-Checked 'node.exe' @('--version')
    Invoke-Checked 'py.exe' @('-3.12', '--version')
    if (-not (Test-Path -LiteralPath (Join-Path $root 'node_modules\hyperframes\bin\hyperframes.mjs'))) {
        Invoke-Checked 'npm.cmd' @('ci', '--no-audit', '--no-fund')
    }

    $tools = Join-Path $root 'cache\tools'
    New-Item -ItemType Directory -Path $tools -Force | Out-Null

    function Install-MediaTool {
        param([string]$Name, [string]$Package, [string]$Archive, [string[]]$Members)
        $target = Join-Path $tools "$Name.exe"
        if ((Test-Path -LiteralPath $target) -or (Get-Command "$Name.exe" -ErrorAction SilentlyContinue)) { return }
        $archivePath = Join-Path $tools $Archive
        if (-not (Test-Path -LiteralPath $archivePath)) {
            Invoke-Checked 'npm.cmd' @('pack', $Package, '--pack-destination', $tools)
        }
        Invoke-Checked 'tar.exe' (@('-xzf', $archivePath, '-C', $tools, '--strip-components', '1') + $Members)
    }

    Install-MediaTool -Name 'ffmpeg' -Package '@seydx/node-av-ffmpeg-win32-x64@7.1.0' -Archive 'seydx-node-av-ffmpeg-win32-x64-7.1.0.tgz' -Members @('package/ffmpeg.exe', 'package/LICENSE.md', 'package/licenses')
    Install-MediaTool -Name 'ffprobe' -Package '@ffprobe-installer/win32-x64@5.1.0' -Archive 'ffprobe-installer-win32-x64-5.1.0.tgz' -Members @('package/ffprobe.exe')

    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try { $synth.GetInstalledVoices() | ForEach-Object { Write-Output $_.VoiceInfo.Name } }
    finally { $synth.Dispose() }

    Write-Output 'Ready. Run: py -3.12 .\produce.py .\projects\demo\script.json'
}
finally { Pop-Location }
