import argparse
import json
import re
import shutil
from contextlib import ExitStack
from pathlib import Path

from src.audio.narration import synthesize
from src.audio.mixer import render_audio_mix
from src.audio.planning import prepare_audio_plan
from src.editing.options import load_editing_settings
from src.editing.tracks import load_timeline
from src.editing.export import export_editors
from src.editing.timeline import build_timeline
from src.materials.catalog import write_json_atomic
from src.materials.workflow import MaterialSession, write_credits
from src.planning.director import plan_storyboard
from src.planning.storyboard import load_storyboard, scene_asset_references
from src.quality_check.probe import check_video
from src.rendering.composition import make_composition
from src.rendering.render import find_tools, mux_audio, render_composition
from src.subtitles.srt import write_srt

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Local script-to-video production pipeline.")
    parser.add_argument("script", nargs="?", type=Path, help="UTF-8 script file (.json or .txt)")
    parser.add_argument("--name", help="Output project name (defaults to the script's folder or stem)")
    parser.add_argument("--plan-only", action="store_true", help="Build the storyboard without rendering")
    parser.add_argument("--planner", choices=("auto", "rule", "llm"), default="auto", help="Select the script planner")
    parser.add_argument("--storyboard", type=Path, help="Render a reviewed JSON storyboard for the original script")
    parser.add_argument("--materials", choices=("auto", "off"), default="auto", help="Index and match local materials")
    parser.add_argument("--asset-vision", choices=("auto", "metadata", "local", "api"), help="Override asset recognition backend")
    parser.add_argument("--stock", choices=("off", "pexels"), help="Override optional stock provider")
    parser.add_argument("--timeline", type=Path, help="Render an edited multitrack timeline without synthesizing again")
    parser.add_argument("--tts", choices=("windows", "cosyvoice"), help="Override the voice provider")
    parser.add_argument("--export", nargs="+", choices=("otio", "jianying"), default=[], help="Export editable editor projects")
    args = parser.parse_args()
    if not args.script and not args.timeline:
        parser.error("Provide a script or --timeline.")
    if args.timeline and (args.storyboard or args.plan_only or args.tts):
        parser.error("--timeline cannot be combined with storyboard planning or TTS options.")
    script = args.script.resolve(strict=True) if args.script else None
    timeline_path = args.timeline.resolve(strict=True) if args.timeline else None
    source = timeline_path or script
    parent = source.parent.parent if timeline_path and source.parent.name == "build" else source.parent
    name = args.name or (parent.name if source.stem in {"script", "timeline"} else source.stem)
    if not re.fullmatch(r"[\w-]+", name) or name in {".", ".."}:
        parser.error("Project name must contain only letters, numbers, underscores or hyphens.")
    if args.materials == "off" and (args.asset_vision or args.stock == "pexels"):
        parser.error("Asset recognition and stock search require --materials auto.")
    build = ROOT / "projects" / name / "build"
    build.mkdir(parents=True, exist_ok=True)
    config = json.loads((ROOT / "config" / "defaults.json").read_text(encoding="utf-8"))
    print("[1/6] Script or timeline -> materials", flush=True)

    with ExitStack() as stack:
        session = None
        manifest = {"mode": "off", "selections": [], "unmatched": []}
        try:
            if timeline_path:
                timeline = load_timeline(timeline_path, build)
            script_dir = script.parent if script else Path(timeline.get("source_root", timeline_path.parent))
            if args.materials == "auto":
                session = stack.enter_context(MaterialSession(ROOT, script_dir, args.asset_vision, args.stock))
                print(f"      Indexed {len(session.records)} materials ({session.vision.key})", flush=True)
                for error in session.summary["errors"]:
                    print(f"      Asset skipped: {error['reference']} — {error['error']}", flush=True)
                for warning in session.summary["warnings"]:
                    print(f"      Asset warning: {warning['reference']} — {warning['warning']}", flush=True)
            if timeline_path:
                storyboard = None
            elif args.storyboard:
                if args.storyboard.suffix.lower() != ".json":
                    parser.error("--storyboard requires a JSON file.")
                storyboard = load_storyboard(args.storyboard.resolve(strict=True))
            else:
                catalog = None
                if session and script.suffix.lower() == ".txt" and args.planner != "rule":
                    catalog = session.director_catalog(script.read_text(encoding="utf-8-sig"))
                storyboard = plan_storyboard(script, ROOT, args.planner, catalog=catalog)
            if session and storyboard:
                generated = script.suffix.lower() == ".txt" and not args.storyboard
                storyboard, manifest = session.resolve(storyboard, config["width"], config["height"], generated)
                print(f"      Matched {len(manifest['selections'])} material slots", flush=True)
            elif storyboard and any(scene["layout"] == "media" and not scene_asset_references(scene) for scene in storyboard["scenes"]):
                parser.error("An unresolved media query requires --materials auto.")
        except (RuntimeError, ValueError, OSError) as error:
            parser.error(str(error))

        if storyboard:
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

        if not timeline_path:
            editing = load_editing_settings(ROOT, storyboard, args.tts)
            audio_plan = prepare_audio_plan(storyboard, editing, script_dir, ROOT, ffmpeg, ffprobe)
            print("[2/6] Voiceover", flush=True)
            segments = synthesize(storyboard, build, config, editing, ffmpeg, script_dir)
            print("[3/6] Timeline and subtitles", flush=True)
            timeline = build_timeline(storyboard, segments, build, config, editing, audio_plan, script_dir, ROOT, ffprobe)
        else:
            print("[2/6] Reuse existing voiceover", flush=True)
            print("[3/6] Load edited timeline and subtitles", flush=True)

        timeline["source_root"] = str(script_dir.resolve())
        if session:
            resolved = {(entry["scene"], entry["slot"], entry["reference"]): entry for entry in manifest["selections"]}
            selections = []
            for track in timeline["tracks"]:
                if track.get("muted"):
                    continue
                for clip in track["clips"]:
                    if clip["type"] != "media":
                        continue
                    key = (clip.get("scene_id", clip["id"]), clip.get("slot", 1), clip["asset"])
                    existing = resolved.get(key)
                    if existing:
                        selections.append({**existing, "range": clip.get("source_range")})
                    else:
                        record = session.record_for(clip["asset"])
                        selections.append({"scene": key[0], "slot": key[1], "reference": key[2],
                                           "asset_id": record["id"], "kind": record["kind"], "range": clip.get("source_range"),
                                           "duration": record["duration"], "reason": "specified",
                                           "source": record["source"]})
            manifest = {**manifest, "mode": "auto", "selections": selections}
        write_json_atomic(build / "timeline.json", timeline)
        write_srt(timeline["captions"], build / "subtitles.srt")
        print("[4/6] Build HyperFrames composition", flush=True)
        composition = make_composition(timeline, script_dir, ROOT, build, ffmpeg, clean=bool(args.export))
        print("[5/6] Render and mix", flush=True)
        mixed, stems = render_audio_mix(timeline, build, ffmpeg)
        picture = render_composition(ROOT, composition, build, timeline, config, ffmpeg, ffprobe)
        temporary = build / "finished.mp4"
        mux_audio(ffmpeg, picture, mixed, temporary)
        if args.export:
            clean_picture = render_composition(ROOT, build / "composition-clean", build, timeline, config, ffmpeg, ffprobe, clean=True)
            export_editors(ROOT, output, name, timeline, clean_picture, stems, build / "subtitles.srt", args.export)
        print("[6/6] Verify output", flush=True)
        report = check_video(ffprobe, temporary, timeline)
        temporary.replace(output / "video.mp4")
        shutil.copy2(build / "subtitles.srt", output / "subtitles.srt")
        write_json_atomic(output / "timeline.json", timeline)
        write_json_atomic(output / "report.json", report)
        if session:
            session.finish(name, output, manifest)
        else:
            write_json_atomic(output / "materials.json", manifest)
            write_credits(output, [])
        print(f"Finished: {output / 'video.mp4'}", flush=True)


if __name__ == "__main__":
    main()
