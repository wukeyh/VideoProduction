import json
import math
import wave
from pathlib import Path

from src.audio.narration import SAMPLE_RATE, SAMPLE_WIDTH, read_pcm, silence
from src.audio.planning import build_audio_tracks, nearest_beat
from src.editing.options import merge_settings
from src.editing.tracks import build_visual_tracks, validate_timeline
from src.planning.storyboard import PACE
from src.subtitles.timing import word_timings


def build_timeline(storyboard: dict, segments: list[list[dict]], build: Path, config: dict,
                   editing: dict | None = None, audio_plan: dict | None = None,
                   script_dir: Path | None = None, root: Path | None = None, ffprobe: str | None = None) -> dict:
    scenes, captions, voice_clips, beat_matches = [], [], [], []
    position = 0
    audio_path = build / "narration.wav"
    editing = editing or {}
    with wave.open(str(audio_path), "wb") as audio:
        audio.setparams((1, SAMPLE_WIDTH, SAMPLE_RATE, 0, "NONE", "not compressed"))

        def write_silence(seconds: float) -> int:
            samples = silence(max(0, seconds))
            audio.writeframes(samples)
            return len(samples) // SAMPLE_WIDTH

        for scene_index, (scene, scene_segments) in enumerate(zip(storyboard["scenes"], segments, strict=True)):
            pace = PACE[scene.get("pace", "normal")]
            start = position
            position += write_silence(config["lead_seconds"] * pace)
            style = merge_settings(editing.get("subtitles", {}), scene.get("subtitle", {}))
            keywords = [*scene.get("subtitle_keywords", []), *scene.get("asset_keywords", [])]
            for index, segment in enumerate(scene_segments):
                pcm, count = read_pcm(segment["path"])
                clip_start, duration = position / SAMPLE_RATE, count / SAMPLE_RATE
                words, source = word_timings(segment["text"], duration, segment.get("events"), segment.get("timing_source", "estimated"), keywords)
                captions.append({
                    "text": segment["text"], "start": clip_start, "end": clip_start + duration,
                    "words": [{**word, "start": word["start"] + clip_start, "end": word["end"] + clip_start}
                              for word in words], "timing_source": source, "style": style,
                })
                voice_clips.append({
                    "id": f'{scene["id"]}-voice-{index+1:02}', "type": "audio", "source": str(Path(segment["path"]).resolve()),
                    "start": clip_start, "duration": duration, "volume_db": 0, "speaker": segment.get("speaker", ""),
                    "provider": segment.get("provider", "windows"), "text": segment["text"],
                })
                audio.writeframes(pcm)
                position += count
                if index + 1 < len(scene_segments):
                    position += write_silence(config["gap_seconds"] * pace)
            tail_seconds = config["tail_seconds"] * pace
            nominal_end = position / SAMPLE_RATE + tail_seconds
            beat = nearest_beat(audio_plan, nominal_end, position / SAMPLE_RATE + .06) if audio_plan and scene_index < len(storyboard["scenes"]) - 1 else None
            if beat is not None:
                frame = round(beat * config["fps"])
                target = max(position, round(frame * SAMPLE_RATE / config["fps"]))
                position += write_silence((target - position) / SAMPLE_RATE)
                beat_matches.append({"scene": scene["id"], "beat": beat, "cut": position / SAMPLE_RATE})
            else:
                position += write_silence(tail_seconds)
                end_frame = math.ceil(position * config["fps"] / SAMPLE_RATE)
                position += write_silence(end_frame / config["fps"] - position / SAMPLE_RATE)
            scenes.append({**scene, "start": start / SAMPLE_RATE, "duration": (position - start) / SAMPLE_RATE})

    timeline = {
        "schema_version": 2, "title": storyboard["title"], "width": config["width"], "height": config["height"],
        "fps": config["fps"], "duration": position / SAMPLE_RATE, "scenes": scenes, "captions": captions,
        "audio_settings": editing.get("audio", {}), "beat_sync": beat_matches,
    }
    for field in ("brief", "planner"):
        if field in storyboard:
            timeline[field] = storyboard[field]
    timeline["tracks"] = build_visual_tracks(timeline) + [
        {"id": "narration", "kind": "audio", "role": "narration", "clips": voice_clips},
        *build_audio_tracks(timeline, audio_plan, script_dir, root, ffprobe),
    ]
    validate_timeline(timeline)
    (build / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    return timeline
