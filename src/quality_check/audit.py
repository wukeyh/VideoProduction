import array
import json
import math
import os
import re
import subprocess
from pathlib import Path

from src.agents.writer import normalized_text
from src.editing.tracks import validate_timeline
from src.planning.storyboard import VIDEO_TYPES
from src.quality_check.probe import check_video


def issue(code: str, severity: str, message: str, target: str = "", repair: dict | None = None,
          evidence: dict | None = None, reviewer: str = "rules") -> dict:
    return {"code": code, "severity": severity, "message": message, "target": target,
            "repair": repair, "evidence": evidence or {}, "reviewer": reviewer}


def active_clips(timeline: dict, kind: str, role: str | None = None) -> list[dict]:
    return sorted((clip for track in timeline["tracks"] if track["kind"] == kind and not track.get("muted")
                   and (role is None or track.get("role") == role) for clip in track["clips"]),
                  key=lambda clip: (clip["start"], clip["id"]))


def inspect_timeline(timeline: dict, expected_narration: str, policy: dict) -> list[dict]:
    validate_timeline(timeline)
    issues = []
    narration = active_clips(timeline, "audio", "narration")
    captions = active_clips(timeline, "caption")
    text = normalized_text("".join(clip.get("text", "") for clip in narration))
    caption_text = normalized_text("".join(clip["text"] for clip in captions))
    if text != expected_narration or caption_text != expected_narration:
        issues.append(issue("source_integrity", "error", "Narration or subtitles differ from the accepted source script."))
    if len(captions) != len(narration):
        issues.append(issue("caption_count", "error", "Narration and subtitle segment counts differ."))
    else:
        tolerance = max(.05, 2 / timeline["fps"])
        for caption, voice in zip(captions, narration):
            if (normalized_text(caption["text"]) != normalized_text(voice.get("text", "")) or
                abs(caption["start"] - voice["start"]) > tolerance or
                abs(caption["duration"] - voice["duration"]) > tolerance):
                issues.append(issue("caption_sync", "error", "Subtitle does not match its narration segment.", caption["id"]))
            words = caption.get("words", [])
            if any(word["start"] < previous["end"] - .002 for previous, word in zip(words, words[1:])):
                issues.append(issue("caption_word_order", "error", "Subtitle word timings are not sequential.", caption["id"]))
            if normalized_text("".join(word["text"] for word in words)) != normalized_text(caption["text"]):
                issues.append(issue("caption_words", "error", "Word timings do not cover subtitle text.", caption["id"]))
            units = len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9]+", caption["text"]))
            rate = units / caption["duration"]
            if rate > policy["caption_max_units_per_second"]:
                issues.append(issue("caption_speed", "warning", "Subtitle reading rate exceeds the configured threshold.",
                                    caption["id"], evidence={"units_per_second": round(rate, 2)}))
    graphics = active_clips(timeline, "graphics")
    position = 0
    for clip in graphics:
        nominal = clip["duration"] - (clip.get("transition_out") or {}).get("duration", 0)
        if not policy.get("min_scene_seconds", 1) <= nominal <= policy.get("max_scene_seconds", 20):
            issues.append(issue("scene_pacing", "warning", "Scene duration is outside the configured pacing range.", clip["id"],
                                evidence={"seconds": nominal}))
        if clip["start"] > position + 1 / timeline["fps"]:
            issues.append(issue("visual_gap", "error", "No graphics scene covers part of the timeline.", clip["id"],
                                evidence={"start": position, "end": clip["start"]}))
        position = max(position, clip["start"] + clip["duration"])
    if position < timeline["duration"] - 1 / timeline["fps"]:
        issues.append(issue("visual_gap", "error", "The timeline ends with an uncovered picture interval."))
    if any(caption.get("timing_source") == "estimated" for caption in captions):
        issues.append(issue("estimated_alignment", "warning", "Some subtitles use estimated word timings."))
    for clip in narration:
        if not Path(clip["source"]).is_file():
            issues.append(issue("missing_voice", "error", "Narration audio file is missing.", clip["id"]))
    return issues


def _run(ffmpeg: str, arguments: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([ffmpeg, "-hide_banner", "-nostats", *arguments],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def _finite(value) -> float | None:
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def _layout(root: Path, composition: Path, folder: Path) -> dict:
    browser = os.environ.get("HYPERFRAMES_BROWSER_PATH")
    if not browser:
        candidates = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        ]
        browser = next((str(path) for path in candidates if path.is_file()), None)
    if not browser:
        raise RuntimeError("Set HYPERFRAMES_BROWSER_PATH to Chrome or Chromium for layout review.")
    output = folder / "layout.json"
    result = subprocess.run(["node", str(root / "src/quality_check/layout.cjs"), str(composition), browser, str(output)],
                            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    if result.returncode:
        raise RuntimeError(f"Browser layout review failed: {result.stderr.strip()}")
    return json.loads(output.read_text(encoding="utf-8"))


def _pcm(ffmpeg: str, source: Path) -> array.array:
    content = subprocess.check_output([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(source),
                                       "-ar", "8000", "-ac", "1", "-f", "s16le", "-"])
    return array.array("h", content)


def _rms(samples) -> float:
    if not samples:
        return -120.
    mean = sum(value * value for value in samples) / len(samples)
    return 10 * math.log10(max(mean / 32768 ** 2, 1e-12))


def _audio_balance(ffmpeg: str, audio_folder: Path, timeline: dict, policy: dict) -> tuple[dict, list[dict]]:
    issues = []
    voice = _pcm(ffmpeg, audio_folder / "narration.wav")
    for clip in active_clips(timeline, "audio", "narration"):
        start, end = round(clip["start"] * 8000), round((clip["start"] + clip["duration"]) * 8000)
        rms = _rms(voice[start:end])
        if rms < policy["min_speech_rms_dbfs"]:
            issues.append(issue("silent_narration", "error", "Narration segment is inaudible.", clip["id"],
                                evidence={"rms_dbfs": round(rms, 2)}))
    margins = {}
    backgrounds = {}
    for role in ("music", "effects"):
        source = audio_folder / ("music-ducked.wav" if role == "music" and (audio_folder / "music-ducked.wav").is_file()
                                 else f"{role}.wav")
        if not source.is_file():
            continue
        background = _pcm(ffmpeg, source)
        backgrounds[role] = background
        values = []
        for start in range(0, min(len(voice), len(background)) - 800, 800):
            speech = _rms(voice[start:start + 800])
            if speech > max(-35, policy["min_speech_rms_dbfs"]):
                values.append(speech - _rms(background[start:start + 800]))
        if values:
            values.sort()
            margin = values[len(values) // 4]
            margins[role] = round(margin, 2)
            if margin < policy["min_voice_over_background_db"]:
                issues.append(issue("masked_narration", "error", f"{role} is too loud during speech.", role,
                                    {"action": "lower_background", "target": role},
                                    {"voice_over_background_db": margins[role]}))
    if len(backgrounds) > 1:
        music, effects = backgrounds["music"], backgrounds["effects"]
        values = []
        for start in range(0, min(len(voice), len(music), len(effects)) - 800, 800):
            speech = _rms(voice[start:start + 800])
            if speech > max(-35, policy["min_speech_rms_dbfs"]):
                combined = [a + b for a, b in zip(music[start:start + 800], effects[start:start + 800])]
                values.append(speech - _rms(combined))
        if values:
            values.sort()
            margin = values[len(values) // 4]
            margins["combined"] = round(margin, 2)
            if margin < policy["min_voice_over_background_db"]:
                for role in backgrounds:
                    issues.append(issue("masked_narration_combined", "error", "Combined backgrounds mask the narration.",
                                        role, {"action": "lower_background", "target": role},
                                        {"voice_over_background_db": margins["combined"]}))
    return margins, issues


def inspect_render(root: Path, ffmpeg: str, ffprobe: str, video: Path, timeline: dict,
                   composition: Path, audio: Path, folder: Path, policy: dict) -> tuple[dict, list[dict], list[dict]]:
    folder.mkdir(parents=True, exist_ok=True)
    issues = []
    metrics = {}
    try:
        metrics["video"] = check_video(ffprobe, video, timeline)
        probe = subprocess.check_output([ffprobe, "-v", "error", "-show_entries",
                                        "stream=codec_type,start_time,duration,nb_frames", "-of", "json", str(video)])
        streams = json.loads(probe)["streams"]
        picture = next(s for s in streams if s["codec_type"] == "video")
        sound = next(s for s in streams if s["codec_type"] == "audio")
        delta = abs(float(picture["duration"]) - float(sound["duration"]))
        start_delta = abs(float(picture.get("start_time", 0)) - float(sound.get("start_time", 0)))
        metrics["av_duration_difference_seconds"] = delta
        metrics["av_start_difference_seconds"] = start_delta
        if delta > .12 or start_delta > .12:
            issues.append(issue("av_length", "error", "Audio and video stream timing differs.",
                                evidence={"duration_difference": delta, "start_difference": start_delta}))
    except (ValueError, KeyError, StopIteration, subprocess.SubprocessError) as error:
        issues.append(issue("video_format", "error", f"Video technical verification failed: {error}"))
    target = timeline.get("audio_settings", {}).get("loudness_lufs", -16)
    filters = (f"blackdetect=d={policy['black_min_seconds']}:pix_th=.04:pic_th=.98,"
               f"freezedetect=n=-55dB:d={policy['freeze_min_seconds']}")
    result = _run(ffmpeg, ["-xerror", "-i", str(video), "-vf", filters, "-af",
                           f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"])
    (folder / "ffmpeg-review.log").write_text(result.stderr, encoding="utf-8")
    if result.returncode:
        issues.append(issue("decode_error", "error", "Full audio/video decoding failed."))
    else:
        metrics["full_decode"] = True
        try:
            measured = json.loads(result.stderr[result.stderr.rfind("{"):result.stderr.rfind("}") + 1])
            loudness, peak = _finite(measured["input_i"]), _finite(measured["input_tp"])
            metrics["integrated_lufs"], metrics["true_peak_dbtp"] = loudness, peak
            metrics["target_lufs"] = target
            if loudness is None or abs(loudness - target) > policy["loudness_tolerance_lu"]:
                issues.append(issue("loudness", "error", "Integrated audio loudness is outside the configured tolerance.",
                                    evidence={"measured": loudness, "target": target}))
            if peak is not None and peak > policy["max_true_peak_dbtp"]:
                issues.append(issue("audio_peak", "error", "Encoded audio true peak exceeds the limit.",
                                    repair={"action": "limit_peak", "target": "audio"},
                                    evidence={"true_peak_dbtp": peak}))
        except (ValueError, KeyError):
            issues.append(issue("audio_measurement", "error", "Could not read loudness measurements."))
        for begin, end in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", result.stderr):
            issues.append(issue("black_frames", "error", "Detected a sustained near-black frame interval.",
                                evidence={"start": float(begin), "end": float(end)}))
        freeze_starts = re.findall(r"freeze_start:\s*([\d.]+)", result.stderr)
        freeze_ends = re.findall(r"freeze_end:\s*([\d.]+)", result.stderr)
        moving = [clip for clip in active_clips(timeline, "video")
                  if Path(clip["asset"]).suffix.lower() in VIDEO_TYPES and "freeze_at" not in clip.get("playback", {})]
        for index, begin in enumerate(freeze_starts):
            start = float(begin)
            end = float(freeze_ends[index]) if index < len(freeze_ends) else timeline["duration"]
            for clip in moving:
                overlap = min(end, clip["start"] + clip["duration"]) - max(start, clip["start"])
                if overlap >= policy["freeze_min_seconds"]:
                    issues.append(issue("unexpected_freeze", "warning", "Possible frozen interval overlaps a moving video clip.",
                                        clip["id"], evidence={"start": start, "end": end}))
    margins, audio_issues = _audio_balance(ffmpeg, audio, timeline, policy)
    metrics["voice_over_background_db"] = margins
    issues.extend(audio_issues)
    layout = _layout(root, composition, folder)
    metrics["layout_samples"] = layout["samples"]
    for message in layout["page_errors"]:
        issues.append(issue("browser_error", "error", message))
    clips = {clip["id"]: clip for track in timeline["tracks"] for clip in track["clips"]}
    for entry in layout["issues"]:
        clip = clips.get(entry["target"], {})
        action = {"scene": "fit_scene", "caption": "fit_caption", "text": "fit_overlay"}.get(clip.get("type"))
        severity = "warning" if entry["code"] == "small_text" else "error"
        repair = {"action": action, "target": entry["target"]} if action and entry["code"] in {"text_overflow", "caption_collision"} else None
        issues.append(issue(entry["code"], severity, entry["message"], entry["target"], repair, {"time": entry["time"]}))
    frames = []
    frame_folder = folder / "frames"
    frame_folder.mkdir(exist_ok=True)
    for scene in active_clips(timeline, "graphics"):
        nominal = scene["duration"] - (scene.get("transition_out") or {}).get("duration", 0)
        time = min(timeline["duration"] - 1 / timeline["fps"], scene["start"] + nominal * .65)
        frame = frame_folder / f"{scene['id']}.jpg"
        extracted = _run(ffmpeg, ["-loglevel", "error", "-y", "-ss", str(max(0, time)), "-i", str(video),
                                  "-frames:v", "1", "-vf", "scale=854:-2", "-q:v", "3", str(frame)])
        if extracted.returncode or not frame.is_file():
            issues.append(issue("preview_frame", "error", "Failed to extract a representative scene frame.", scene["id"]))
        else:
            frames.append({"scene_id": scene["id"], "time": time, "path": str(frame)})
    return metrics, issues, frames
