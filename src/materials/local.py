import shutil
import subprocess
import tempfile
from pathlib import Path

from src.materials.catalog import resolve_asset
from src.planning.storyboard import VIDEO_TYPES


def _grade_filters(grade: dict) -> list[str]:
    filters = []
    if any(key in grade for key in ("brightness", "contrast", "saturation")):
        filters.append(f'eq=brightness={grade.get("brightness", 0)}:contrast={grade.get("contrast", 1)}:saturation={grade.get("saturation", 1)}')
    if "temperature" in grade:
        filters.append(f'colortemperature=temperature={grade["temperature"]}')
    return filters


def _encode_video(ffmpeg: str, source: Path, target: Path, duration: float,
                  start: float | None = None, loop: bool = False, input_duration: float | None = None,
                  filters: list[str] | None = None) -> None:
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    if loop:
        command.extend(["-stream_loop", "-1"])
    if start is not None:
        command.extend(["-ss", f"{start:.6f}"])
    if input_duration is not None:
        command.extend(["-t", f"{input_duration:.6f}"])
    command.extend([
        "-i", str(source), "-t", f"{duration:.6f}", "-an",
        "-vf", ",".join([*(filters or []), "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2"]),
        "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", str(target),
    ])
    subprocess.run(command, check=True)


def prepare_asset(reference: str, clip_id: str, duration: float, script_dir: Path,
                  root: Path, composition: Path, ffmpeg: str, source_range: dict | None = None,
                  playback: dict | None = None, grade: dict | None = None) -> tuple[str, bool]:
    source = resolve_asset(reference, script_dir, root)
    folder = composition / "media"
    folder.mkdir(exist_ok=True)
    is_video = source.suffix.lower() in VIDEO_TYPES
    playback, grade = playback or {}, grade or {}
    filters = _grade_filters(grade)
    target = folder / f"{clip_id}{'.mp4' if is_video else source.suffix.lower()}"
    if not is_video:
        if filters:
            target = folder / f"{clip_id}.png"
            subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
                            "-frames:v", "1", "-vf", ",".join(filters), "-update", "1", str(target)], check=True)
        else:
            shutil.copy2(source, target)
        return f"media/{target.name}", False

    start = source_range["start"] if source_range else 0
    available = source_range["end"] - start if source_range else None
    speed, reverse = playback.get("speed", 1), playback.get("reverse", False)
    if "freeze_at" in playback:
        freeze = playback["freeze_at"]
        if available is not None and freeze >= available:
            raise ValueError("freeze_at must be inside the source range.")
        _encode_video(ffmpeg, source, target, duration, start=start + freeze,
                      filters=["trim=end_frame=1", "setpts=PTS-STARTPTS",
                               f"tpad=stop_mode=clone:stop_duration={duration}", *filters])
    elif speed != 1 or reverse:
        length = min(available, duration * speed) if available is not None else duration * speed
        if reverse and available is not None:
            start += available - length
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".mp4", delete=False) as temporary:
            trimmed = Path(temporary.name)
        try:
            time_filters = ["setpts=PTS-STARTPTS"]
            if reverse:
                time_filters.append("reverse")
            time_filters.append(f"setpts=(PTS-STARTPTS)/{speed}")
            _encode_video(ffmpeg, source, trimmed, length / speed, start=start, input_duration=length,
                          filters=[*time_filters, *filters])
            _encode_video(ffmpeg, trimmed, target, duration, loop=True)
        finally:
            trimmed.unlink(missing_ok=True)
    elif source_range and duration <= available:
        _encode_video(ffmpeg, source, target, duration, start=start, filters=filters)
    elif source_range:
        # Loop only the chosen source range.
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".mp4", delete=False) as temporary:
            trimmed = Path(temporary.name)
        try:
            _encode_video(ffmpeg, source, trimmed, available, start=start, filters=filters)
            _encode_video(ffmpeg, trimmed, target, duration, loop=True)
        finally:
            trimmed.unlink(missing_ok=True)
    else:
        _encode_video(ffmpeg, source, target, duration, loop=True, filters=filters)
    return f"media/{target.name}", True
