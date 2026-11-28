import json
import math
import shutil
import subprocess
from contextlib import nullcontext
from pathlib import Path

from src.audio.mixer import render_audio_mix
from src.audio.narration import synthesize
from src.audio.planning import prepare_audio_plan
from src.editing.export import export_editors
from src.editing.options import load_editing_settings
from src.editing.timeline import build_timeline
from src.editing.tracks import validate_timeline
from src.materials.catalog import write_json_atomic, resolve_asset, file_hash, AssetCandidate
from src.materials.workflow import MaterialSession, scene_query, write_credits
from src.planning.director import plan_storyboard
from src.planning.storyboard import MEDIA_TYPES, scene_asset_references
from src.rendering.composition import make_composition
from src.rendering.render import find_tools, render_composition, mux_audio
from src.subtitles.srt import write_srt


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def visual_range(previous: dict, current: dict) -> tuple[int, int] | None:
    """Return the contiguous frame interval to replace; an empty interval means no visual changes."""
    fps = current["fps"]
    total = round(current["duration"] * fps)
    if any(previous.get(key) != current.get(key) for key in ("width", "height", "fps", "duration")):
        return 0, total
    old = [track for track in previous["tracks"] if track["kind"] != "audio"]
    new = [track for track in current["tracks"] if track["kind"] != "audio"]
    if old == new:
        return None
    if [(t["id"], t.get("muted"), [c["id"] for c in t["clips"]]) for t in old] != [
            (t["id"], t.get("muted"), [c["id"] for c in t["clips"]]) for t in new]:
        return 0, total
    changed = []
    for old_track, new_track in zip(old, new):
        if {k: v for k, v in old_track.items() if k != "clips"} != {k: v for k, v in new_track.items() if k != "clips"}:
            return 0, total
        for before, after in zip(old_track["clips"], new_track["clips"]):
            if before == after:
                continue
            if before["start"] != after["start"] or before["duration"] != after["duration"]:
                return 0, total
            changed.append(after)
    if not changed:
        return 0, total
    start = max(0, math.floor(min(c["start"] for c in changed) * fps + 1e-7))
    end = min(total, math.ceil(max(c["start"] + c["duration"] for c in changed) * fps - 1e-7))
    return start, end


def _audio_signature(timeline: dict):
    return (timeline.get("audio_settings", {}), [t for t in timeline["tracks"] if t["kind"] == "audio"])


def _frame_count(ffprobe: str, video: Path) -> int:
    result = subprocess.check_output([ffprobe, "-v", "error", "-select_streams", "v:0",
                                      "-show_entries", "stream=nb_frames", "-of", "csv=p=0", str(video)])
    return int(result.strip())


def _splice_picture(ffmpeg: str, previous: Path, patch: Path, destination: Path,
                    start: int, end: int, total: int, fps: int) -> None:
    chains, labels = [], []
    for stream, begin, finish in ((0, 0, start), (1, 0, end - start), (0, end, total)):
        if begin == finish:
            continue
        label = f"v{len(labels)}"
        chains.append(f"[{stream}:v]trim=start_frame={begin}:end_frame={finish},setpts=PTS-STARTPTS[{label}]")
        labels.append(f"[{label}]")
    chains.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[out]")
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(previous), "-i", str(patch),
                    "-filter_complex", ";".join(chains), "-map", "[out]", "-c:v", "libx264", "-preset", "fast",
                    "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps), "-fps_mode", "cfr", str(destination)], check=True)


class ProductionTools:
    def __init__(self, root: Path, script_dir: Path, render_config: dict, request: dict):
        self.root, self.script_dir, self.config, self.request = root, script_dir, render_config, request
        self.ffmpeg, self.ffprobe = find_tools(root)

    def materials(self):
        if self.request["materials"] == "off":
            return nullcontext(None)
        session = MaterialSession(self.root, self.script_dir, self.request.get("asset_vision"), self.request.get("stock"))
        if self.request.get("recursive_assets"):
            try:
                known = {record["reference"] for record in session.records}
                candidates = [AssetCandidate(path.resolve(), path.relative_to(self.script_dir).as_posix())
                              for path in sorted(self.script_dir.rglob("*"))
                              if path.is_file() and path.suffix.lower() in MEDIA_TYPES
                              and path.relative_to(self.script_dir).as_posix() not in known]
                if candidates:
                    session.refresh(candidates)
            except BaseException:
                session.__exit__(None, None, None)
                raise
        return session

    def catalog(self, query: str) -> list[dict]:
        with self.materials() as session:
            return session.director_catalog(query) if session else []

    def plan(self, source: Path, destination: Path):
        catalog = self.catalog(source.read_text(encoding="utf-8-sig")) if source.suffix == ".txt" else []
        storyboard = plan_storyboard(source, self.root, self.request["planner"], catalog=catalog)
        write_json_atomic(destination, storyboard)

    def select_materials(self, storyboard: dict, automatic: bool, destination: Path, manifest_file: Path):
        with self.materials() as session:
            if session:
                storyboard, manifest = session.resolve(storyboard, self.config["width"], self.config["height"], automatic)
            else:
                if any(scene["layout"] == "media" and not scene_asset_references(scene) for scene in storyboard["scenes"]):
                    raise ValueError("Media queries require automatic material selection.")
                manifest = {"mode": "off", "selections": [], "unmatched": []}
        write_json_atomic(destination, storyboard)
        write_json_atomic(manifest_file, manifest)

    def voice(self, storyboard: dict, folder: Path):
        editing = load_editing_settings(self.root, storyboard, self.request.get("tts"))
        audio_plan = prepare_audio_plan(storyboard, editing, self.script_dir, self.root, self.ffmpeg, self.ffprobe)
        segments = synthesize(storyboard, folder, self.config, editing, self.ffmpeg, self.script_dir)
        write_json_atomic(folder / "editing.json", editing)
        write_json_atomic(folder / "audio_plan.json", audio_plan)
        write_json_atomic(folder / "segments.json", segments)

    def timeline(self, storyboard: dict, voice: Path, destination: Path, candidates_file: Path, snapshot_file: Path):
        timeline = build_timeline(storyboard, read_json(voice / "segments.json"), voice, self.config,
                                  read_json(voice / "editing.json"), read_json(voice / "audio_plan.json"),
                                  self.script_dir, self.root, self.ffprobe)
        timeline["source_root"] = str(self.script_dir)
        candidates = {}
        scenes = {scene["id"]: scene for scene in timeline["scenes"]}
        with self.materials() as session:
            if session:
                for track in timeline["tracks"]:
                    for clip in track["clips"]:
                        if clip["type"] != "media" or clip.get("scene_id") not in scenes:
                            continue
                        scene = scenes[clip["scene_id"]]
                        query = scene_query(scene)
                        hits = session.search(query, limit=5)
                        candidates[clip["id"]] = [
                            {"reference": hit["record"]["reference"], "kind": hit["record"]["kind"], "range": hit["range"],
                             "score": hit["score"], "description": hit["record"]["description"][:200]}
                            for hit in hits if hit["score"] >= session.settings.min_match_score
                        ]
        sources = self._sources(timeline)
        for options in candidates.values():
            for candidate in options:
                reference = candidate["reference"]
                sources[f"visual:{reference}"] = resolve_asset(reference, self.script_dir, self.root)
        snapshot = {key: {"path": str(path.resolve()), "sha256": file_hash(path)} for key, path in sources.items()}
        write_json_atomic(destination, timeline)
        write_json_atomic(candidates_file, candidates)
        write_json_atomic(snapshot_file, snapshot)

    def _sources(self, timeline: dict) -> dict[str, Path]:
        sources = {}
        for track in timeline["tracks"]:
            if track.get("muted"):
                continue
            for clip in track["clips"]:
                if clip["type"] == "media":
                    reference = clip["asset"]
                    sources[f"visual:{reference}"] = resolve_asset(reference, self.script_dir, self.root)
                elif clip["type"] == "audio":
                    path = Path(clip["source"]).resolve()
                    sources[f"audio:{path}"] = path
        return sources

    def verify_sources(self, timeline: dict, snapshot: dict):
        for key, path in self._sources(timeline).items():
            saved = snapshot.get(key)
            if not saved or str(path.resolve()) != saved["path"] or not path.is_file() or file_hash(path) != saved["sha256"]:
                raise RuntimeError(f"Source media changed during the job: {path}. Restore the source or start a new job.")

    def render(self, revision: Path, previous: Path | None):
        timeline = validate_timeline(read_json(revision / "timeline.json"))
        write_srt(timeline["captions"], revision / "subtitles.srt")
        picture = revision / "picture.mp4"
        audio_folder = revision / "audio"
        old_timeline = read_json(previous / "timeline.json") if previous else None
        interval = visual_range(old_timeline, timeline) if previous else (0, round(timeline["duration"] * timeline["fps"]))
        metadata = {"picture_mode": "full", "audio_mode": "mixed"}
        if previous and interval is None:
            shutil.copy2(previous / "picture.mp4", picture)
            shutil.copytree(previous / "composition", revision / "composition", dirs_exist_ok=True)
            metadata["picture_mode"] = "reused"
        else:
            composition = make_composition(timeline, self.script_dir, self.root, revision, self.ffmpeg)
            total = round(timeline["duration"] * timeline["fps"])
            start, end = interval
            if previous and 0 < end - start < total:
                patch = revision / "picture-patch.mp4"
                try:
                    render_composition(self.root, composition, revision, timeline, self.config, self.ffmpeg, self.ffprobe,
                                       start=start / timeline["fps"], end=end / timeline["fps"], output=patch)
                    if _frame_count(self.ffprobe, patch) != end - start or _frame_count(self.ffprobe, previous / "picture.mp4") != total:
                        raise ValueError("Partial render frame count differs from the requested interval.")
                    _splice_picture(self.ffmpeg, previous / "picture.mp4", patch, picture, start, end, total, timeline["fps"])
                    if _frame_count(self.ffprobe, picture) != total:
                        raise ValueError("Spliced picture frame count differs from the timeline.")
                    metadata.update(picture_mode="partial", start_frame=start, end_frame=end, total_frames=total)
                except (ValueError, OSError, subprocess.SubprocessError) as error:
                    metadata["partial_fallback"] = str(error)
                    render_composition(self.root, composition, revision, timeline, self.config, self.ffmpeg, self.ffprobe)
            else:
                render_composition(self.root, composition, revision, timeline, self.config, self.ffmpeg, self.ffprobe)
        if previous and _audio_signature(old_timeline) == _audio_signature(timeline):
            shutil.copytree(previous / "audio", audio_folder, dirs_exist_ok=True)
            mixed = audio_folder / "mixed.wav"
            metadata["audio_mode"] = "reused"
        else:
            mixed, _ = render_audio_mix(timeline, revision, self.ffmpeg)
        mux_audio(self.ffmpeg, picture, mixed, revision / "video.mp4")
        write_json_atomic(revision / "render.json", metadata)

    def manifest(self, timeline: dict, initial: dict) -> dict:
        if self.request["materials"] == "off":
            return initial
        original = {(item["scene"], item["slot"], item["reference"]): item for item in initial["selections"]}
        entries = []
        with self.materials() as session:
            for track in timeline["tracks"]:
                if track.get("muted"):
                    continue
                for clip in track["clips"]:
                    if clip["type"] != "media":
                        continue
                    key = (clip.get("scene_id", clip["id"]), clip.get("slot", 1), clip["asset"])
                    entry = original.get(key)
                    if not entry:
                        record = session.record_for(clip["asset"])
                        entry = {"scene": key[0], "slot": key[1], "reference": key[2], "asset_id": record["id"],
                                 "kind": record["kind"], "duration": record["duration"], "reason": "edited",
                                 "source": record["source"]}
                    entries.append({**entry, "range": clip.get("source_range")})
        return {**initial, "selections": entries}

    def deliver(self, revision: Path, output: Path, name: str, manifest: dict, quality: dict):
        timeline = read_json(revision / "timeline.json")
        output.mkdir(parents=True, exist_ok=True)
        for filename in ("video.mp4", "timeline.json", "subtitles.srt", "render.json"):
            shutil.copy2(revision / filename, output / filename)
        if self.request["export"]:
            export_build = revision / "export"
            export_build.mkdir(exist_ok=True)
            make_composition(timeline, self.script_dir, self.root, export_build, self.ffmpeg, clean=True)
            clean = render_composition(self.root, export_build / "composition-clean", export_build, timeline, self.config,
                                       self.ffmpeg, self.ffprobe, clean=True)
            stems = {}
            for role in ("narration", "music", "effects"):
                folder = revision / "audio"
                path = folder / ("music-ducked.wav" if role == "music" and (folder / "music-ducked.wav").is_file() else f"{role}.wav")
                if path.is_file():
                    stems[role] = path
            export_editors(self.root, output, name, timeline, clean, stems, output / "subtitles.srt", self.request["export"])
        write_json_atomic(output / "materials.json", manifest)
        write_credits(output, manifest["selections"])
        if manifest["selections"] and self.request["materials"] != "off":
            with self.materials() as session:
                manifest["run_id"] = session.index.record_usage(name, output / "video.mp4", manifest["selections"])
                write_json_atomic(output / "materials.json", manifest)
        write_json_atomic(output / "quality_report.json", quality)
