import os
import shutil
import subprocess
from pathlib import Path


def find_tools(root: Path) -> tuple[str, str]:
    folder = root / "cache" / "tools"
    tools = []
    for name in ("ffmpeg", "ffprobe"):
        local = folder / f"{name}.exe"
        executable = str(local) if local.is_file() else shutil.which(name)
        if not executable:
            raise RuntimeError(f"{name} is missing. Run setup.ps1 or install FFmpeg on PATH.")
        tools.append(executable)
    return tuple(tools)


def render_composition(root: Path, composition: Path, build: Path, timeline: dict, config: dict, ffmpeg: str, ffprobe: str, clean: bool = False, *, start: float | None = None, end: float | None = None, output: Path | None = None) -> Path:
    cli = root / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
    video = output or build / ("picture-clean.mp4" if clean else "picture.mp4")
    environment = os.environ.copy()
    environment["PATH"] = str(Path(ffmpeg).parent) + os.pathsep + environment["PATH"]
    if not environment.get("HYPERFRAMES_BROWSER_PATH"):
        chrome = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        if chrome.is_file():
            environment["HYPERFRAMES_BROWSER_PATH"] = str(chrome)
    environment["HYPERFRAMES_FFMPEG_PATH"] = ffmpeg
    environment["HYPERFRAMES_FFPROBE_PATH"] = ffprobe
    environment["HYPERFRAMES_NO_TELEMETRY"] = "1"
    environment["HYPERFRAMES_EXTRACT_CACHE_DIR"] = str(root / "cache" / "frames")
    subprocess.run(["node", str(cli), "lint", str(composition)], cwd=root, env=environment, check=True)
    interval = []
    if start is not None:
        interval.extend(["--start", f"{start:.9f}"])
    if end is not None:
        interval.extend(["--end", f"{end:.9f}"])
    subprocess.run(
        ["node", str(cli), "render", str(composition), "--output", str(video),
         "--fps", str(timeline["fps"]), "--quality", config["quality"], "--workers", str(config["workers"]), *interval],
        cwd=root, env=environment, check=True,
    )
    return video


def mux_narration(ffmpeg: str, picture: Path, narration: Path, output: Path) -> None:
    subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(picture), "-i", str(narration),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", str(output),
    ], check=True)


def mux_audio(ffmpeg: str, picture: Path, audio: Path, output: Path) -> None:
    subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(picture), "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        "-shortest", str(output),
    ], check=True)
