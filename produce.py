import argparse
import json
import re
from contextlib import ExitStack
from pathlib import Path

from src.audio.narration import synthesize
from src.editing.timeline import build_timeline
from src.materials.catalog import write_json_atomic
from src.materials.workflow import MaterialSession, write_credits
from src.planning.director import plan_storyboard
from src.planning.storyboard import load_storyboard, scene_asset_references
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
    parser.add_argument("--planner", choices=("auto", "rule", "llm"), default="auto", help="Select the script planner")
    parser.add_argument("--storyboard", type=Path, help="Render a reviewed JSON storyboard for the original script")
    parser.add_argument("--materials", choices=("auto", "off"), default="auto", help="Index and match local materials")
    parser.add_argument("--asset-vision", choices=("auto", "metadata", "local", "api"), help="Override asset recognition backend")
    parser.add_argument("--stock", choices=("off", "pexels"), help="Override optional stock provider")
    args = parser.parse_args()
    script = args.script.resolve(strict=True)
    name = args.name or (script.parent.name if script.stem == "script" else script.stem)
    if not re.fullmatch(r"[\w-]+", name) or name in {".", ".."}:
        parser.error("Project name must contain only letters, numbers, underscores or hyphens.")
    if args.materials == "off" and (args.asset_vision or args.stock == "pexels"):
        parser.error("Asset recognition and stock search require --materials auto.")
    build = ROOT / "projects" / name / "build"
    build.mkdir(parents=True, exist_ok=True)
    config = json.loads((ROOT / "config" / "defaults.json").read_text(encoding="utf-8"))
    print("[1/6] Script -> storyboard and materials", flush=True)

    with ExitStack() as stack:
        session = None
        manifest = {"mode": "off", "selections": [], "unmatched": []}
        try:
            if args.materials == "auto":
                session = stack.enter_context(MaterialSession(ROOT, script.parent, args.asset_vision, args.stock))
                print(f"      Indexed {len(session.records)} materials ({session.vision.key})", flush=True)
                for error in session.summary["errors"]:
                    print(f"      Asset skipped: {error['reference']} — {error['error']}", flush=True)
                for warning in session.summary["warnings"]:
                    print(f"      Asset warning: {warning['reference']} — {warning['warning']}", flush=True)
            if args.storyboard:
                if args.storyboard.suffix.lower() != ".json":
                    parser.error("--storyboard requires a JSON file.")
                storyboard = load_storyboard(args.storyboard.resolve(strict=True))
            else:
                catalog = None
                if session and script.suffix.lower() == ".txt" and args.planner != "rule":
                    catalog = session.director_catalog(script.read_text(encoding="utf-8-sig"))
                storyboard = plan_storyboard(script, ROOT, args.planner, catalog=catalog)
            if session:
                generated = script.suffix.lower() == ".txt" and not args.storyboard
                storyboard, manifest = session.resolve(storyboard, config["width"], config["height"], generated)
                print(f"      Matched {len(manifest['selections'])} material slots", flush=True)
            elif any(scene["layout"] == "media" and not scene_asset_references(scene) for scene in storyboard["scenes"]):
                parser.error("An unresolved media query requires --materials auto.")
        except (RuntimeError, ValueError, OSError) as error:
            parser.error(str(error))

        planner = storyboard.get("planner", {})
        print(f"      Planner: {planner.get('engine', 'manual') if isinstance(planner, dict) else 'manual'}", flush=True)
        write_json_atomic(build / "storyboard.json", storyboard)
        write_json_atomic(build / "materials.json", manifest)
        if args.plan_only:
            print(f"Storyboard: {build / 'storyboard.json'}", flush=True)
            print(f"Materials: {build / 'materials.json'}", flush=True)
            return

        ffmpeg, ffprobe = session.tools if session and session.tools else find_tools(ROOT)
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
        write_json_atomic(output / "report.json", report)
        if session:
            session.finish(name, output, manifest)
        else:
            write_json_atomic(output / "materials.json", manifest)
            write_credits(output, [])
        print(f"Finished: {output / 'video.mp4'}", flush=True)


if __name__ == "__main__":
    main()
