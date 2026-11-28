import json
import os
from pathlib import Path

from src.editing.options import number
from src.planning.llm import LLMSettings


def load_agent_config(root: Path) -> dict:
    config = json.loads((root / "config" / "agent.json").read_text(encoding="utf-8-sig"))
    for key, minimum, maximum in (("max_revisions", 0, 10), ("stage_attempts", 1, 5)):
        if type(config.get(key)) is not int or not minimum <= config[key] <= maximum:
            raise ValueError(f"Invalid agent setting: {key}.")
    quality = config["quality"]
    limits = {
        "loudness_tolerance_lu": (.1, 12), "max_true_peak_dbtp": (-9, 0),
        "min_speech_rms_dbfs": (-80, -10), "min_voice_over_background_db": (0, 30),
        "caption_max_units_per_second": (1, 50), "black_min_seconds": (.05, 10),
        "freeze_min_seconds": (.1, 30), "min_asset_short_side": (1, 4096),
        "min_scene_seconds": (.1, 60), "max_scene_seconds": (1, 600),
    }
    if any(not number(quality.get(key), *bounds) for key, bounds in limits.items()):
        raise ValueError("Invalid quality thresholds in config/agent.json.")
    if type(quality.get("warnings_are_errors")) is not bool:
        raise ValueError("warnings_are_errors must be a boolean.")
    if quality["min_scene_seconds"] > quality["max_scene_seconds"]:
        raise ValueError("Scene duration thresholds are inconsistent.")
    speech = config["speech_review"]
    if type(speech.get("enabled")) is not bool or not isinstance(speech.get("model"), str) or not speech["model"] or not number(speech.get("min_character_agreement"), 0, 1):
        raise ValueError("Invalid speech review configuration.")
    review = config["review"]
    if review.get("mode") not in {"auto", "rules", "model"} or type(review.get("vision")) is not bool:
        raise ValueError("Invalid review configuration.")
    if any(not isinstance(review.get(key), str) for key in ("base_url", "model")):
        raise ValueError("Review base_url and model must be strings.")
    return config


def review_settings(config: dict) -> LLMSettings:
    review = config["review"]
    return LLMSettings(
        base_url=os.environ.get("VIDEO_REVIEW_BASE_URL", review["base_url"]).strip(),
        model=os.environ.get("VIDEO_REVIEW_MODEL", review["model"]).strip(),
        api_key=os.environ.get("VIDEO_REVIEW_API_KEY", "").strip(),
        timeout_seconds=review.get("timeout_seconds", 90),
        json_mode=review.get("json_mode", True),
    )
