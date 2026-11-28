import json
import re
from copy import deepcopy
from pathlib import Path

from src.editing.options import (
    number, timed_keyframes, validate_visual_edit, validate_subtitle_style,
)
from src.planning.storyboard import MEDIA_TYPES, LAYOUTS, MOTIONS, scene_asset_references, scene_asset_ranges, validate_storyboard
from src.subtitles.timing import word_timings

OVERLAP_TRANSITIONS = {"crossfade", "blur", "wipe", "push"}


def _transition(scene: dict, previous: dict, fps: int) -> dict | None:
    type_name = scene.get("transition", "cut")
    if type_name not in OVERLAP_TRANSITIONS:
        return None
    seconds = min(scene.get("transition_duration", .45), scene["duration"] * .35, previous["duration"] * .35)
    length = min(round(seconds * fps) / fps, seconds)
    if length <= 0:
        return None
    return {"type": type_name, "duration": length}


def _visual_clip(clip_id: str, kind: str, start: float, duration: float, edit: dict, **fields) -> dict:
    return {
        "id": clip_id, "type": kind, "start": start, "duration": duration,
        "transform": edit.get("transform", {}), "keyframes": timed_keyframes(edit, duration),
        **{key: edit[key] for key in ("playback", "grade", "box") if key in edit},
        **fields,
    }


def build_visual_tracks(timeline: dict) -> list[dict]:
    scenes = timeline["scenes"]
    incoming = [None] + [_transition(scene, previous, timeline["fps"]) for previous, scene in zip(scenes, scenes[1:])]
    main, secondary, graphics, overlays = [], [], [], []
    for index, scene in enumerate(scenes):
        start, nominal = scene["start"], scene["duration"]
        transition_in = incoming[index]
        transition_out = incoming[index + 1] if index + 1 < len(incoming) else None
        tail = transition_out["duration"] if transition_out else 0
        duration = min(timeline["duration"] - start, nominal + tail)
        graphics.append(_visual_clip(
            scene["id"], "scene", start, duration, scene, scene=deepcopy(scene),
            nominal_duration=nominal, transition_in=transition_in, transition_out=transition_out,
        ))
        pairs = zip(scene_asset_references(scene), scene_asset_ranges(scene), strict=True)
        edits = scene.get("media_edits", [])
        for slot, (reference, source_range) in enumerate(pairs, 1):
            edit = {**({"grade": scene["grade"]} if "grade" in scene else {}),
                    **(edits[slot - 1] if slot <= len(edits) else {})}
            offset = edit.get("at", 0) * nominal
            length = edit.get("duration", 1 - edit.get("at", 0)) * nominal
            reaches_end = abs(offset + length - nominal) < .001
            clip_tail = tail if reaches_end else 0
            clip = _visual_clip(
                f'{scene["id"]}-asset-{slot}', "media", start + offset, length + clip_tail, edit,
                scene_id=scene["id"], slot=slot, layout=scene["layout"], asset=reference,
                source_range=source_range, motion=scene.get("motion", "none"),
                transition_in=transition_in if offset == 0 else None,
                transition_out=transition_out if reaches_end else None,
            )
            (main if slot == 1 else secondary).append(clip)
        for slot, edit in enumerate(scene.get("overlays", []), 1):
            offset = edit.get("at", 0) * nominal
            length = edit.get("duration", 1 - edit.get("at", 0)) * nominal
            fields = {key: edit[key] for key in ("text", "asset", "color", "font_size", "source_range") if key in edit}
            overlays.append(_visual_clip(
                f'{scene["id"]}-overlay-{slot}', edit["type"], start + offset, length, edit,
                scene_id=scene["id"], slot=slot + 2, layout="overlay", motion=edit.get("motion", "none"), **fields,
            ))
    captions = []
    for index, caption in enumerate(timeline["captions"], 1):
        relative = [{**word, "start": word["start"] - caption["start"], "end": word["end"] - caption["start"]}
                    for word in caption.get("words", [])]
        if not relative:
            relative, _ = word_timings(caption["text"], caption["end"] - caption["start"])
        captions.append({
            "id": f"caption-{index:03}", "type": "caption", "start": caption["start"],
            "duration": caption["end"] - caption["start"], "text": caption["text"], "words": relative,
            "timing_source": caption.get("timing_source", "estimated"), "style": caption.get("style", {}),
        })
    return [
        {"id": "main-video", "kind": "video", "role": "primary", "clips": main},
        {"id": "picture-in-picture", "kind": "video", "role": "secondary", "clips": secondary},
        {"id": "graphics", "kind": "graphics", "clips": graphics},
        {"id": "overlays", "kind": "overlay", "clips": overlays},
        {"id": "captions", "kind": "caption", "clips": captions},
    ]


def validate_timeline(timeline: dict) -> dict:
    if not isinstance(timeline, dict) or not number(timeline.get("duration"), .000001):
        raise ValueError("Timeline duration must be positive.")
    if not isinstance(timeline.get("title"), str) or not timeline["title"].strip():
        raise ValueError("Timeline requires a nonempty title.")
    if any(type(timeline.get(key)) is not int or timeline[key] <= 0 for key in ("width", "height", "fps")):
        raise ValueError("Timeline requires positive integer width, height and fps.")
    if not isinstance(timeline.get("tracks"), list):
        raise ValueError("Timeline tracks must be an array.")
    kinds = {"video": {"media"}, "graphics": {"scene"}, "overlay": {"media", "text"},
             "caption": {"caption"}, "audio": {"audio"}}
    seen_tracks, seen_clips = set(), set()
    for track in timeline["tracks"]:
        if not isinstance(track, dict) or not isinstance(track.get("id"), str) or track["id"] in seen_tracks:
            raise ValueError("Track IDs must be unique strings.")
        seen_tracks.add(track["id"])
        kind = track.get("kind")
        if kind not in kinds or not isinstance(track.get("clips"), list):
            raise ValueError("Unknown track kind or clips.")
        if kind == "audio" and track.get("role") not in {"narration", "music", "effects"}:
            raise ValueError("Unknown audio track role.")
        if type(track.get("muted", False)) is not bool:
            raise ValueError("Track muted must be a boolean.")
        if "gain_db" in track and not number(track["gain_db"], -80, 24):
            raise ValueError("Invalid track gain.")
        for clip in track["clips"]:
            if not isinstance(clip, dict) or not isinstance(clip.get("id"), str) or not re.fullmatch(r"[\w-]+", clip["id"]) or clip["id"] in seen_clips:
                raise ValueError("Clip IDs must be unique strings.")
            seen_clips.add(clip["id"])
            if clip.get("type") not in kinds[kind]:
                raise ValueError(f'Invalid clip type on track {track["id"]}.')
            start, duration = clip.get("start"), clip.get("duration")
            if not number(start, 0) or not number(duration, .000001) or start + duration > timeline["duration"] + .002:
                raise ValueError(f'Clip {clip["id"]} falls outside the timeline.')
            if kind in {"video", "graphics", "overlay"}:
                validate_visual_edit(clip, relative=False, duration=duration)
                for key in ("transition_in", "transition_out"):
                    transition = clip.get(key)
                    if transition and (not isinstance(transition, dict) or transition.get("type") not in OVERLAP_TRANSITIONS
                                       or not number(transition.get("duration"), .000001, duration)):
                        raise ValueError("Invalid visual transition.")
                if clip["type"] == "media":
                    if not isinstance(clip.get("asset"), str) or Path(clip["asset"]).suffix.lower() not in MEDIA_TYPES:
                        raise ValueError("Media clip requires a supported asset.")
                    if type(clip.get("slot", 1)) is not int or clip.get("slot", 1) < 1:
                        raise ValueError("Invalid media slot.")
                    if clip.get("motion", "none") not in MOTIONS or clip.get("layout", "media") not in {*LAYOUTS, "overlay"}:
                        raise ValueError("Invalid media layout or motion.")
                if clip["type"] == "text":
                    if not isinstance(clip.get("text"), str) or not clip["text"].strip():
                        raise ValueError("Text overlay requires text.")
                    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(clip.get("color", "#ffffff"))) or not number(clip.get("font_size", 40), 8, 200):
                        raise ValueError("Invalid text overlay style.")
                source_range = clip.get("source_range")
                if source_range is not None and (not isinstance(source_range, dict) or not number(source_range.get("start"), 0)
                                                or not number(source_range.get("end"), 0) or source_range["end"] <= source_range["start"]):
                    raise ValueError("Invalid source range.")
                if clip["type"] == "scene":
                    if not isinstance(clip.get("scene"), dict):
                        raise ValueError("Graphics clip requires scene data.")
                    validate_storyboard({"title": "Timeline", "scenes": [clip["scene"]]})
                    if not number(clip.get("nominal_duration", duration), .000001):
                        raise ValueError("Invalid nominal scene duration.")
            elif kind == "caption":
                if not isinstance(clip.get("text"), str):
                    raise ValueError("Caption requires text.")
                validate_subtitle_style(clip.get("style", {}))
                if not isinstance(clip.get("words", []), list):
                    raise ValueError("Caption words must be an array.")
                for word in clip.get("words", []):
                    if not isinstance(word, dict) or not isinstance(word.get("text"), str) or not number(word.get("start"), 0, duration + .002) or not number(word.get("end"), word["start"], duration + .002):
                        raise ValueError("Caption word timing is outside its clip.")
            elif kind == "audio":
                if not isinstance(clip.get("source"), str) or not clip["source"]:
                    raise ValueError("Audio clip requires a source file.")
                if type(clip.get("loop", False)) is not bool:
                    raise ValueError("Audio clip loop must be a boolean.")
                for key, low, high in (("source_start", 0, None), ("volume_db", -80, 24), ("fade_in", 0, duration), ("fade_out", 0, duration)):
                    if not number(clip.get(key, 0), low, high):
                        raise ValueError(f"Invalid audio clip {key}.")
    return timeline


def sync_legacy_views(timeline: dict) -> dict:
    scenes, captions = [], []
    for track in timeline["tracks"]:
        if track.get("muted"):
            continue
        for clip in track["clips"]:
            if clip["type"] == "scene":
                tail = (clip.get("transition_out") or {}).get("duration", 0)
                nominal = max(.000001, clip["duration"] - tail)
                scenes.append({**clip["scene"], "id": clip["id"], "start": clip["start"], "duration": nominal})
            elif clip["type"] == "caption":
                captions.append({
                    "text": clip["text"], "start": clip["start"], "end": clip["start"] + clip["duration"],
                    "words": [{**word, "start": word["start"] + clip["start"], "end": word["end"] + clip["start"]}
                              for word in clip.get("words", [])],
                    "timing_source": clip.get("timing_source", "estimated"), "style": clip.get("style", {}),
                })
    timeline["scenes"] = sorted(scenes, key=lambda scene: scene["start"])
    timeline["captions"] = sorted(captions, key=lambda caption: caption["start"])
    return timeline


def load_timeline(path: Path, build: Path) -> dict:
    timeline = json.loads(path.read_text(encoding="utf-8-sig"))
    if "tracks" not in timeline:
        timeline["tracks"] = build_visual_tracks(timeline)
        narration = path.parent / "narration.wav"
        if not narration.is_file():
            narration = build / "narration.wav"
        if not narration.is_file():
            raise ValueError("Legacy timeline requires its original narration.wav.")
        timeline["tracks"].append({
            "id": "narration", "kind": "audio", "role": "narration", "clips": [{
                "id": "voice-legacy", "type": "audio", "source": str(narration.resolve()),
                "start": 0, "duration": timeline["duration"], "volume_db": 0,
            }],
        })
        timeline["schema_version"] = 2
    validate_timeline(timeline)
    for track in timeline["tracks"]:
        if track["kind"] == "caption":
            for clip in track["clips"]:
                words = clip.get("words", [])
                if "".join(word["text"] for word in words) != clip["text"]:
                    clip["words"], clip["timing_source"] = word_timings(clip["text"], clip["duration"])
        if track.get("kind") == "audio":
            for clip in track.get("clips", []):
                source = Path(clip["source"])
                if not source.is_absolute():
                    clip["source"] = str((path.parent / source).resolve())
    return sync_legacy_views(timeline)
