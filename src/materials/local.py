import shutil
import subprocess
import tempfile
from pathlib import Path

from src.materials.catalog import resolve_asset
from src.planning.storyboard import VIDEO_TYPES


def _encode_video(ffmpeg: str, source: Path, target: Path, duration: float,
                  start: float | None = None, loop: bool = False) -> None:
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    if loop:
        command.extend(["-stream_loop", "-1"])
    if start is not None:
        command.extend(["-ss", f"{start:.6f}"])
    command.extend([
        "-i", str(source), "-t", f"{duration:.6f}", "-an",
        "-vf", "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", str(target),
    ])
    subprocess.run(command, check=True)


def prepare_asset(reference: str, clip_id: str, duration: float, script_dir: Path,
                  root: Path, composition: Path, ffmpeg: str,
                  source_range: dict | None = None) -> tuple[str, bool]:
    source = resolve_asset(reference, script_dir, root)
    folder = composition / "media"
    folder.mkdir(exist_ok=True)
    is_video = source.suffix.lower() in VIDEO_TYPES
    target = folder / f"{clip_id}{'.mp4' if is_video else source.suffix.lower()}"
    if is_video and source_range:
        start = source_range["start"]
        available = source_range["end"] - start
        if duration <= available:
            _encode_video(ffmpeg, source, target, duration, start=start)
        else:
            # Loop only the chosen shot, so adjacent footage cannot leak into the scene.
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".mp4", delete=False) as temporary:
                trimmed = Path(temporary.name)
            try:
                _encode_video(ffmpeg, source, trimmed, available, start=start)
                _encode_video(ffmpeg, trimmed, target, duration, loop=True)
            finally:
                trimmed.unlink(missing_ok=True)
    elif is_video:
        _encode_video(ffmpeg, source, target, duration, loop=True)
    else:
        shutil.copy2(source, target)
    return f"media/{target.name}", is_video
