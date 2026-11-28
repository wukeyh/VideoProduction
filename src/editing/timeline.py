import json
import math
import wave
from pathlib import Path

from src.audio.narration import SAMPLE_RATE, SAMPLE_WIDTH, read_pcm, silence
from src.planning.storyboard import PACE


def build_timeline(storyboard: dict, segments: list[list[dict]], build: Path, config: dict) -> dict:
    scenes, captions = [], []
    position = 0
    audio_path = build / "narration.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setparams((1, SAMPLE_WIDTH, SAMPLE_RATE, 0, "NONE", "not compressed"))

        def write_silence(seconds: float) -> int:
            samples = silence(seconds)
            audio.writeframes(samples)
            return len(samples) // SAMPLE_WIDTH

        for scene, scene_segments in zip(storyboard["scenes"], segments, strict=True):
            pace = PACE[scene.get("pace", "normal")]
            start = position
            position += write_silence(config["lead_seconds"] * pace)
            for index, segment in enumerate(scene_segments):
                pcm, count = read_pcm(segment["path"])
                captions.append({
                    "text": segment["text"],
                    "start": position / SAMPLE_RATE,
                    "end": (position + count) / SAMPLE_RATE,
                })
                audio.writeframes(pcm)
                position += count
                if index + 1 < len(scene_segments):
                    position += write_silence(config["gap_seconds"] * pace)
            position += write_silence(config["tail_seconds"] * pace)
            end_frame = math.ceil(position * config["fps"] / SAMPLE_RATE)
            position += write_silence(end_frame / config["fps"] - position / SAMPLE_RATE)
            scenes.append({
                **scene,
                "start": start / SAMPLE_RATE,
                "duration": (position - start) / SAMPLE_RATE,
            })

    timeline = {
        "title": storyboard["title"],
        "width": config["width"],
        "height": config["height"],
        "fps": config["fps"],
        "duration": position / SAMPLE_RATE,
        "scenes": scenes,
        "captions": captions,
    }
    for field in ("brief", "planner"):
        if field in storyboard:
            timeline[field] = storyboard[field]
    (build / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    return timeline
