import json
import math
import re
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from src.materials.catalog import AssetCandidate


def probe_media(path: Path, kind: str, ffprobe: str) -> dict:
    process = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    data = json.loads(process.stdout)
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"
                  and not stream.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise ValueError("No usable video or image stream.")
    width, height = int(video["width"]), int(video["height"])
    rotation = video.get("tags", {}).get("rotate", 0)
    for item in video.get("side_data_list", []):
        if "rotation" in item:
            rotation = item["rotation"]
    if int(float(rotation)) % 180 == 90:
        width, height = height, width
    if width <= 0 or height <= 0:
        raise ValueError("Invalid media dimensions.")
    duration = 0.0
    if kind == "video":
        for raw in (data.get("format", {}).get("duration"), video.get("duration")):
            try:
                duration = float(raw)
            except (TypeError, ValueError):
                continue
            if math.isfinite(duration) and duration > 0:
                break
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Video duration could not be determined.")
    try:
        fps = float(Fraction(video.get("avg_frame_rate") or "0/1"))
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    orientation = "square" if width == height else "landscape" if width > height else "portrait"
    return {
        "width": width, "height": height, "orientation": orientation,
        "duration": duration, "fps": fps if kind == "video" else 0.0,
        "codec": video.get("codec_name", ""), "has_audio": any(
            stream.get("codec_type") == "audio" for stream in data.get("streams", [])
        ),
    }


def detect_shots(path: Path, duration: float, threshold: float, min_seconds: float, ffmpeg: str) -> list[dict]:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "info", "-i", str(path),
         "-map", "0:V:0", "-an", "-sn", "-dn", "-vf",
         f"scale=320:-2,select=gt(scene\\,{threshold}),showinfo", "-f", "null", "-"],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    cuts = sorted({float(value) for value in re.findall(r"pts_time:([-+]?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?)", result.stderr)})
    bounds = [0.0]
    for cut in cuts:
        if cut - bounds[-1] >= min_seconds and duration - cut >= min_seconds:
            bounds.append(cut)
    bounds.append(duration)
    return [
        {"index": index, "start": round(start, 6), "end": round(end, 6), "thumbnail": "",
         "description": "", "tags": [], "predictions": []}
        for index, (start, end) in enumerate(zip(bounds, bounds[1:]))
    ]


def thumbnail(path: Path, destination: Path, timestamp: float | None, ffmpeg: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".jpg", delete=False) as temporary:
        temp_path = Path(temporary.name)
    try:
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if timestamp is not None:
            command.extend(["-ss", f"{timestamp:.6f}"])
        command.extend([
            "-i", str(path), "-frames:v", "1", "-an",
            "-vf", "scale=480:480:force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-q:v", "4", "-update", "1", str(temp_path),
        ])
        subprocess.run(command, check=True, capture_output=True)
        if temp_path.stat().st_size == 0:
            raise ValueError("Thumbnail could not be decoded.")
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)


def _sample_indices(count: int, maximum: int) -> list[int]:
    if count <= maximum:
        return list(range(count))
    if maximum == 1:
        return [count // 2]
    return sorted({round(index * (count - 1) / (maximum - 1)) for index in range(maximum)})


def analyze_asset(candidate: AssetCandidate, sidecar: dict, digest: str, cache: Path,
                  settings, vision, ffmpeg: str, ffprobe: str) -> dict:
    media = probe_media(candidate.path, candidate.kind, ffprobe)
    folder = cache / "thumbnails" / candidate.id[:24] / digest[:16]
    shots = detect_shots(
        candidate.path, media["duration"], settings.scene_threshold, settings.min_shot_seconds, ffmpeg,
    ) if candidate.kind == "video" else []
    errors = []
    descriptions, visual_tags, predictions = [], [], []
    main_thumbnail = ""

    def inspect(destination: Path, timestamp: float | None) -> dict:
        if not destination.is_file():
            thumbnail(candidate.path, destination, timestamp, ffmpeg)
        try:
            result = vision.analyze(destination)
        except Exception as error:
            errors.append(f"Vision recognition failed: {type(error).__name__}")
            result = {"description": "", "tags": [], "predictions": []}
        if result["description"]:
            descriptions.append(result["description"])
        visual_tags.extend(result["tags"])
        predictions.extend(result["predictions"])
        return {**result, "thumbnail": str(destination)}

    if shots:
        for index in _sample_indices(len(shots), settings.max_thumbnails):
            shot = shots[index]
            midpoint = (shot["start"] + shot["end"]) / 2
            destination = folder / f"shot-{index:03}-{round(midpoint * 1000)}.jpg"
            try:
                result = inspect(destination, midpoint)
                shot.update(result)
                main_thumbnail = main_thumbnail or str(destination)
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                errors.append(f"Shot {index} thumbnail failed: {type(error).__name__}")
    else:
        destination = folder / "image.jpg"
        result = inspect(destination, None)
        main_thumbnail = result["thumbnail"]

    data = {
        **media, "id": candidate.id, "path": str(candidate.path), "kind": candidate.kind,
        "sha256": digest, "visual_description": "；".join(dict.fromkeys(descriptions)),
        "visual_tags": list(dict.fromkeys(visual_tags)), "predictions": predictions,
        "thumbnail": main_thumbnail, "shots": shots, "vision": vision.key,
        "warnings": list(dict.fromkeys(errors)),
    }
    return merge_annotations(data, sidecar)


def merge_annotations(data: dict, sidecar: dict) -> dict:
    stem = Path(data["path"]).stem
    filename_tags = [item for item in re.split(r"[\s_\-.,，、]+", stem) if item and not item.isdecimal()]
    manual_tags = sidecar.get("tags", [])
    manual_description = sidecar.get("description", "")
    return {
        **data, "title": sidecar.get("title") or stem,
        "description": manual_description or data.get("visual_description", ""),
        "manual_description": manual_description, "manual_tags": manual_tags,
        "filename_tags": filename_tags,
        "tags": list(dict.fromkeys([*manual_tags, *filename_tags, *data.get("visual_tags", [])])),
        "source": sidecar.get("source", {"provider": "local"}),
    }