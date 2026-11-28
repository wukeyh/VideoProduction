import json
import subprocess
import wave
from pathlib import Path

from src.planning.storyboard import split_narration

SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2


def synthesize(storyboard: dict, build: Path, config: dict) -> list[list[dict]]:
    folder = build / "speech"
    folder.mkdir(parents=True, exist_ok=True)
    segments = []
    manifest = []
    for scene in storyboard["scenes"]:
        scene_segments = []
        for index, text in enumerate(split_narration(scene["narration"]), 1):
            path = folder / f"{scene['id']}-{index:02}.wav"
            segment = {"text": text, "path": str(path)}
            scene_segments.append(segment)
            manifest.append(segment)
        segments.append(scene_segments)

    manifest_path = folder / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(Path(__file__).with_name("synthesize.ps1")),
            "-Manifest", str(manifest_path), "-Voice", config["voice"],
            "-Rate", str(config["speech_rate"]),
        ],
        check=True,
    )
    return segments


def read_pcm(path: str) -> tuple[bytes, int]:
    with wave.open(path, "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, SAMPLE_WIDTH, SAMPLE_RATE):
            raise ValueError(f"Unexpected narration format: {path}")
        frame_count = source.getnframes()
        return source.readframes(frame_count), frame_count


def silence(seconds: float) -> bytes:
    return bytes(round(seconds * SAMPLE_RATE) * SAMPLE_WIDTH)
