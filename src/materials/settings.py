import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from src.planning.llm import LLMSettings


def _service(config: dict, prefix: str) -> LLMSettings:
    if not isinstance(config, dict):
        raise ValueError(f"{prefix} configuration must be a JSON object.")
    base_url = os.environ.get(prefix + "_BASE_URL", config.get("base_url", ""))
    model = os.environ.get(prefix + "_MODEL", config.get("model", ""))
    if not isinstance(base_url, str) or not isinstance(model, str):
        raise ValueError(f"{prefix} base_url and model must be strings.")
    return LLMSettings(
        base_url=base_url.strip(),
        model=model.strip(),
        api_key=os.environ.get(prefix + "_API_KEY", "").strip(),
        timeout_seconds=config.get("timeout_seconds", 90),
        json_mode=config.get("json_mode", True),
    )


@dataclass(frozen=True)
class MaterialSettings:
    vision_backend: str = "auto"
    scene_threshold: float = 0.3
    min_shot_seconds: float = 0.75
    max_thumbnails: int = 12
    min_match_score: float = 0.25
    max_catalog: int = 200
    vision_api: LLMSettings = field(default_factory=lambda: LLMSettings("", ""))
    embedding: LLMSettings = field(default_factory=lambda: LLMSettings("", ""))
    stock_provider: str = "off"
    max_downloads: int = 3
    max_file_megabytes: int = 150

    @classmethod
    def load(cls, root: Path) -> "MaterialSettings":
        path = root / "config" / "materials.json"
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        if not isinstance(data, dict):
            raise ValueError("materials.json must contain a JSON object.")
        stock = data.get("stock", {})
        if not isinstance(stock, dict):
            raise ValueError("stock must be a JSON object.")
        settings = cls(
            vision_backend=data.get("vision_backend", "auto"),
            scene_threshold=data.get("scene_threshold", 0.3),
            min_shot_seconds=data.get("min_shot_seconds", 0.75),
            max_thumbnails=data.get("max_thumbnails", 12),
            min_match_score=data.get("min_match_score", 0.25),
            max_catalog=data.get("max_catalog", 200),
            vision_api=_service(data.get("vision_api", {}), "VIDEO_ASSET_VISION"),
            embedding=_service(data.get("embedding", {}), "VIDEO_ASSET_EMBEDDING"),
            stock_provider=stock.get("provider", "off"),
            max_downloads=stock.get("max_downloads", 3),
            max_file_megabytes=stock.get("max_file_megabytes", 150),
        )
        if settings.vision_backend not in {"auto", "metadata", "local", "api"}:
            raise ValueError("Unknown materials vision_backend.")
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (settings.scene_threshold, settings.min_shot_seconds, settings.min_match_score)):
            raise ValueError("Material matching and scene thresholds must be numeric.")
        if not 0 < settings.scene_threshold < 1 or settings.min_shot_seconds <= 0:
            raise ValueError("Invalid scene detection settings.")
        if not 0 < settings.min_match_score <= 1:
            raise ValueError("min_match_score must be between 0 and 1.")
        for name in ("max_thumbnails", "max_catalog", "max_downloads", "max_file_megabytes"):
            if type(getattr(settings, name)) is not int or getattr(settings, name) < 1:
                raise ValueError(f"{name} must be a positive integer.")
        if settings.stock_provider not in {"off", "pexels"}:
            raise ValueError("Unknown stock provider.")
        return settings
