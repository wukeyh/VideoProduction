import shutil
import subprocess
from pathlib import Path

from src.planning.storyboard import VIDEO_TYPES


def prepare_asset(reference: str, clip_id: str, duration: float, script_dir: Path,
                  root: Path, composition: Path, ffmpeg: str) -> tuple[str, bool]:
    path = Path(reference)
    candidates = [script_dir / path, root / "assets" / path]
    source = next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)
    if source is None:
        raise FileNotFoundError(f"Media asset not found: {reference}")
    folder = composition / "media"
    folder.mkdir(exist_ok=True)
    is_video = source.suffix.lower() in VIDEO_TYPES
    target = folder / f"{clip_id}{'.mp4' if is_video else source.suffix.lower()}"
    if is_video:
        subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1",
            "-i", str(source), "-t", f"{duration:.6f}", "-an",
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", str(target),
        ], check=True)
    else:
        shutil.copy2(source, target)
    return f"media/{target.name}", is_video
