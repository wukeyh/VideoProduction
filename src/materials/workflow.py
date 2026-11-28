import warnings
from pathlib import Path

from src.materials.catalog import AssetCandidate, discover_assets, resolve_asset, write_json_atomic
from src.materials.index import AssetIndex
from src.materials.search import EmbeddingClient, rank_assets
from src.materials.settings import MaterialSettings
from src.materials.stock import Pexels, StockError, PEXELS_SITE
from src.materials.vision import create_vision
from src.planning.storyboard import scene_asset_references, scene_asset_ranges, validate_storyboard
from src.rendering.render import find_tools


def scene_query(scene: dict) -> str:
    return scene.get("asset_query") or " ".join(scene.get("asset_keywords", [])) or f'{scene["title"]} {scene["narration"]}'


def _orientation(width: int, height: int) -> str:
    return "square" if width == height else "landscape" if width > height else "portrait"


class MaterialSession:
    def __init__(self, root: Path, script_dir: Path | None = None, vision: str | None = None,
                 stock: str | None = None, force: bool = False):
        self.root = root.resolve()
        self.script_dir = script_dir.resolve() if script_dir else None
        self.settings = MaterialSettings.load(root)
        self.vision = create_vision(root, self.settings, vision)
        provider = stock if stock is not None else self.settings.stock_provider
        self.stock = Pexels(max_megabytes=self.settings.max_file_megabytes) if provider == "pexels" else None
        self.index = AssetIndex(root)
        self.records = []
        self.tools = None
        self.downloads = 0
        try:
            self.embedding = EmbeddingClient(self.settings.embedding, self.index) if self.settings.embedding.configured else None
            candidates = discover_assets(root, self.script_dir)
            self.summary = self.refresh(candidates, force=force)
        except BaseException:
            self.index.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.index.close()

    def refresh(self, candidates: list[AssetCandidate], force: bool = False) -> dict:
        if candidates and self.tools is None:
            self.tools = find_tools(self.root)
        ffmpeg, ffprobe = self.tools or ("", "")
        records, summary = self.index.refresh(candidates, self.settings, self.vision, ffmpeg, ffprobe, force)
        replaced = {candidate.reference for candidate in candidates}
        self.records = [record for record in self.records if record["reference"] not in replaced] + records
        return summary

    def record_for(self, reference: str) -> dict:
        for record in self.records:
            if record["reference"] == reference:
                return record
        path = resolve_asset(reference, self.script_dir or self.root / "assets", self.root)
        candidate = AssetCandidate(path, reference)
        summary = self.refresh([candidate])
        if summary["errors"]:
            raise ValueError(f"Could not index {reference}: {summary['errors'][0]['error']}")
        return next(record for record in self.records if record["reference"] == reference)

    def search(self, query: str, **options) -> list[dict]:
        return rank_assets(query, self.records, embedding=self.embedding, usage=self.index.usage_counts(), **options)

    def director_catalog(self, text: str) -> list[dict]:
        # Choose relevant records before sending a limited catalog to the director.
        ranked = rank_assets(text, self.records, limit=self.settings.max_catalog)
        return [{
            "path": hit["record"]["reference"], "kind": hit["record"]["kind"],
            "title": hit["record"]["title"], "description": hit["record"]["description"][:240],
            "tags": hit["record"]["tags"][:20], "orientation": hit["record"]["orientation"],
            "duration": round(hit["record"]["duration"], 2),
            "shot_count": len(hit["record"]["shots"]),
            "shots": [{"start": shot["start"], "end": shot["end"], "description": shot["description"][:120],
                       "tags": shot["tags"][:8]} for shot in hit["record"]["shots"] if shot.get("description")][:4],
        } for hit in ranked]

    def _stock_hit(self, query: str, kind: str | None, orientation: str, used: set[str]) -> dict | None:
        if not self.stock or self.downloads >= self.settings.max_downloads or not query.strip():
            return None
        print(f"      Stock search provided by Pexels: {PEXELS_SITE}", flush=True)
        try:
            items = self.stock.search(query[:180], kind or "video", orientation, limit=5)
            if not items:
                return None
            item = items[0]
            path = self.stock.download(self.root, item["id"], item["kind"], [query[:180]])
            self.downloads += 1
            reference = path.relative_to(self.root / "assets").as_posix()
            record = self.record_for(reference)
            hits = rank_assets(query, [record], limit=1, preferred_orientation=orientation, used=used)
            return hits[0] if hits else None
        except (StockError, ValueError, KeyError, OSError) as error:
            warnings.warn(f"Pexels material unavailable: {error}", RuntimeWarning)
            return None

    def resolve(self, storyboard: dict, width: int, height: int, automatic: bool) -> tuple[dict, dict]:
        orientation = _orientation(width, height)
        used = set()
        selections, unmatched, scenes = [], [], []
        for original in storyboard["scenes"]:
            scene = dict(original)
            query = scene_query(scene)
            layout = scene["layout"]
            refs = scene_asset_references(scene)
            selected = None
            requested = bool(scene.get("asset_query"))
            eligible = layout in {"media", "statement", "product"} and (
                requested or automatic and (layout != "statement" or bool(query.strip()))
            )
            seconds = max(1.0, len(scene["narration"]) / 4.0)
            kind = scene.get("asset_kind")
            kind = None if kind in (None, "any") else kind

            if not refs and eligible:
                hits = self.search(query, limit=5, kind=kind, preferred_orientation=orientation, seconds=seconds, used=used)
                selected = next((hit for hit in hits if hit["score"] >= self.settings.min_match_score), None)
                if selected is None and (requested or layout in {"media", "product"}):
                    selected = self._stock_hit(query, kind, orientation, used)
                if selected is not None:
                    scene["asset"] = selected["record"]["reference"]
                    if layout != "product":
                        scene["layout"] = "media"
                    if selected["range"]:
                        scene["asset_range"] = selected["range"]
                    if selected["record"]["kind"] == "image" and scene.get("motion", "none") == "none" and automatic:
                        scene["motion"] = "zoom_in"
                    refs = scene_asset_references(scene)
                elif requested or layout == "media":
                    unmatched.append({"scene": scene["id"], "query": query, "reason": "No relevant indexed material."})
                    if layout == "media":
                        if not automatic:
                            raise ValueError(f'{scene["id"]}: no material matched "{query}".')
                        scene["layout"] = "statement"

            ranges = scene_asset_ranges(scene)
            for index, (reference, source_range) in enumerate(zip(refs, ranges, strict=True), 1):
                record = selected["record"] if selected and selected["record"]["reference"] == reference else self.record_for(reference)
                hit = selected if selected and selected["record"]["reference"] == reference else None
                if automatic and source_range is None and record["kind"] == "video":
                    hits = rank_assets(query, [record], limit=1, seconds=seconds, embedding=self.embedding)
                    if hits:
                        hit = hits[0]
                        source_range = hit["range"]
                if source_range and source_range["end"] > record["duration"] + 0.05:
                    raise ValueError(f'{scene["id"]}: range exceeds the duration of {reference}.')
                if source_range:
                    ranges[index - 1] = source_range
                used.add(record["sha256"])
                selections.append({
                    "scene": scene["id"], "slot": index, "asset_id": record["id"], "reference": reference,
                    "kind": record["kind"], "range": source_range, "duration": record["duration"],
                    "reason": "matched" if selected else "specified",
                    "score": hit["score"] if hit else None, "semantic": hit["semantic"] if hit else None,
                    "source": record["source"],
                })
            if refs and any(ranges):
                if scene["layout"] in {"split", "pip"}:
                    scene["asset_ranges"] = ranges
                else:
                    scene["asset_range"] = ranges[0]
            scenes.append(scene)

        result = validate_storyboard({**storyboard, "scenes": scenes})
        manifest = {"mode": "auto", "selections": selections, "unmatched": unmatched}
        return result, manifest

    def finish(self, name: str, output: Path, manifest: dict) -> None:
        entries = manifest["selections"]
        if entries:
            manifest["run_id"] = self.index.record_usage(name, output / "video.mp4", entries)
        write_json_atomic(output / "materials.json", manifest)
        write_credits(output, entries)


def write_credits(output: Path, entries: list[dict]) -> None:
    credits = []
    uses_pexels = False
    for entry in entries:
        source = entry.get("source", {})
        if source.get("provider") == "pexels":
            uses_pexels = True
        if not source.get("url") and source.get("provider") != "pexels":
            continue
        label = source.get("credit") or f'{entry.get("reference", "Media")} — {source.get("author") or source.get("provider", "Source")}'
        line = f'{label} — {source.get("url", PEXELS_SITE)}'
        if source.get("license_url"):
            line += f' | License: {source["license_url"]}'
        if line not in credits:
            credits.append(line)
    target = output / "credits.txt"
    if credits:
        heading = f"Media provided by Pexels: {PEXELS_SITE}\n\n" if uses_pexels else "Media sources\n\n"
        target.write_text(heading + "\n".join(credits) + "\n", encoding="utf-8")
    else:
        target.unlink(missing_ok=True)