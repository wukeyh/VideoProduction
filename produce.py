import argparse
import json
import re
from pathlib import Path

from src.audio.narration import synthesize
from src.editing.timeline import build_timeline
from src.planning.storyboard import load_storyboard
from src.quality_check.probe import check_video
from src.rendering.composition import make_composition
from src.rendering.render import find_tools, mux_narration, render_composition
from src.subtitles.srt import write_srt

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Local script-to-video production pipeline.")
    parser.add_argument("script", type=Path, help="UTF-8 script file (.json or .txt)")
    parser.add_argument("--name", help="Output project name (defaults to the script's folder or stem)")
    parser.add_argument("--plan-only", action="store_true", help="Build the storyboard without rendering")
    args = parser.parse_args()
    script = args.script.resolve(strict=True)
    name = args.name or (script.parent.name if script.stem == "script" else script.stem)
    if not re.fullmatch(r"[\w-]+", name) or name in {".", ".."}:
        parser.error("Project name must contain only letters, numbers, underscores or hyphens.")
    build = ROOT / "projects" / name / "build"
    build.mkdir(parents=True, exist_ok=True)
    config = json.loads((ROOT / "config" / "defaults.json").read_text(encoding="utf-8"))
    print("[1/6] Script -> storyboard", flush=True)
    storyboard = load_storyboard(script)
    (build / "storyboard.json").write_text(json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.plan_only:
        return

    ffmpeg, ffprobe = find_tools(ROOT)
    output = ROOT / "outputs" / name
    output.mkdir(parents=True, exist_ok=True)

    print("[2/6] Local voiceover", flush=True)
    segments = synthesize(storyboard, build, config)
    print("[3/6] Timeline and subtitles", flush=True)
    timeline = build_timeline(storyboard, segments, build, config)
    write_srt(timeline["captions"], build / "subtitles.srt")
    print("[4/6] Build HyperFrames composition", flush=True)
    composition = make_composition(timeline, script.parent, ROOT, build, ffmpeg)
    print("[5/6] Render and mix", flush=True)
    picture = render_composition(ROOT, composition, build, timeline, config, ffmpeg, ffprobe)
    temporary = build / "finished.mp4"
    mux_narration(ffmpeg, picture, build / "narration.wav", temporary)
    print("[6/6] Verify output", flush=True)
    report = check_video(ffprobe, temporary, timeline)
    temporary.replace(output / "video.mp4")
    (build / "subtitles.srt").replace(output / "subtitles.srt")
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Finished: {output / 'video.mp4'}", flush=True)


if __name__ == "__main__":
    main()
