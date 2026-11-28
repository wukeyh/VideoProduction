import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from src.planning.storyboard import IMAGE_TYPES, MEDIA_TYPES


@dataclass(frozen=True)
class AssetCandidate:
    path: Path
    reference: str

    @property
    def kind(self) -> str:
        return "image" if self.path.suffix.lower() in IMAGE_TYPES else "video"

    @property
    def id(self) -> str:
        normalized = os.path.normcase(str(self.path.resolve()))
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def resolve_asset(reference: str, script_dir: Path, root: Path) -> Path:
    path = Path(reference)
    for candidate in (script_dir / path, root / "assets" / path, root / path):
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(f"Media asset not found: {reference}")


def discover_assets(root: Path, script_dir: Path | None = None) -> list[AssetCandidate]:
    found = {}
    if script_dir is not None:
        script_dir = script_dir.resolve()
        files = list(script_dir.glob("*"))
        if (script_dir / "assets").is_dir() and (script_dir / "assets").resolve() != (root / "assets").resolve():
            files.extend((script_dir / "assets").rglob("*"))
        for path in sorted(files):
            if path.is_file() and path.suffix.lower() in MEDIA_TYPES:
                reference = path.relative_to(script_dir).as_posix()
                found[reference] = AssetCandidate(path.resolve(), reference)
    shared = root / "assets"
    if shared.is_dir():
        for path in sorted(shared.rglob("*")):
            if path.is_file() and path.suffix.lower() in MEDIA_TYPES:
                reference = path.relative_to(shared).as_posix()
                actual = resolve_asset(reference, script_dir, root) if script_dir is not None else path.resolve()
                found.setdefault(reference, AssetCandidate(actual, reference))
    return list(found.values())


def sidecar_path(path: Path) -> Path:
    return path.with_name(path.name + ".asset.json")


def read_sidecar(path: Path) -> dict:
    sidecar = sidecar_path(path)
    if not sidecar.is_file():
        return {}
    data = json.loads(sidecar.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Asset sidecar must be an object: {sidecar.name}")
    for key in ("title", "description"):
        if key in data and not isinstance(data[key], str):
            raise ValueError(f"Asset sidecar {key} must be text: {sidecar.name}")
    if "tags" in data and (
        not isinstance(data["tags"], list) or not all(isinstance(tag, str) and tag.strip() for tag in data["tags"])
    ):
        raise ValueError(f"Asset sidecar tags must be nonempty strings: {sidecar.name}")
    if "source" in data and not isinstance(data["source"], dict):
        raise ValueError(f"Asset sidecar source must be an object: {sidecar.name}")
    return data


def write_json_atomic(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as temporary:
        temp_path = Path(temporary.name)
        json.dump(data, temporary, ensure_ascii=False, indent=2)
        temporary.write("\n")
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def file_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()
