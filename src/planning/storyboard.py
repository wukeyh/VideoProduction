import json
import math
import re
from pathlib import Path

from src.editing.options import TRANSITIONS, validate_scene_options

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_TYPES = {".mp4", ".mov", ".webm", ".mkv"}
MEDIA_TYPES = IMAGE_TYPES | VIDEO_TYPES

LAYOUTS = {
    "title": "Opening title or section heading.",
    "statement": "A single key idea, explanation or conclusion.",
    "steps": 'Process with "items": an array of 2–4 short strings.',
    "media": 'One image or video with "asset": a catalog path, or "asset_query": search phrase and optional "asset_kind".',
    "number": 'Key numerical fact with "value": number, optional "unit": string.',
    "bar_chart": 'Numeric comparison with "points": 2–6 objects {label, value}, optional "unit".',
    "line_chart": 'Ordered numeric trend with "points": 2–6 objects {label, value}, optional "unit".',
    "timeline": 'Chronological events with "items": 2–4 objects {label, text}.',
    "quote": 'Direct quotation with "quote": string, optional "attribution": string.',
    "comparison": 'Two opposing or complementary ideas with "items": 2 objects {label, text}.',
    "product": 'Product or feature overview with "items": 2–4 short strings, optional "asset".',
    "split": 'Side-by-side local assets with "assets": exactly 2 catalog paths.',
    "pip": 'Picture-in-picture local assets with "assets": exactly 2 catalog paths, main then inset.',
}
PACE = {"fast": 0.7, "normal": 1.0, "slow": 1.35}
MOTIONS = {"none", "zoom_in", "zoom_out", "pan_left", "pan_right"}


def read_text_script(script: Path) -> tuple[str, list[str]]:
    lines = [line.strip() for line in script.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not lines:
        raise ValueError("The script is empty.")
    title, *paragraphs = lines
    return title, paragraphs or [title]


def rule_storyboard(title: str, paragraphs: list[str]) -> dict:
    scenes = []
    for index, paragraph in enumerate(paragraphs):
        short_title = re.split(r"[，。！？；：,.!?;:]", paragraph, maxsplit=1)[0][:24]
        scene = {
            "title": short_title or title,
            "narration": paragraph,
            "layout": "title" if index == 0 else "statement",
        }
        if index > 0:
            parts = re.split(r"[：:]", paragraph, maxsplit=1)
            if len(parts) == 2:
                items = [item.strip(" 。！；.!;") for item in parts[1].split("、")]
                if 2 <= len(items) <= 4 and all(0 < len(item) <= 16 for item in items):
                    scene.update(title=parts[0][:24], layout="steps", items=items)
        scenes.append(scene)
    return {"title": title, "scenes": scenes, "planner": {"engine": "rule"}}


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def scene_asset_references(scene: dict) -> list[str]:
    if scene["layout"] in {"split", "pip"}:
        return scene["assets"]
    if scene["layout"] in {"media", "product"} and scene.get("asset"):
        return [scene["asset"]]
    return []


def scene_asset_ranges(scene: dict) -> list[dict | None]:
    references = scene_asset_references(scene)
    if not references:
        return []
    if scene["layout"] in {"split", "pip"}:
        return list(scene.get("asset_ranges", [None] * len(references)))
    return [scene.get("asset_range")]

def validate_storyboard(storyboard: object) -> dict:
    if not isinstance(storyboard, dict) or not _text(storyboard.get("title")):
        raise ValueError("The script requires a nonempty title.")
    scenes = storyboard.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("The script requires at least one scene.")

    validated = []
    for index, original in enumerate(scenes, 1):
        if not isinstance(original, dict):
            raise ValueError(f"Scene {index}: expected an object.")
        scene = dict(original)
        prefix = f"Scene {index}: "
        for name in ("title", "narration"):
            if not _text(scene.get(name)):
                raise ValueError(prefix + f"missing {name}.")
        scene.setdefault("layout", "statement")
        layout = scene["layout"]
        if not isinstance(layout, str) or layout not in LAYOUTS:
            raise ValueError(prefix + f"unknown layout: {layout!r}")
        for field in ("detail", "visual_direction", "purpose", "unit", "attribution"):
            if field in scene and not isinstance(scene[field], str):
                raise ValueError(prefix + f"{field} must be text.")
        scene.setdefault("pace", "normal")
        scene.setdefault("transition", "cut")
        scene.setdefault("motion", "none")
        for field, options in (("pace", PACE), ("transition", TRANSITIONS), ("motion", MOTIONS)):
            if not isinstance(scene[field], str) or scene[field] not in options:
                raise ValueError(prefix + f"unknown {field}: {scene[field]!r}")
        if "asset_keywords" in scene and (
            not isinstance(scene["asset_keywords"], list)
            or not all(_text(item) for item in scene["asset_keywords"])
        ):
            raise ValueError(prefix + "asset_keywords must be an array of nonempty strings.")

        if layout in {"steps", "product"}:
            items = scene.get("items")
            if not isinstance(items, list) or not 2 <= len(items) <= 4 or not all(_text(item) for item in items):
                raise ValueError(prefix + f"{layout} requires 2–4 nonempty strings in items.")
        elif layout in {"timeline", "comparison"}:
            items = scene.get("items")
            if not isinstance(items, list) or not 2 <= len(items) <= (2 if layout == "comparison" else 4):
                raise ValueError(prefix + f"invalid {layout} item count.")
            if not all(isinstance(item, dict) and _text(item.get("label")) and _text(item.get("text")) for item in items):
                raise ValueError(prefix + f"{layout} items require label and text.")
        elif layout in {"bar_chart", "line_chart"}:
            points = scene.get("points")
            if not isinstance(points, list) or not 2 <= len(points) <= 6:
                raise ValueError(prefix + "charts require 2–6 points.")
            if not all(isinstance(point, dict) and _text(point.get("label")) and _number(point.get("value")) for point in points):
                raise ValueError(prefix + "chart points require a label and a finite numeric value.")
        elif layout == "number" and not _number(scene.get("value")):
            raise ValueError(prefix + "number requires a finite numeric value.")
        elif layout == "quote" and not _text(scene.get("quote")):
            raise ValueError(prefix + "quote requires quotation text.")

        if "asset_query" in scene and not _text(scene["asset_query"]):
            raise ValueError(prefix + "asset_query must be nonempty text.")
        if "asset_kind" in scene and scene["asset_kind"] not in ("any", "image", "video"):
            raise ValueError(prefix + "asset_kind must be any, image or video.")
        if layout == "media" and not (_text(scene.get("asset")) or _text(scene.get("asset_query"))):
            raise ValueError(prefix + "media requires a local asset or asset_query.")
        if layout == "product" and "asset" in scene and not _text(scene["asset"]):
            raise ValueError(prefix + "product asset must be a nonempty path when present.")
        if layout in {"split", "pip"} and (
            not isinstance(scene.get("assets"), list) or len(scene["assets"]) != 2
        ):
            raise ValueError(prefix + f"{layout} requires exactly two local assets.")
        if not all(_text(ref) and Path(ref).suffix.lower() in MEDIA_TYPES for ref in scene_asset_references(scene)):
            raise ValueError(prefix + "unsupported local media asset.")

        refs = scene_asset_references(scene)
        if "asset_range" in scene and (len(refs) != 1 or layout in {"split", "pip"}):
            raise ValueError(prefix + "asset_range requires one concrete video asset.")
        if "asset_ranges" in scene and (
            layout not in {"split", "pip"} or not isinstance(scene["asset_ranges"], list)
            or len(scene["asset_ranges"]) != len(refs)
        ):
            raise ValueError(prefix + "asset_ranges must match the two media assets.")
        for reference, source_range in zip(refs, scene_asset_ranges(scene), strict=True):
            if source_range is None:
                continue
            if Path(reference).suffix.lower() not in VIDEO_TYPES or not isinstance(source_range, dict):
                raise ValueError(prefix + "source ranges apply only to video assets.")
            start, end = source_range.get("start"), source_range.get("end")
            if not _number(start) or not _number(end) or start < 0 or end <= start:
                raise ValueError(prefix + "source range requires 0 <= start < end.")
        validate_scene_options(scene, len(refs))
        scene["id"] = f"scene-{index:02}"
        validated.append(scene)
    return {**storyboard, "scenes": validated}


def load_storyboard(script: Path) -> dict:
    if script.suffix.lower() == ".txt":
        title, paragraphs = read_text_script(script)
        storyboard = rule_storyboard(title, paragraphs)
    elif script.suffix.lower() == ".json":
        storyboard = json.loads(script.read_text(encoding="utf-8-sig"))
    else:
        raise ValueError("Use a UTF-8 .txt or .json script.")
    return validate_storyboard(storyboard)


def split_narration(text: str) -> list[str]:
    sentences = re.split(r"(?<=[，。！？；!?;])(?![，。！？；!?;])|(?<=[,.])(?![\d,.!?])|\n+", text)
    captions = []
    for sentence in sentences:
        sentence = sentence.strip()
        while len(sentence) > 28:
            boundary = sentence.rfind(" ", 8, 25)
            boundary = boundary if boundary > 0 else 24
            captions.append(sentence[:boundary].strip())
            sentence = sentence[boundary:].strip()
        if sentence:
            captions.append(sentence)
    return captions or [text.strip()]
