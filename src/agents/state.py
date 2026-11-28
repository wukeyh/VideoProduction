import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from src.materials.catalog import file_hash, write_json_atomic


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def job_lock(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise RuntimeError("This agent job is running in another process.") from error
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RuntimeError("This agent job is running in another process.") from error
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class JobState:
    def __init__(self, folder: Path, request: dict | None = None):
        self.folder = folder
        self.path = folder / "state.json"
        if request is not None:
            if self.path.exists():
                raise ValueError("This agent job already exists. Use --resume or a new name.")
            self.data = {"schema_version": 1, "request": request, "status": "running",
                         "revision": 0, "created_at": utc_now(), "stages": {}, "events": []}
            self.save()
        elif self.path.is_file():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            raise ValueError("Agent job does not exist.")

    def save(self):
        self.data["updated_at"] = utc_now()
        write_json_atomic(self.path, self.data)

    def event(self, stage: str, status: str, message: str = ""):
        self.data["events"].append({"time": utc_now(), "stage": stage, "status": status, "message": message})
        self.save()
        print(f"[{stage}] {status}" + (f" - {message}" if message else ""), flush=True)

    def set_status(self, status: str, **fields):
        if status == "running":
            self.data.pop("failure", None)
            self.data.pop("reason", None)
        self.data.update(status=status, **fields)
        self.event("job", status)

    def run_stage(self, name: str, action, outputs: list[Path], attempts: int):
        stages = self.data["stages"]
        record = stages.setdefault(name, {"status": "pending", "attempts": 0})
        if record["status"] == "complete":
            for artifact in record["artifacts"]:
                path = self.folder / artifact["path"]
                if not path.is_file() or file_hash(path) != artifact["sha256"]:
                    raise RuntimeError(f"Checkpoint changed or missing: {path}. Restore it or start a new job.")
            return
        for attempt in range(attempts):
            record.update(status="running", attempts=record["attempts"] + 1, started_at=utc_now())
            self.event(name, "running")
            try:
                action()
                artifacts = [{"path": str(path.relative_to(self.folder)), "sha256": file_hash(path)}
                             for path in (outputs() if callable(outputs) else outputs)]
            except Exception as error:
                record.update(status="failed", error=str(error))
                self.event(name, "failed", str(error))
                if attempt + 1 == attempts:
                    raise
            else:
                record.update(status="complete", artifacts=artifacts, finished_at=utc_now())
                record.pop("error", None)
                self.event(name, "complete")
                return
