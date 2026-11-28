param(
    [Parameter(Mandatory=$true)][string]$Manifest,
    [Parameter(Mandatory=$true)][string]$Voice,
    [int]$Rate=0
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$tasks = Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $synth.SelectVoice($Voice)
    $synth.Rate = $Rate
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(
        24000,
        [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono
    )
    foreach ($task in $tasks) {
        $synth.Rate = if ($null -ne $task.rate) { [int]$task.rate } else { $Rate }
        $synth.SetOutputToWaveFile($task.path, $format)
        $synth.Speak([string]$task.text)
        $synth.SetOutputToNull()
    }
}
finally {
    $synth.Dispose()
}
