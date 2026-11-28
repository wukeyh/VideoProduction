param(
    [Parameter(Mandatory=$true)][string]$Manifest,
    [Parameter(Mandatory=$true)][string]$Voice,
    [int]$Rate=0
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
Add-Type -ReferencedAssemblies ([System.Speech.Synthesis.SpeechSynthesizer].Assembly.Location) -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Speech.Synthesis;
using System.Speech.AudioFormat;

public class VideoSpeechEvent {
    public int position { get; set; }
    public int length { get; set; }
    public double seconds { get; set; }
    public string text { get; set; }
}

public static class VideoSpeechTiming {
    public static List<VideoSpeechEvent> Speak(SpeechSynthesizer synth, string text, string path, SpeechAudioFormatInfo format) {
        var timings = new List<VideoSpeechEvent>();
        EventHandler<SpeakProgressEventArgs> handler = (sender, e) => {
            lock (timings) {
                timings.Add(new VideoSpeechEvent { position = e.CharacterPosition, length = e.CharacterCount,
                    seconds = e.AudioPosition.TotalSeconds, text = e.Text });
            }
        };
        synth.SpeakProgress += handler;
        try {
            synth.SetOutputToWaveFile(path, format);
            synth.Speak(text);
            synth.SetOutputToNull();
        } finally {
            synth.SpeakProgress -= handler;
        }
        return timings;
    }
}
'@
$tasks = Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(
        24000,
        [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono
    )
    foreach ($task in $tasks) {
        $synth.SelectVoice($(if ($task.speaker) { $task.speaker } else { $Voice }))
        $synth.Rate = if ($null -ne $task.rate) { [int]$task.rate } else { $Rate }
        $events = [VideoSpeechTiming]::Speak($synth, [string]$task.text, $task.path, $format)
        if ($task.timing_path) {
            $json = ConvertTo-Json -InputObject @($events) -Depth 4
            [IO.File]::WriteAllText($task.timing_path, $json, (New-Object System.Text.UTF8Encoding($false)))
        }
    }
}
finally {
    $synth.Dispose()
}
