import array
import math
import subprocess
from pathlib import Path

from src.editing.options import AUDIO_TYPES, number
from src.materials.catalog import read_sidecar, resolve_asset
from src.materials.search import lexical_score


def audio_duration(path: Path, ffprobe: str) -> float:
    result = subprocess.check_output([
        ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path),
    ], text=True)
    duration = float(result.strip())
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Invalid audio duration: {path.name}")
    return duration


def audio_asset(reference: str, script_dir: Path, root: Path) -> Path:
    path = resolve_asset(reference, script_dir, root)
    if path.suffix.lower() not in AUDIO_TYPES:
        raise ValueError(f"Unsupported audio format: {reference}")
    return path


def choose_audio(root: Path, script_dir: Path, category: str, query: str, allow_any=False) -> Path | None:
    candidates = []
    for folder in (script_dir / "assets" / category, root / "assets" / category):
        if folder.is_dir():
            candidates.extend(path.resolve() for path in folder.rglob("*") if path.is_file() and path.suffix.lower() in AUDIO_TYPES)
    ranked = []
    for path in sorted(set(candidates)):
        try:
            sidecar = read_sidecar(path)
        except (OSError, ValueError):
            sidecar = {}
        tags = [path.stem, *sidecar.get("tags", [])]
        text = " ".join([path.stem, sidecar.get("description", ""), *tags])
        ranked.append((lexical_score(query, text, tags), str(path), path))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return ranked[0][2] if ranked and (allow_any or ranked[0][0] >= .2) else None


def detect_beats(path: Path, ffmpeg: str, offset: float = 0) -> list[float]:
    rate, step = 8000, 160
    pcm = subprocess.check_output([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", str(offset), "-i", str(path),
        "-t", "180", "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-",
    ])
    samples = array.array("h")
    samples.frombytes(pcm)
    energies = [math.sqrt(sum(value * value for value in samples[index:index + step]) / step)
                for index in range(0, len(samples) - step, step)]
    if len(energies) < 5:
        return []
    novelty = [0.0] + [max(0.0, energies[index] - sum(energies[max(0, index - 4):index]) / min(index, 4))
                       for index in range(1, len(energies))]
    threshold = max(max(novelty) * .12, sorted(novelty)[int(len(novelty) * .85)] * 1.3, 20)
    beats = []
    for index in range(1, len(novelty) - 1):
        if novelty[index] >= threshold and novelty[index] >= novelty[index - 1] and novelty[index] > novelty[index + 1]:
            position = index * step / rate
            if not beats or position - beats[-1] >= .22:
                beats.append(round(position, 4))
    return beats


def prepare_audio_plan(storyboard: dict, editing: dict, script_dir: Path, root: Path,
                       ffmpeg: str, ffprobe: str) -> dict:
    config = editing["audio"]
    music = config["music"]
    if not isinstance(music, dict):
        raise ValueError("audio.music must be an object.")
    mode = "file" if music.get("asset") else music.get("mode", "off")
    if mode not in {"off", "auto", "file"}:
        raise ValueError("Unknown music mode.")
    selected = None
    if mode == "file":
        if not music.get("asset"):
            raise ValueError("File music mode requires an asset.")
        selected = audio_asset(music["asset"], script_dir, root)
    elif mode == "auto":
        brief = storyboard.get("brief", {})
        query = music.get("query") or " ".join([storyboard["title"], brief.get("tone", ""), brief.get("visual_style", "")])
        selected = choose_audio(root, script_dir, "music", query, allow_any=True)
    plan = {"config": config, "music": None, "beats": [], "music_period": 0}
    if selected:
        offset = music.get("source_start", 0)
        length = audio_duration(selected, ffprobe)
        if not number(offset, 0) or offset >= length:
            raise ValueError("Music source_start is outside the file.")
        plan["music"] = {**music, "source": str(selected), "source_start": offset, "source_duration": length}
        if config["beat_sync"]["enabled"]:
            plan["beats"] = detect_beats(selected, ffmpeg)
            plan["music_period"] = length
    duck = config["ducking"]
    if not all(number(duck.get(key), low, high) for key, low, high in (
        ("threshold", .000001, 1), ("ratio", 1, 20), ("attack_ms", .01, 2000), ("release_ms", .01, 9000),
    )):
        raise ValueError("Invalid ducking configuration.")
    if not number(config["beat_sync"].get("max_shift"), 0, 1):
        raise ValueError("Invalid beat-sync shift.")
    return plan


def nearest_beat(plan: dict, position: float, earliest: float) -> float | None:
    if not plan.get("beats"):
        return None
    tolerance = plan["config"]["beat_sync"]["max_shift"]
    period = plan.get("music_period", 0)
    loop = plan.get("music", {}).get("loop", True)
    cycle = math.floor(position / period) if period and loop else 0
    # The first cycle begins at the source offset and later cycles begin at zero.
    offset = (plan.get("music") or {}).get("source_start", 0)
    beats = [beat + index * period - offset for index in range(max(0, cycle - 1), cycle + 2 if loop else 1)
             for beat in plan["beats"] if beat + index * period >= offset]
    nearby = [beat for beat in beats if beat >= earliest and abs(beat - position) <= tolerance]
    return min(nearby, key=lambda beat: abs(beat - position)) if nearby else None


def _clip(clip_id: str, source: Path | str, start: float, duration: float, options: dict) -> dict:
    data = {
        "id": clip_id, "type": "audio", "source": str(source), "start": start, "duration": duration,
        "source_start": options.get("source_start", 0), "volume_db": options.get("volume_db", -10),
        "loop": options.get("loop", False), "fade_in": options.get("fade_in", 0), "fade_out": options.get("fade_out", 0),
    }
    if not all(number(data[name], low, high) for name, low, high in (
        ("start", 0, None), ("duration", .000001, None), ("source_start", 0, None),
        ("volume_db", -80, 24), ("fade_in", 0, duration), ("fade_out", 0, duration),
    )) or type(data["loop"]) is not bool:
        raise ValueError(f"Invalid audio clip: {clip_id}")
    return data


def build_audio_tracks(timeline: dict, plan: dict | None, script_dir: Path | None,
                       root: Path | None, ffprobe: str | None) -> list[dict]:
    duration = timeline["duration"]
    music, effects = [], []
    if plan and plan.get("music"):
        selected = plan["music"]
        options = {**selected, "fade_in": min(selected.get("fade_in", 0), duration),
                   "fade_out": min(selected.get("fade_out", 0), duration)}
        music.append(_clip("music-01", selected["source"], 0, duration, options))
    if plan and script_dir and root and ffprobe:
        config = plan["config"]
        requests = []
        for item in config.get("effects", []):
            if not isinstance(item, dict) or not number(item.get("start"), 0):
                raise ValueError("Global effects require a nonnegative start.")
            requests.append((item["start"], item))
        for scene in timeline["scenes"]:
            for item in scene.get("sound_effects", []):
                if not isinstance(item, dict) or not number(item.get("at", 0), 0, 1):
                    raise ValueError("Scene sound effects require at between 0 and 1.")
                requests.append((scene["start"] + item.get("at", 0) * scene["duration"], item))
            if config.get("auto_effects") and scene["transition"] in {"slide", "crossfade", "blur", "wipe", "push"}:
                requests.append((scene["start"], {"query": "whoosh swipe 转场 呼啸", "volume_db": -15}))
        for start, options in requests:
            source = audio_asset(options["asset"], script_dir, root) if options.get("asset") else choose_audio(
                root, script_dir, "sound_effects", options.get("query", ""),
            )
            if source is None:
                continue
            source_duration = audio_duration(source, ffprobe)
            length = min(options.get("duration", source_duration - options.get("source_start", 0)), duration - start)
            if length <= 0:
                continue
            effects.append(_clip(f"effect-{len(effects)+1:03}", source, start, length, options))
    return [
        {"id": "music", "kind": "audio", "role": "music", "clips": music},
        {"id": "effects", "kind": "audio", "role": "effects", "clips": effects},
    ]
