from copy import deepcopy
from pathlib import Path

from src.agents.writer import normalized_text
from src.editing.tracks import sync_legacy_views, validate_timeline
from src.planning.storyboard import IMAGE_TYPES


def _fit_transform(clip: dict) -> bool:
    before = deepcopy(clip)
    transform = clip.setdefault("transform", {})
    frames = clip.get("keyframes", [])
    moved = False
    # Restore the designed composition position first. Preserve the default
    # text size when translation alone is the source of the clipping.
    for field in ("x", "y"):
        if abs(transform.get(field, 0)) > 1:
            transform[field] = 0
            moved = True
        for frame in frames:
            if abs(frame.get(field, 0)) > 1:
                frame[field] *= .25
                moved = True
    oversized = transform.get("scale", 1) > 1 or any(frame.get("scale", 1) > 1 for frame in frames)
    if oversized or not moved:
        transform["scale"] = max(.25, transform.get("scale", 1) * .8)
        for frame in frames:
            if "scale" in frame:
                frame["scale"] = max(.25, frame["scale"] * .8)
    return before != clip

def apply_repairs(timeline: dict, issues: list[dict], candidates: dict) -> tuple[dict, list[dict]]:
    revised = deepcopy(timeline)
    clips = {clip["id"]: clip for track in revised["tracks"] for clip in track["clips"]}
    changes = []
    handled = set()
    for problem in issues:
        repair = problem.get("repair")
        if not repair:
            continue
        action, target, value = repair.get("action"), repair.get("target"), repair.get("value")
        key = (action, target)
        if key in handled:
            continue
        clip = clips.get(target)
        changed = False
        if action == "fit_scene" and clip and clip["type"] == "scene":
            changed = _fit_transform(clip)
        elif action == "fit_overlay" and clip and clip["type"] == "text":
            before = clip.get("font_size", 40)
            clip["font_size"] = max(12, round(before * .8))
            changed = _fit_transform(clip) or clip["font_size"] != before
        elif action == "fit_caption" and clip and clip["type"] == "caption":
            style = clip.setdefault("style", {})
            before = style.get("font_size") or round(revised["width"] * (.047 if revised["height"] >= revised["width"] else .0265))
            style["font_size"] = max(14, round(before * .8))
            changed = style["font_size"] != before
        elif action == "move_caption" and clip and clip["type"] == "caption" and isinstance(value, str) and value in {"top", "center", "bottom"}:
            style = clip.setdefault("style", {})
            changed = style.get("position", "bottom") != value
            style["position"] = value
        elif action == "shorten_title" and clip and clip["type"] == "scene" and isinstance(value, str):
            scene = clip["scene"]
            excerpt = normalized_text(value)
            source = [scene["narration"], scene["title"], scene.get("detail", "")]
            if excerpt and len(value) < len(scene["title"]) and any(excerpt in normalized_text(text) for text in source):
                scene["title"] = value.strip()
                changed = True
        elif action == "replace_asset" and clip and clip["type"] == "media" and isinstance(value, str):
            candidate = next((item for item in candidates.get(target, []) if item["reference"] == value), None)
            if candidate and clip["asset"] != value:
                clip["asset"] = value
                clip["source_range"] = candidate.get("range")
                clip.pop("playback", None)
                if Path(value).suffix.lower() in IMAGE_TYPES:
                    clip["source_range"] = None
                parent = clips.get(clip.get("scene_id"))
                if parent and parent["type"] == "scene":
                    scene = parent["scene"]
                    if clip.get("layout") in {"split", "pip"}:
                        index = clip["slot"] - 1
                        scene["assets"][index] = value
                        ranges = scene.setdefault("asset_ranges", [None] * len(scene["assets"]))
                        ranges[index] = clip["source_range"]
                    elif clip.get("layout") != "overlay":
                        scene["asset"] = value
                        if clip["source_range"]:
                            scene["asset_range"] = clip["source_range"]
                        else:
                            scene.pop("asset_range", None)
                changed = True
        elif action == "lower_background" and target in {"music", "effects"}:
            for track in revised["tracks"]:
                if track["kind"] == "audio" and track.get("role") == target:
                    old = track.get("gain_db", 0)
                    track["gain_db"] = max(-80, old - 6)
                    changed = changed or track["gain_db"] != old
        elif action == "limit_peak" and target == "audio":
            settings = revised.setdefault("audio_settings", {})
            old = settings.get("true_peak_dbtp", -1.5)
            settings["true_peak_dbtp"] = max(-9, old - .75)
            changed = settings["true_peak_dbtp"] != old
        if changed:
            handled.add(key)
            changes.append({"action": action, "target": target, "value": value, "reason": problem["code"]})
    return sync_legacy_views(validate_timeline(revised)), changes
