import shutil
import subprocess
from pathlib import Path

from src.planning.storyboard import VIDEO_TYPES


def prepare_asset(scene: dict, script_dir: Path, root: Path, composition: Path, ffmpeg: str) -> tuple[str, bool]:
    reference = Path(scene["asset"])
    candidates = [script_dir / reference, root / "assets" / reference]
    source = next((path.resolve() for path in candidates if path.is_file()), None)
    if source is None:
        raise FileNotFoundError(f"Media asset not found: {reference}")
    folder = composition / "media"
    folder.mkdir(exist_ok=True)
    is_video = source.suffix.lower() in VIDEO_TYPES
    target = folder / f"{scene['id']}{'.mp4' if is_video else source.suffix.lower()}"
    if is_video:
        subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1",
            "-i", str(source), "-t", f"{scene['duration']:.6f}", "-an",
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", str(target),
        ], check=True)
    else:
        shutil.copy2(source, target)
    return f"media/{target.name}", is_video
