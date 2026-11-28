import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from src.materials.catalog import sidecar_path, write_json_atomic

PEXELS_API = "https://api.pexels.com/v1"
PEXELS_SITE = "https://www.pexels.com/"
PEXELS_LICENSE = PEXELS_SITE + "license/"


class StockError(RuntimeError):
    pass


class Pexels:
    def __init__(self, api_key: str | None = None, max_megabytes: int = 150):
        self.api_key = api_key or os.environ.get("VIDEO_PEXELS_API_KEY") or os.environ.get("PEXELS_API_KEY")
        self.max_bytes = max_megabytes * 1024 * 1024
        if not self.api_key:
            raise StockError("Configure VIDEO_PEXELS_API_KEY to use Pexels.")

    def _get(self, path: str, parameters: dict | None = None) -> dict:
        url = PEXELS_API + path
        if parameters:
            url += "?" + urlencode(parameters)
        request = Request(url, headers={"Authorization": self.api_key, "Accept": "application/json"})
        try:
            with urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            raise StockError(f"Pexels API returned HTTP {error.code}.") from error
        except (URLError, OSError) as error:
            raise StockError("Could not reach the Pexels API.") from error

    @staticmethod
    def _item(data: dict, kind: str) -> dict:
        author = data.get("photographer", "") if kind == "image" else data.get("user", {}).get("name", "")
        url = data["url"]
        title = data.get("alt") or url.rstrip("/").split("/")[-1].replace("-", " ")
        return {
            "id": int(data["id"]), "kind": kind, "title": title,
            "width": int(data["width"]), "height": int(data["height"]), "duration": data.get("duration", 0),
            "url": url, "author": author, "provider": "pexels", "license_url": PEXELS_LICENSE,
            "credit": f"{'Photo' if kind == 'image' else 'Video'} by {author or 'Pexels contributor'} on Pexels",
        }

    def search(self, query: str, kind: str = "video", orientation: str | None = None, limit: int = 5) -> list[dict]:
        if not query.strip() or kind not in {"image", "video"} or not 1 <= limit <= 80:
            raise ValueError("Invalid Pexels search parameters.")
        parameters = {"query": query, "per_page": limit}
        if orientation:
            parameters["orientation"] = orientation
        if any("\u3400" <= char <= "\u9fff" for char in query):
            parameters["locale"] = "zh-CN"
        data = self._get("/search" if kind == "image" else "/videos/search", parameters)
        return [self._item(item, kind) for item in data.get("photos" if kind == "image" else "videos", [])]

    def _download_url(self, detail: dict, kind: str) -> str:
        if kind == "image":
            return detail["src"].get("large2x") or detail["src"]["large"]
        candidates = [
            item for item in detail.get("video_files", [])
            if item.get("link") and item.get("file_type") == "video/mp4" and item.get("width") and item.get("height")
        ]
        if not candidates:
            raise StockError("Pexels video has no usable MP4 rendition.")
        medium = [item for item in candidates if max(item["width"], item["height"]) <= 1920]
        selected = max(medium, key=lambda item: item["width"] * item["height"]) if medium else min(
            candidates, key=lambda item: item["width"] * item["height"]
        )
        return selected["link"]

    def download(self, root: Path, asset_id: int, kind: str, tags: list[str] | None = None) -> Path:
        if type(asset_id) is not int or asset_id <= 0 or kind not in {"image", "video"}:
            raise ValueError("Invalid Pexels asset id or kind.")
        folder = root / "assets" / ("images" if kind == "image" else "videos") / "pexels"
        target = folder / f"pexels-{asset_id}{'.jpg' if kind == 'image' else '.mp4'}"
        if target.is_file() and sidecar_path(target).is_file():
            return target
        detail = self._get(f"/photos/{asset_id}" if kind == "image" else f"/videos/videos/{asset_id}")
        item = self._item(detail, kind)
        url = self._download_url(detail, kind)
        if urlsplit(url).scheme != "https":
            raise StockError("Pexels media URL must use HTTPS.")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".download", delete=False) as temporary:
            temporary_path = Path(temporary.name)
        try:
            # Provider credentials are sent only to the Pexels API, not to CDN URLs.
            with urlopen(Request(url, headers={"User-Agent": "VideoProduction/1.0"}), timeout=60) as response:
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                expected_type = "image/" if kind == "image" else "video/"
                if content_type and content_type != "application/octet-stream" and not content_type.startswith(expected_type):
                    raise StockError("Pexels returned an unexpected media content type.")
                if response.headers.get("Content-Length") and int(response.headers["Content-Length"]) > self.max_bytes:
                    raise StockError("Stock file exceeds configured size limit.")
                total = 0
                with temporary_path.open("wb") as output:
                    while block := response.read(1024 * 1024):
                        total += len(block)
                        if total > self.max_bytes:
                            raise StockError("Stock file exceeds configured size limit.")
                        output.write(block)
            if total == 0:
                raise StockError("Pexels returned an empty media file.")
            temporary_path.replace(target)
        except (URLError, OSError) as error:
            raise StockError("Stock media download failed.") from error
        finally:
            temporary_path.unlink(missing_ok=True)
        source = {**item, "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "provider_url": PEXELS_SITE}
        write_json_atomic(sidecar_path(target), {
            "title": item["title"], "description": item["title"], "tags": tags or [], "source": source,
        })
        return target
