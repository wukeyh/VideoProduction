import importlib.util
import subprocess
import shutil
from pathlib import Path

from src.agents.repair import apply_repairs
from src.agents.settings import review_settings
from src.agents.reviewer import review_with_model
from src.agents.state import JobState
from src.agents.tools import ProductionTools, read_json
from src.agents.writer import draft_script, normalized_text, source_narration
from src.materials.catalog import file_hash, write_json_atomic, resolve_asset
from src.materials.analysis import probe_media
from src.planning.storyboard import IMAGE_TYPES
from src.quality_check.audit import inspect_timeline, inspect_render, issue
from src.quality_check.speech import inspect_speech


def _inputs(state: JobState, tools: ProductionTools, source: Path, references: Path):
    request = state.data["request"]
    texts = [Path(path).read_text(encoding="utf-8-sig") for path in request["references"]]
    write_json_atomic(references, texts)
    if request["script"]:
        shutil.copy2(request["script"], source)
    else:
        catalog = tools.catalog(request["topic"])
        if request.get("asset_only") and not catalog:
            raise ValueError("The supplied asset folder has no indexed media.")
        draft_script(tools.root, request["topic"], texts, catalog, source)
    source_narration(source)


def _material_issues(tools: ProductionTools, timeline: dict, manifest: dict, policy: dict) -> list[dict]:
    issues = []
    for item in manifest.get("unmatched", []):
        issues.append(issue("unmatched_asset", "warning", "A requested visual could not be matched; a fallback layout was used.",
                            item["scene"], evidence={"query": item["query"]}))
    used = {}
    for track in timeline["tracks"]:
        if track.get("muted"):
            continue
        for clip in track["clips"]:
            if clip["type"] != "media":
                continue
            try:
                source = resolve_asset(clip["asset"], tools.script_dir, tools.root)
                kind = "image" if source.suffix.lower() in IMAGE_TYPES else "video"
                metadata = probe_media(source, kind, tools.ffprobe)
            except (ValueError, OSError, subprocess.SubprocessError):
                issues.append(issue("asset_probe", "error", "Could not inspect used media.", clip["id"]))
                continue
            used.setdefault(str(source), set()).add(clip.get("scene_id", clip["id"]))
            if min(metadata["width"], metadata["height"]) < policy.get("min_asset_short_side", 320):
                issues.append(issue("low_resolution_asset", "warning", "Source material is smaller than the configured resolution threshold.",
                                    clip["id"], evidence={"width": metadata["width"], "height": metadata["height"]}))
    for source, scenes in used.items():
        if len(scenes) > 3:
            issues.append(issue("repeated_asset", "warning", "The same source material appears in more than three scenes.",
                                evidence={"asset": source, "scenes": sorted(scenes)}))
    return issues


def _blocking(issues: list[dict], policy: dict) -> list[dict]:
    return [entry for entry in issues if entry["severity"] == "error" or policy["warnings_are_errors"]]


def _audit(tools: ProductionTools, config: dict, revision: Path, expected: str,
           candidates: dict, references: list[str], initial_manifest: dict):
    timeline = read_json(revision / "timeline.json")
    review_folder = revision / "review"
    metrics, issues, frames = inspect_render(tools.root, tools.ffmpeg, tools.ffprobe, revision / "video.mp4",
        timeline, revision / "composition", revision / "audio", review_folder, config["quality"])
    issues = inspect_timeline(timeline, expected, config["quality"]) + issues
    manifest = tools.manifest(timeline, initial_manifest)
    write_json_atomic(revision / "materials.json", manifest)
    issues.extend(_material_issues(tools, timeline, manifest, config["quality"]))
    speech, speech_issues = inspect_speech(tools.root, revision / "video.mp4", expected, config.get("speech_review", {}))
    issues.extend(speech_issues)
    if _blocking(issues, config["quality"]):
        model = {"status": "deferred_until_rule_checks_pass", "vision": False}
    else:
        model, model_issues = review_with_model(config, timeline, frames, candidates, references)
        issues.extend(model_issues)
    blocking = _blocking(issues, config["quality"])
    quality = {
        "schema_version": 1, "revision": int(revision.name),
        "status": "needs_revision" if blocking else "passed",
        "counts": {"errors": sum(item["severity"] == "error" for item in issues),
                   "warnings": sum(item["severity"] == "warning" for item in issues),
                   "blocking": len(blocking)},
        "criteria": config["quality"], "metrics": metrics, "model_review": model, "speech_review": speech,
        "scope": {"source_text_verified": True, "real_world_facts_independently_verified": False,
                  "rendered_frame_samples": len(frames), "speech_recognition_verification": speech["status"] == "complete"},
        "issues": issues, "frames": frames,
    }
    write_json_atomic(revision / "quality_report.json", quality)


def _repair(previous: Path, destination: Path, policy: dict, candidates: dict):
    quality = read_json(previous / "quality_report.json")
    revised, changes = apply_repairs(read_json(previous / "timeline.json"), _blocking(quality["issues"], policy), candidates)
    write_json_atomic(destination / "timeline.json", revised)
    write_json_atomic(destination / "changes.json", changes)


def _verify_delivery(receipt: Path):
    data = read_json(receipt)
    for artifact in data["artifacts"]:
        path = Path(artifact["path"])
        if not path.is_file() or file_hash(path) != artifact["sha256"]:
            raise RuntimeError(f"Delivered artifact changed or is missing: {path}.")
    return data["output"]


def run_job(root: Path, state: JobState) -> int:
    request = state.data["request"]
    config = request["agent_config"]
    policy = config["quality"]
    folder = state.folder
    receipt = folder / "delivery.json"
    if state.data["status"] == "delivered":
        print(f"Delivered: {_verify_delivery(receipt)}", flush=True)
        return 0
    if state.data["status"] == "needs_review":
        print(f"Quality review requires attention: {state.data['quality_report']}", flush=True)
        return 2
    state.set_status("running")
    if config["review"]["mode"] != "rules":
        settings = review_settings(config)
        if config["review"]["mode"] == "model" or settings.configured:
            settings.endpoint()
    if config.get("speech_review", {}).get("enabled") and importlib.util.find_spec("faster_whisper") is None:
        raise RuntimeError("Speech review requires pip install -r requirements-alignment.txt.")
    tools = ProductionTools(root, Path(request["source_root"]), request["render_config"], request)
    attempts = config["stage_attempts"]

    def stage(name, action, outputs):
        state.run_stage(name, action, outputs, attempts)

    source = folder / ("source.json" if request["script"] and Path(request["script"]).suffix.lower() == ".json" else "source.txt")
    references_file = folder / "references.json"
    stage("writer", lambda: _inputs(state, tools, source, references_file), [source, references_file])
    expected = source_narration(source)
    references = read_json(references_file)
    planned, storyboard = folder / "planned.json", folder / "storyboard.json"
    initial_manifest = folder / "materials.json"

    def plan():
        tools.plan(source, planned)
        actual = normalized_text("".join(scene["narration"] for scene in read_json(planned)["scenes"]))
        if actual != expected:
            raise ValueError("The director changed the source narration.")

    stage("director", plan, [planned])
    stage("materials", lambda: tools.select_materials(read_json(planned), source.suffix == ".txt", storyboard, initial_manifest),
          [storyboard, initial_manifest])
    voice = folder / "voice"
    voice.mkdir(exist_ok=True)
    stage("voice", lambda: tools.voice(read_json(storyboard), voice),
          lambda: [voice / name for name in ("segments.json", "editing.json", "audio_plan.json")] +
                  sorted((voice / "speech").glob("*.wav")))
    revisions = folder / "revisions"
    first = revisions / "000"
    first.mkdir(parents=True, exist_ok=True)
    candidate_file = folder / "asset_candidates.json"
    sources_file = folder / "source_assets.json"
    stage("timeline", lambda: tools.timeline(read_json(storyboard), voice, first / "timeline.json", candidate_file, sources_file),
          [first / "timeline.json", candidate_file, sources_file])
    candidates = read_json(candidate_file)
    snapshot = read_json(sources_file)

    def revision_at(index):
        path = revisions / f"{index:03}"
        path.mkdir(exist_ok=True)
        return path

    for index in range(config["max_revisions"] + 1):
        current = revision_at(index)
        state.data["revision"] = index
        state.save()
        if index:
            previous = revision_at(index - 1)
            stage(f"repair.{index}", lambda: _repair(previous, current, policy, candidates),
                  [current / "timeline.json", current / "changes.json"])
            changes = read_json(current / "changes.json")
            if not changes:
                state.set_status("needs_review", revision=index - 1,
                                 quality_report=str(previous / "quality_report.json"),
                                 candidate=str(previous / "video.mp4"), reason="No further supported repair.")
                return 2
        else:
            previous = None

        preflight = current / "preflight.json"
        stage(f"preflight.{index}", lambda: write_json_atomic(preflight, {
            "issues": inspect_timeline(read_json(current / "timeline.json"), expected, policy)
        }), [preflight])
        preflight_issues = read_json(preflight)["issues"]
        if any(item["severity"] == "error" for item in preflight_issues):
            state.set_status("needs_review", quality_report=str(preflight), reason="Timeline preflight failed.")
            return 2
        def render():
            tools.verify_sources(read_json(current / "timeline.json"), snapshot)
            tools.render(current, previous)
            tools.verify_sources(read_json(current / "timeline.json"), snapshot)

        tools.verify_sources(read_json(current / "timeline.json"), snapshot)
        stage(f"render.{index}", render,
              lambda: [current / name for name in ("video.mp4", "picture.mp4", "subtitles.srt", "render.json")] +
                      [current / "composition" / name for name in ("index.html", "base.css", "animation.js", "gsap.min.js")] +
                      sorted((current / "composition" / "media").glob("*")) +
                      sorted((current / "audio").glob("*.wav")))
        stage(f"review.{index}", lambda: _audit(tools, config, current, expected, candidates, references, read_json(initial_manifest)),
              lambda: [current / "quality_report.json", current / "materials.json"] +
                      sorted((current / "review" / "frames").glob("*.jpg")) +
                      [current / "review" / name for name in ("layout.json", "ffmpeg-review.log")])
        quality = read_json(current / "quality_report.json")
        state.event(f"review.{index}", quality["status"], f"{quality['counts']['blocking']} blocking issue(s)")
        if quality["status"] == "passed":
            output = root / "outputs" / request["name"] / "agent"

            def deliver():
                tools.verify_sources(read_json(current / "timeline.json"), snapshot)
                tools.deliver(current, output, request["name"], read_json(current / "materials.json"), quality)
                files = sorted(path for path in output.rglob("*") if path.is_file())
                write_json_atomic(receipt, {"output": str(output), "revision": index,
                                           "artifacts": [{"path": str(path), "sha256": file_hash(path)} for path in files]})

            stage("delivery", deliver, [receipt])
            state.set_status("delivered", output=str(output), quality_report=str(current / "quality_report.json"))
            print(f"Delivered: {_verify_delivery(receipt)}", flush=True)
            return 0
        if index == config["max_revisions"]:
            state.set_status("needs_review", quality_report=str(current / "quality_report.json"),
                             candidate=str(current / "video.mp4"), reason="Maximum automatic revisions reached.")
            return 2
    raise RuntimeError("Agent job ended without a delivery decision.")
