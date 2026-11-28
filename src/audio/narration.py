import json
import subprocess
import wave
from pathlib import Path

from src.audio.cosyvoice import speak_cosyvoice
from src.editing.options import merge_settings, number
from src.planning.storyboard import split_narration
from src.subtitles.timing import WhisperAlignment

SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2
PACE_RATE_OFFSET = {"fast": 2, "normal": 0, "slow": -2}
PACE_SPEED = {"fast": 1.15, "normal": 1, "slow": .88}


def _voice(scene: dict, config: dict, editing: dict) -> dict:
    tts = editing.get("tts", {"provider": "windows", "profiles": {}, "cosyvoice": {}})
    selection = scene.get("voice", {})
    if isinstance(selection, str):
        selection = tts.get("profiles", {}).get(selection, {"speaker": selection})
    provider = selection.get("provider", tts["provider"])
    if provider not in {"windows", "cosyvoice"}:
        raise ValueError("Unknown voice provider.")
    defaults = {"speaker": config["voice"]} if provider == "windows" else tts.get("cosyvoice", {})
    voice = merge_settings(defaults, selection)
    voice["provider"] = provider
    pace = scene.get("pace", "normal")
    rate = voice.get("rate", config["speech_rate"])
    if not number(rate, -10, 10):
        raise ValueError("Windows speech rate must be between -10 and 10.")
    voice["rate"] = max(-10, min(10, round(rate + PACE_RATE_OFFSET[pace])))
    base_speed = voice.get("speed", 1)
    if not number(base_speed, .5, 2):
        raise ValueError("CosyVoice speed must be between 0.5 and 2.")
    voice["speed"] = max(.5, min(2, base_speed * PACE_SPEED[pace]))
    if "emotion" in scene:
        voice["emotion"] = scene["emotion"]
    return voice


def synthesize(storyboard: dict, build: Path, config: dict, editing: dict | None = None,
               ffmpeg: str | None = None, script_dir: Path | None = None) -> list[list[dict]]:
    editing = editing or {}
    folder = build / "speech"
    folder.mkdir(parents=True, exist_ok=True)
    segments, windows_tasks, remote_tasks = [], [], []
    for scene in storyboard["scenes"]:
        scene_segments = []
        voice = _voice(scene, config, editing)
        if voice.get("reference_audio") and script_dir:
            voice["reference_audio"] = str((script_dir / voice["reference_audio"]).resolve())
        for index, text in enumerate(split_narration(scene["narration"]), 1):
            path = folder / f"{scene['id']}-{index:02}.wav"
            timing = path.with_suffix(".timing.json")
            segment = {"text": text, "path": str(path), "rate": voice["rate"], "speaker": voice.get("speaker", ""),
                       "provider": voice["provider"], "timing_path": str(timing)}
            scene_segments.append(segment)
            if voice["provider"] == "windows":
                windows_tasks.append(segment)
            else:
                remote_tasks.append((segment, voice))
        segments.append(scene_segments)

    manifest = [segment for group in segments for segment in group]
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if windows_tasks:
        path = folder / "windows.json"
        path.write_text(json.dumps(windows_tasks, ensure_ascii=False), encoding="utf-8")
        subprocess.run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(Path(__file__).with_name("synthesize.ps1")),
            "-Manifest", str(path), "-Voice", config["voice"], "-Rate", str(config["speech_rate"]),
        ], check=True)

    for segment, voice in remote_tasks:
        if not ffmpeg:
            raise RuntimeError("FFmpeg is required for CosyVoice audio.")
        Path(segment["timing_path"]).unlink(missing_ok=True)
        speak_cosyvoice(segment["text"], voice, Path(segment["path"]), ffmpeg)

    alignment = editing.get("alignment", {"mode": "auto"})
    mode = alignment.get("mode", "auto")
    aligner = None
    for segment in manifest:
        events, source = [], "estimated"
        timing = Path(segment["timing_path"])
        if mode != "estimated" and timing.is_file():
            events = json.loads(timing.read_text(encoding="utf-8"))
            source = "sapi"
        if mode == "whisper":
            if aligner is None:
                cache = Path(__file__).resolve().parents[2] / "cache" / "whisper"
                aligner = WhisperAlignment(alignment.get("whisper_model", "base"), cache)
            events = aligner.events(segment["text"], Path(segment["path"]))
            source = "whisper" if events else "estimated"
        segment["events"], segment["timing_source"] = events, source
    return segments


def read_pcm(path: str) -> tuple[bytes, int]:
    with wave.open(path, "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, SAMPLE_WIDTH, SAMPLE_RATE):
            raise ValueError(f"Unexpected narration format: {path}")
        frame_count = source.getnframes()
        return source.readframes(frame_count), frame_count


def silence(seconds: float) -> bytes:
    return bytes(round(seconds * SAMPLE_RATE) * SAMPLE_WIDTH)
