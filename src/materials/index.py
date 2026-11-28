import hashlib
import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from src.materials.analysis import analyze_asset, merge_annotations
from src.materials.catalog import AssetCandidate, file_hash, read_sidecar, sidecar_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY, path TEXT NOT NULL, size INTEGER NOT NULL, mtime INTEGER NOT NULL,
    sidecar TEXT NOT NULL, analysis_key TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, project TEXT NOT NULL, scene TEXT NOT NULL,
    slot INTEGER NOT NULL, asset_id TEXT NOT NULL, reference TEXT NOT NULL,
    source_start REAL, source_end REAL, output TEXT NOT NULL, used_at TEXT NOT NULL,
    source TEXT NOT NULL, UNIQUE(run_id, scene, slot)
);
CREATE INDEX IF NOT EXISTS usage_asset ON usage(asset_id);
CREATE TABLE IF NOT EXISTS embeddings (
    model_key TEXT NOT NULL, text_hash TEXT NOT NULL, vector TEXT NOT NULL,
    PRIMARY KEY(model_key, text_hash)
);
"""


class AssetIndex:
    def __init__(self, root: Path):
        self.cache = root / "cache" / "materials"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.cache / "index.sqlite3", timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(SCHEMA)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        self.connection.close()

    def _row(self, asset_id: str):
        return self.connection.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()

    def get(self, candidate: AssetCandidate) -> dict | None:
        row = self._row(candidate.id)
        return {**json.loads(row["data"]), "reference": candidate.reference} if row else None

    def _save(self, candidate: AssetCandidate, stat, sidecar_signature: str, key: str, data: dict) -> None:
        with self.connection:
            self.connection.execute(
                """INSERT INTO assets(id,path,size,mtime,sidecar,analysis_key,data) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET path=excluded.path,size=excluded.size,mtime=excluded.mtime,
                sidecar=excluded.sidecar,analysis_key=excluded.analysis_key,data=excluded.data""",
                (candidate.id, str(candidate.path), stat.st_size, stat.st_mtime_ns, sidecar_signature,
                 key, json.dumps(data, ensure_ascii=False)),
            )

    def refresh(self, candidates: list[AssetCandidate], settings, vision, ffmpeg: str, ffprobe: str,
                force: bool = False) -> tuple[list[dict], dict]:
        key = json.dumps({
            "version": 2, "threshold": settings.scene_threshold, "min": settings.min_shot_seconds,
            "thumbnails": settings.max_thumbnails, "vision": vision.key,
        }, sort_keys=True)
        records = []
        summary = {"updated": 0, "unchanged": 0, "errors": [], "warnings": [], "removed": 0}
        for candidate in candidates:
            try:
                stat = candidate.path.stat()
                sidecar = sidecar_path(candidate.path)
                sidecar_signature = file_hash(sidecar) if sidecar.is_file() else ""
                row = self._row(candidate.id)
                cached = None
                if row and not force and (row["size"], row["mtime"], row["analysis_key"]) == (
                    stat.st_size, stat.st_mtime_ns, key
                ):
                    data = json.loads(row["data"])
                    thumbs = [data["thumbnail"], *(shot["thumbnail"] for shot in data["shots"])]
                    if data["thumbnail"] and all(not path or Path(path).is_file() for path in thumbs):
                        cached = data
                changed = cached is None or row["sidecar"] != sidecar_signature
                if cached is None:
                    digest = file_hash(candidate.path)
                    data = analyze_asset(candidate, read_sidecar(candidate.path), digest, self.cache,
                                         settings, vision, ffmpeg, ffprobe)
                elif changed:
                    data = merge_annotations(cached, read_sidecar(candidate.path))
                else:
                    data = cached
                if changed:
                    final_stat = candidate.path.stat()
                    final_sidecar = file_hash(sidecar) if sidecar.is_file() else ""
                    if (final_stat.st_size, final_stat.st_mtime_ns, final_sidecar) != (
                        stat.st_size, stat.st_mtime_ns, sidecar_signature
                    ):
                        raise ValueError("Asset changed during scanning; retry the scan.")
                    self._save(candidate, stat, sidecar_signature, key, data)
                records.append({**data, "reference": candidate.reference})
                summary["updated" if changed else "unchanged"] += 1
                summary["warnings"].extend({"reference": candidate.reference, "warning": warning}
                                           for warning in data.get("warnings", []))
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                summary["errors"].append({"reference": candidate.reference, "error": str(error)})
        missing = [row["id"] for row in self.connection.execute("SELECT id,path FROM assets")
                   if not Path(row["path"]).is_file()]
        if missing:
            with self.connection:
                self.connection.executemany("DELETE FROM assets WHERE id=?", [(asset_id,) for asset_id in missing])
            summary["removed"] = len(missing)
        return records, summary

    def usage_counts(self) -> dict[str, int]:
        return {row["asset_id"]: row["count"] for row in self.connection.execute(
            "SELECT asset_id,COUNT(*) AS count FROM usage GROUP BY asset_id"
        )}

    def record_usage(self, project: str, output: Path, entries: list[dict]) -> str:
        run_id = uuid4().hex
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connection:
            self.connection.executemany(
                """INSERT INTO usage(run_id,project,scene,slot,asset_id,reference,source_start,source_end,output,used_at,source)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (run_id, project, entry["scene"], entry["slot"], entry["asset_id"], entry["reference"],
                     (entry.get("range") or {}).get("start"), (entry.get("range") or {}).get("end"),
                     str(output), timestamp, json.dumps(entry.get("source", {}), ensure_ascii=False))
                    for entry in entries
                ],
            )
        return run_id

    def history(self, project: str | None, limit: int = 100) -> list[dict]:
        query = "SELECT * FROM usage"
        parameters = []
        if project:
            query += " WHERE project=?"
            parameters.append(project)
        query += " ORDER BY id DESC LIMIT ?"
        parameters.append(limit)
        return [{**dict(row), "source": json.loads(row["source"])} for row in self.connection.execute(query, parameters)]

    @staticmethod
    def text_hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get_vector(self, model_key: str, text: str) -> list[float] | None:
        row = self.connection.execute(
            "SELECT vector FROM embeddings WHERE model_key=? AND text_hash=?",
            (model_key, self.text_hash(text)),
        ).fetchone()
        return json.loads(row["vector"]) if row else None

    def put_vectors(self, model_key: str, texts: list[str], vectors: list[list[float]]) -> None:
        with self.connection:
            self.connection.executemany(
                "INSERT OR REPLACE INTO embeddings(model_key,text_hash,vector) VALUES(?,?,?)",
                [(model_key, self.text_hash(text), json.dumps(vector)) for text, vector in zip(texts, vectors, strict=True)],
            )
