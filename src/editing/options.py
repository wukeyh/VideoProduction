import json
import math
import re
from copy import deepcopy
from pathlib import Path

TRANSFORM_DEFAULTS = {"x": 0, "y": 0, "scale": 1, "rotation": 0, "opacity": 1}
TRANSITIONS = {"cut", "fade", "slide", "crossfade", "blur", "wipe", "push"}
EASES = {"none", "linear", "power1.inOut", "power2.inOut", "power2.out", "power3.out", "sine.inOut"}
AUDIO_TYPES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}


def number(value, low=None, high=None) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value) and (low is None or value >= low) and (high is None or value <= high)
    except OverflowError:
        return False


def _mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object.")
    return value


def validate_transform(value: dict) -> dict:
    value = _mapping(value, "transform")
    limits = {"x": (-10000, 10000), "y": (-10000, 10000), "scale": (0.01, 20),
              "rotation": (-3600, 3600), "opacity": (0, 1)}
    if any(key not in limits or not number(item, *limits[key]) for key, item in value.items()):
        raise ValueError("Invalid transform property or value.")
    return {**TRANSFORM_DEFAULTS, **value}


def validate_keyframes(value: list, duration: float | None = None) -> list:
    if not isinstance(value, list):
        raise ValueError("keyframes must be an array.")
    previous = -1
    coordinate = "at" if duration is None else "time"
    maximum = 1 if duration is None else duration
    for frame in value:
        frame = _mapping(frame, "keyframe")
        position = frame.get(coordinate)
        if not number(position, 0, maximum) or position <= previous:
            raise ValueError(f"Keyframe {coordinate} must be strictly increasing within the clip.")
        previous = position
        if frame.get("ease", "none") not in EASES:
            raise ValueError("Unknown keyframe easing.")
        transform = {key: item for key, item in frame.items() if key not in {coordinate, "ease"}}
        validate_transform(transform)
    return value


def validate_playback(value: dict) -> dict:
    value = _mapping(value, "playback")
    if not number(value.get("speed", 1), 0.25, 4) or type(value.get("reverse", False)) is not bool:
        raise ValueError("playback requires speed 0.25–4 and a boolean reverse.")
    if "freeze_at" in value and not number(value["freeze_at"], 0):
        raise ValueError("freeze_at must be a nonnegative source-relative time.")
    if "freeze_at" in value and (value.get("reverse", False) or value.get("speed", 1) != 1):
        raise ValueError("Freeze, reverse and speed changes are mutually exclusive for a frozen clip.")
    return value


def validate_grade(value: dict) -> dict:
    value = _mapping(value, "grade")
    limits = {"brightness": (-1, 1), "contrast": (0.1, 3), "saturation": (0, 3), "temperature": (2000, 12000)}
    if any(key not in limits or not number(item, *limits[key]) for key, item in value.items()):
        raise ValueError("Invalid color grade.")
    return value


def validate_box(value: dict) -> dict:
    value = _mapping(value, "box")
    if not all(number(value.get(key), 0, 1) for key in ("x", "y", "width", "height")) or value["width"] <= 0 or value["height"] <= 0:
        raise ValueError("box requires normalized x, y, width and height.")
    if value["x"] + value["width"] > 1.000001 or value["y"] + value["height"] > 1.000001:
        raise ValueError("box must fit within the canvas.")
    return value


def validate_visual_edit(value: dict, *, relative=True, duration=None) -> dict:
    value = _mapping(value, "visual edit")
    if "transform" in value:
        validate_transform(value["transform"])
    if "keyframes" in value:
        validate_keyframes(value["keyframes"], None if relative else duration)
    if "playback" in value:
        validate_playback(value["playback"])
    if "grade" in value:
        validate_grade(value["grade"])
    if "box" in value:
        validate_box(value["box"])
    if relative:
        if "at" in value and not number(value["at"], 0, 0.999999):
            raise ValueError("Clip at must be a fraction from 0 to 1.")
        if "duration" in value and not number(value["duration"], 0.000001, 1):
            raise ValueError("Clip duration must be a positive scene fraction.")
        if value.get("at", 0) + value.get("duration", 1 - value.get("at", 0)) > 1.000001:
            raise ValueError("Relative clip exceeds its scene.")
    return value


def validate_subtitle_style(style: dict) -> dict:
    style = _mapping(style, "subtitle style")
    if style.get("mode", "karaoke") not in {"plain", "karaoke"}:
        raise ValueError("subtitle mode must be plain or karaoke.")
    if style.get("position", "bottom") not in {"top", "center", "bottom"}:
        raise ValueError("Unknown subtitle position.")
    if style.get("animation", "pop") not in {"none", "fade", "pop"}:
        raise ValueError("Unknown subtitle animation.")
    for name in ("color", "active_color", "keyword_color"):
        if name in style and (not isinstance(style[name], str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", style[name])):
            raise ValueError(f"{name} must be a hex RGB color.")
    font = style.get("font_family", "")
    if not isinstance(font, str) or not re.fullmatch(r"[\w .-]*", font):
        raise ValueError("Invalid subtitle font family.")
    if not number(style.get("font_size", 0), 0, 200):
        raise ValueError("Invalid subtitle font size.")
    return style


def validate_scene_options(scene: dict, media_count: int) -> None:
    validate_visual_edit({key: scene[key] for key in ("transform", "keyframes", "grade") if key in scene})
    if "transition_duration" in scene and not number(scene["transition_duration"], 0.03, 3):
        raise ValueError("transition_duration must be between 0.03 and 3 seconds.")
    edits = scene.get("media_edits", [])
    if not isinstance(edits, list) or len(edits) > max(media_count, 1 if scene.get("asset_query") else 0):
        raise ValueError("media_edits must correspond to scene media slots.")
    for edit in edits:
        validate_visual_edit(edit)
    overlays = scene.get("overlays", [])
    if not isinstance(overlays, list):
        raise ValueError("overlays must be an array.")
    for overlay in overlays:
        validate_visual_edit(overlay)
        type_name = overlay.get("type")
        if type_name == "text":
            if not isinstance(overlay.get("text"), str) or not overlay["text"].strip():
                raise ValueError("Text overlays require nonempty text.")
            if "color" in overlay and not re.fullmatch(r"#[0-9a-fA-F]{6}", str(overlay["color"])):
                raise ValueError("Overlay color must be hex RGB.")
            if not number(overlay.get("font_size", 40), 8, 200):
                raise ValueError("Invalid overlay font size.")
        elif type_name == "media":
            if not isinstance(overlay.get("asset"), str) or not overlay["asset"].strip():
                raise ValueError("Media overlays require an asset.")
            if Path(overlay["asset"]).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm", ".mkv"}:
                raise ValueError("Unsupported overlay asset format.")
        else:
            raise ValueError("Overlay type must be text or media.")
    if "subtitle" in scene:
        validate_subtitle_style(scene["subtitle"])
    if "subtitle_keywords" in scene and (not isinstance(scene["subtitle_keywords"], list) or not all(
        isinstance(word, str) and word.strip() for word in scene["subtitle_keywords"]
    )):
        raise ValueError("subtitle_keywords must be nonempty strings.")
    if "voice" in scene and not isinstance(scene["voice"], (str, dict)):
        raise ValueError("voice must name a profile or contain voice options.")
    if "emotion" in scene and not isinstance(scene["emotion"], str):
        raise ValueError("emotion must be text.")
    if "sound_effects" in scene and not isinstance(scene["sound_effects"], list):
        raise ValueError("sound_effects must be an array.")


def merge_settings(base: dict, override: dict) -> dict:
    result = deepcopy(base)
    for key, value in override.items():
        result[key] = merge_settings(result[key], value) if isinstance(value, dict) and isinstance(result.get(key), dict) else deepcopy(value)
    return result


def load_editing_settings(root: Path, storyboard: dict | None = None, tts: str | None = None) -> dict:
    path = root / "config" / "editing.json"
    settings = json.loads(path.read_text(encoding="utf-8-sig"))
    if storyboard:
        for section in ("tts", "alignment", "subtitles", "audio"):
            if section in storyboard:
                settings[section] = merge_settings(settings[section], _mapping(storyboard[section], section))
    if tts:
        settings["tts"]["provider"] = tts
    validate_subtitle_style(settings["subtitles"])
    if settings["tts"]["provider"] not in {"windows", "cosyvoice"}:
        raise ValueError("Unknown TTS provider.")
    if settings["alignment"]["mode"] not in {"auto", "estimated", "whisper"}:
        raise ValueError("Unknown subtitle alignment mode.")
    audio = settings["audio"]
    if not number(audio["loudness_lufs"], -30, -8):
        raise ValueError("Invalid loudness target.")
    return settings


def timed_keyframes(edit: dict, duration: float) -> list[dict]:
    return [{**{key: value for key, value in frame.items() if key != "at"}, "time": frame["at"] * duration}
            for frame in edit.get("keyframes", [])]
