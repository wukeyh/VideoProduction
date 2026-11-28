import argparse
import json
import re
import sys
import subprocess
from datetime import datetime
from pathlib import Path

from src.agents.settings import load_agent_config
from src.agents.state import JobState, job_lock
from src.agents.workflow import run_job
from src.agents.tools import read_json

ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Agent-driven local video production with quality gates and repair.")
    parser.add_argument("script", nargs="?", type=Path, help="Source .txt or .json script")
    parser.add_argument("--topic", help="Generate a script from a topic using the configured director model")
    parser.add_argument("--assets", type=Path, help="Directory of source media; may also be used as sole input")
    parser.add_argument("--reference", action="append", type=Path, default=[], help="UTF-8 reference document for script/model review")
    parser.add_argument("--name", help="Unique project/job name")
    parser.add_argument("--resume", action="store_true", help="Resume a job after a stopped or failed stage")
    parser.add_argument("--status", action="store_true", help="Print an existing job state")
    parser.add_argument("--planner", choices=("auto", "rule", "llm"), default=None)
    parser.add_argument("--materials", choices=("auto", "off"), default=None)
    parser.add_argument("--asset-vision", choices=("auto", "metadata", "local", "api"))
    parser.add_argument("--stock", choices=("off", "pexels"))
    parser.add_argument("--tts", choices=("windows", "cosyvoice"))
    parser.add_argument("--review", choices=("auto", "rules", "model"))
    parser.add_argument("--review-vision", action="store_true", help="Send sampled video frames to the configured review model")
    parser.add_argument("--speech-review", action="store_true", help="Verify the rendered audio with local Whisper recognition")
    parser.add_argument("--max-revisions", type=int, help="Maximum number of automatic repair rounds (0-10)")
    parser.add_argument("--strict", action="store_true", help="Treat quality warnings as blocking")
    parser.add_argument("--export", nargs="+", choices=("otio", "jianying"), default=[])
    args = parser.parse_args()

    if args.resume or args.status:
        if not args.name or any((args.script, args.topic, args.assets, args.reference, args.planner, args.materials,
                                 args.asset_vision, args.stock, args.tts, args.review, args.review_vision,
                                 args.max_revisions is not None, args.strict, args.export, args.speech_review)):
            parser.error("--resume/--status require just --name; job options are saved at creation.")
        if args.resume and args.status:
            parser.error("Choose --resume or --status.")
    else:
        if not args.script and not args.topic and not args.assets:
            parser.error("Provide a script, --topic, or --assets.")
        if args.script and args.topic:
            parser.error("Choose a source script or a topic.")
        if args.materials == "off" and (args.asset_vision or args.stock == "pexels" or (args.assets and not args.script)):
            parser.error("Asset recognition and asset-only input require --materials auto.")

    name = args.name
    if not name:
        if args.script:
            original = args.script.resolve()
            name = original.parent.name if original.stem == "script" else original.stem
        else:
            name = "agent-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    if not re.fullmatch(r"[\w-]+", name):
        parser.error("Project name may contain only letters, numbers, underscores and hyphens.")
    folder = ROOT / "projects" / name / "agent"
    if args.status:
        print(json.dumps(JobState(folder).data, ensure_ascii=False, indent=2))
        return 0

    with job_lock(folder):
        if args.resume:
            state = JobState(folder)
        else:
            script = args.script.resolve(strict=True) if args.script else None
            if script and (not script.is_file() or script.suffix.lower() not in {".txt", ".json"}):
                parser.error("Script must be a UTF-8 .txt or .json file.")
            assets = args.assets.resolve(strict=True) if args.assets else None
            if assets and not assets.is_dir():
                parser.error("--assets requires a directory.")
            source_root = assets or (script.parent if script else ROOT / "assets")
            config = load_agent_config(ROOT)
            if args.review:
                config["review"]["mode"] = args.review
            if args.review_vision:
                config["review"]["vision"] = True
                if args.review == "rules":
                    parser.error("--review-vision requires model review.")
                config["review"]["mode"] = "model"
            if args.speech_review:
                config["speech_review"]["enabled"] = True
            if args.max_revisions is not None:
                if not 0 <= args.max_revisions <= 10:
                    parser.error("--max-revisions must be between 0 and 10.")
                config["max_revisions"] = args.max_revisions
            if args.strict:
                config["quality"]["warnings_are_errors"] = True
            topic = args.topic or (assets.name if assets and not script else "")
            request = {
                "name": name, "script": str(script) if script else None, "source_root": str(source_root),
                "topic": topic, "recursive_assets": bool(assets),
                "asset_only": bool(assets and not script and not args.topic), "references": [str(path.resolve(strict=True)) for path in args.reference],
                "planner": args.planner or "auto", "materials": args.materials or "auto",
                "asset_vision": args.asset_vision, "stock": args.stock, "tts": args.tts,
                "export": args.export, "agent_config": config, "render_config": read_json(ROOT / "config/defaults.json"),
            }
            if (ROOT / "outputs" / name / "agent").exists():
                raise ValueError("The agent output directory already exists. Choose a new name.")
            state = JobState(folder, request)
        try:
            return run_job(ROOT, state)
        except KeyboardInterrupt:
            state.set_status("interrupted")
            raise
        except Exception as error:
            state.set_status("failed", failure=str(error))
            raise


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Agent failed: {error}", file=sys.stderr)
        raise SystemExit(1)
