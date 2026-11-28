import hashlib
import json
import math
import re
import warnings
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

STOP_WORDS = {"视频", "图片", "素材", "展示", "画面", "项目", "介绍", "演示", "video", "image", "photo", "clip", "asset", "sample"}


def tokens(text: str) -> set[str]:
    terms = set()
    for part in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower()):
        if re.fullmatch(r"[\u3400-\u9fff]+", part) and len(part) > 1:
            terms.update(part[index:index + 2] for index in range(len(part) - 1))
        else:
            terms.add(part)
    return terms - STOP_WORDS


def lexical_score(query: str, text: str, tags: list[str]) -> float:
    query_terms, text_terms = tokens(query), tokens(text)
    if not query_terms:
        return 0.0
    matches = query_terms & text_terms
    score = 0.7 * len(matches) / len(query_terms) + 0.3 * len(matches) / max(1, min(len(text_terms), 8))
    normalized = query.lower()
    for tag in tags:
        tag_lower = tag.lower().strip()
        if tag_lower in STOP_WORDS or not tag_lower or not tokens(tag_lower):
            continue
        if re.search(r"[\u3400-\u9fff]", tag_lower):
            found = tag_lower in normalized
        else:
            found = re.search(r"(?<![a-z0-9])" + re.escape(tag_lower) + r"(?![a-z0-9])", normalized) is not None
        if found:
            score = max(score, 0.55 + min(0.35, 0.35 * len(matches) / len(query_terms)))
    return min(score, 1.0)


class EmbeddingClient:
    def __init__(self, settings, index):
        self.settings = settings
        self.index = index
        self.model_key = hashlib.sha256(f"{settings.base_url}|{settings.model}".encode()).hexdigest()
        self.disabled = False

    def _request(self, texts: list[str]) -> list[list[float]]:
        base = self.settings.base_url.rstrip("/")
        parsed = urlsplit(base)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Invalid embeddings API base URL.")
        endpoint = base if base.endswith("/embeddings") else base + "/embeddings"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        request = Request(endpoint, headers=headers, method="POST", data=json.dumps(
            {"model": self.settings.model, "input": texts}, ensure_ascii=False,
        ).encode("utf-8"))
        try:
            with urlopen(request, timeout=self.settings.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            raise RuntimeError(f"Embeddings API HTTP {error.code}") from error
        except (URLError, OSError) as error:
            raise RuntimeError("Embeddings API is unavailable.") from error
        rows = sorted(payload["data"], key=lambda row: row["index"])
        if [row["index"] for row in rows] != list(range(len(texts))):
            raise ValueError("Embeddings API response has incorrect indices.")
        vectors = []
        for row in rows:
            raw = row["embedding"]
            if not isinstance(raw, list) or not raw or not all(
                type(value) in (int, float) and math.isfinite(value) for value in raw
            ):
                raise ValueError("Embeddings API returned an invalid vector.")
            norm = math.sqrt(sum(value * value for value in raw))
            if not math.isfinite(norm) or not norm:
                raise ValueError("Embeddings API returned a zero or invalid vector.")
            vectors.append([value / norm for value in raw])
        if len({len(vector) for vector in vectors}) != 1:
            raise ValueError("Embeddings API returned inconsistent dimensions.")
        return vectors

    def vectors(self, texts: list[str]) -> dict[str, list[float]]:
        if self.disabled:
            return {}
        unique = list(dict.fromkeys(texts))
        values = {text: self.index.get_vector(self.model_key, text) for text in unique}
        missing = [text for text, vector in values.items() if vector is None]
        try:
            for start in range(0, len(missing), 32):
                batch = missing[start:start + 32]
                vectors = self._request(batch)
                self.index.put_vectors(self.model_key, batch, vectors)
                values.update(zip(batch, vectors, strict=True))
        except (RuntimeError, ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
            self.disabled = True
            warnings.warn(f"Semantic search unavailable; using local text matching. {error}", RuntimeWarning)
            return {}
        return values


def _candidate_text(record: dict, shot: dict | None) -> tuple[str, list[str]]:
    if shot is not None and shot.get("thumbnail"):
        tags = [*record.get("manual_tags", []), *record.get("filename_tags", []), *shot.get("tags", [])]
        description = " ".join([record.get("manual_description", ""), shot.get("description", "")])
    else:
        tags = record.get("tags", [])
        description = record.get("description", "")
    text = " ".join([record.get("title", ""), description, *tags])
    return text.strip()[:1800], tags


def rank_assets(query: str, records: list[dict], *, limit: int = 10, kind: str | None = None,
                orientation: str | None = None, preferred_orientation: str | None = None,
                seconds: float = 0, used: set[str] | None = None, usage: dict[str, int] | None = None,
                embedding: EmbeddingClient | None = None) -> list[dict]:
    query = query.strip()[:1800]
    used, usage = used or set(), usage or {}
    candidates = []
    for record in records:
        if kind and kind != record["kind"] or orientation and orientation != record["orientation"]:
            continue
        for shot in record.get("shots", []) or [None]:
            text, tags = _candidate_text(record, shot)
            candidates.append((record, shot, text, tags))
    vectors = embedding.vectors([query, *[item[2] for item in candidates]]) if embedding and query and candidates else {}
    query_vector = vectors.get(query)
    ranked = []
    for record, shot, text, tags in candidates:
        lexical = lexical_score(query, text, tags)
        semantic = None
        vector = vectors.get(text)
        if query_vector and vector and len(query_vector) == len(vector):
            semantic = max(0.0, min(1.0, sum(a * b for a, b in zip(query_vector, vector, strict=True))))
        score = max(lexical, 0.35 * lexical + 0.65 * semantic) if semantic is not None else lexical
        if shot is not None and not shot.get("thumbnail"):
            score *= 0.8
        clip_duration = shot["end"] - shot["start"] if shot else record["duration"]
        duration_fit = min(clip_duration / seconds, 1.0) if seconds > 0 and record["kind"] == "video" else 1.0
        adjusted = score + 0.025 * duration_fit
        if preferred_orientation == record["orientation"]:
            adjusted += 0.025
        if record["sha256"] in used:
            adjusted -= 0.15
        ranked.append({
            "record": record, "range": {"start": shot["start"], "end": shot["end"]} if shot else None,
            "shot_index": shot["index"] if shot else None,
            "shot_description": shot.get("description", "") if shot else "",
            "shot_tags": shot.get("tags", []) if shot else [],
            "thumbnail": shot.get("thumbnail") or record["thumbnail"] if shot else record["thumbnail"],
            "score": round(score, 4), "lexical": round(lexical, 4),
            "semantic": round(semantic, 4) if semantic is not None else None,
            "_rank": adjusted, "duration_fit": duration_fit,
        })
    ranked.sort(key=lambda hit: (
        -hit["_rank"], usage.get(hit["record"]["id"], 0), hit["record"]["reference"],
        hit["shot_index"] if hit["shot_index"] is not None else -1,
    ))
    found, seen = [], set()
    for hit in ranked:
        digest = hit["record"]["sha256"]
        if digest in seen:
            continue
        seen.add(digest)
        hit.pop("_rank")
        found.append(hit)
        if len(found) == limit:
            break
    return found


def public_hit(hit: dict) -> dict:
    record = hit["record"]
    return {
        "reference": record["reference"], "asset_id": record["id"], "kind": record["kind"],
        "title": record["title"], "description": record["description"], "tags": record["tags"],
        "orientation": record["orientation"], "duration": record["duration"],
        "range": hit["range"], "shot_index": hit["shot_index"], "thumbnail": hit["thumbnail"],
        "shot_description": hit["shot_description"], "shot_tags": hit["shot_tags"],
        "score": hit["score"], "lexical": hit["lexical"], "semantic": hit["semantic"],
        "source": record["source"],
    }
