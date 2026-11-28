import json
import math
import subprocess
from pathlib import Path


def _run(ffmpeg: str, args: list[str]) -> None:
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def _stem(ffmpeg: str, clips: list[dict], duration: float, output: Path, gain: float = 0) -> None:
    if not clips:
        _run(ffmpeg, ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{duration:.9f}",
                      "-c:a", "pcm_f32le", str(output)])
        return
    inputs, chains, labels = [], [], []
    for index, clip in enumerate(clips):
        if clip.get("loop"):
            inputs.extend(["-stream_loop", "-1"])
        inputs.extend(["-i", clip["source"]])
        length = clip["duration"]
        filters = [
            f'atrim=start={clip.get("source_start", 0):.9f}:duration={length:.9f}', "asetpts=PTS-STARTPTS",
            "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
            f'volume={clip.get("volume_db", 0) + gain}dB',
        ]
        if clip.get("fade_in", 0):
            filters.append(f'afade=t=in:d={clip["fade_in"]:.9f}')
        if clip.get("fade_out", 0):
            filters.append(f'afade=t=out:st={max(0, length-clip["fade_out"]):.9f}:d={clip["fade_out"]:.9f}')
        filters.extend([f'adelay={round(clip["start"] * 48000)}S:all=1', "apad", f"atrim=duration={duration:.9f}"])
        label = f"a{index}"
        chains.append(f"[{index}:a]" + ",".join(filters) + f"[{label}]")
        labels.append(f"[{label}]")
    chains.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:dropout_transition=0[m]")
    _run(ffmpeg, [*inputs, "-filter_complex", ";".join(chains), "-map", "[m]",
                  "-t", f"{duration:.9f}", "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(output)])


def render_audio_mix(timeline: dict, build: Path, ffmpeg: str) -> tuple[Path, dict]:
    folder = build / "audio"
    folder.mkdir(exist_ok=True)
    duration = timeline["duration"]
    stems = {}
    for role in ("narration", "music", "effects"):
        clips = []
        for track in timeline["tracks"]:
            if track["kind"] == "audio" and track.get("role") == role and not track.get("muted"):
                clips.extend({**clip, "volume_db": clip.get("volume_db", 0) + track.get("gain_db", 0)}
                             for clip in track["clips"])
        if not clips and role != "narration":
            continue
        batches = []
        for index in range(0, len(clips), 16):
            path = folder / f"{role}-batch-{index//16}.wav"
            _stem(ffmpeg, clips[index:index+16], duration, path)
            batches.append(path)
        stem = folder / f"{role}.wav"
        if len(batches) == 1:
            batches[0].replace(stem)
        else:
            merged = [{"source": str(path), "start": 0, "duration": duration, "volume_db": 0} for path in batches]
            # Mix hierarchical batches to keep command lines bounded for long projects.
            while len(merged) > 16:
                next_level = []
                for index in range(0, len(merged), 16):
                    path = folder / f"{role}-merge-{len(merged)}-{index}.wav"
                    _stem(ffmpeg, merged[index:index+16], duration, path)
                    next_level.append({"source": str(path), "start": 0, "duration": duration, "volume_db": 0})
                merged = next_level
            _stem(ffmpeg, merged, duration, stem)
        stems[role] = stem

    settings = timeline.get("audio_settings", {})
    duck = settings.get("ducking", {})
    if "music" in stems and duck.get("enabled", True):
        output = folder / "music-ducked.wav"
        params = (f"threshold={duck.get('threshold', .025)}:ratio={duck.get('ratio', 8)}:"
                  f"attack={duck.get('attack_ms', 25)}:release={duck.get('release_ms', 250)}")
        _run(ffmpeg, ["-i", str(stems["music"]), "-i", str(stems["narration"]),
                      "-filter_complex", f"[0:a][1:a]sidechaincompress={params},apad,atrim=duration={duration:.9f}[m]",
                      "-map", "[m]", "-t", str(duration), "-c:a", "pcm_f32le", str(output)])
        stems["music"] = output

    inputs = []
    for path in stems.values():
        inputs.extend(["-i", str(path)])
    mix = folder / "mixed.wav"
    labels = "".join(f"[{index}:a]" for index in range(len(stems)))
    graph = labels + f"amix=inputs={len(stems)}:normalize=0:dropout_transition=0,"
    peak = settings.get("true_peak_dbtp", -1.5)
    if type(peak) not in (int, float) or not -9 <= peak <= 0:
        raise ValueError("Audio true_peak_dbtp must be between -9 and 0.")
    target = f"loudnorm=I={settings.get('loudness_lufs', -16)}:TP={peak}:LRA=11"
    # Measure the actual full mix, then pass measurements to the normalizer.
    analysis = subprocess.run([
        ffmpeg, "-hide_banner", "-nostats", *inputs, "-filter_complex",
        graph + target + ":print_format=json[m]", "-map", "[m]", "-f", "null", "-",
    ], check=True, capture_output=True, text=True)
    measured = json.loads(analysis.stderr[analysis.stderr.rfind("{"):analysis.stderr.rfind("}")+1])
    fields = {"measured_I": "input_i", "measured_TP": "input_tp", "measured_LRA": "input_lra",
              "measured_thresh": "input_thresh", "offset": "target_offset"}
    if all(math.isfinite(float(measured[key])) for key in fields.values()):
        target += ":" + ":".join(f"{name}={measured[key]}" for name, key in fields.items()) + ":linear=true"
    graph += target + f",aresample=48000,asetpts=N/SR/TB,apad,atrim=duration={duration:.9f}[m]"
    _run(ffmpeg, [*inputs, "-filter_complex", graph, "-map", "[m]", "-t", f"{duration:.9f}",
                  "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(mix)])
    return mix, stems
