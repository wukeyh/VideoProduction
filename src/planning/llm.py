import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class DirectorError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMSettings:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout_seconds: int = 120
    max_attempts: int = 2
    json_mode: bool = True

    @classmethod
    def from_file(cls, path: Path) -> "LLMSettings":
        config = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        if not isinstance(config, dict):
            raise DirectorError("Director configuration must be a JSON object.")
        base_url = os.environ.get("VIDEO_LLM_BASE_URL", config.get("base_url", ""))
        model = os.environ.get("VIDEO_LLM_MODEL", config.get("model", ""))
        if not isinstance(base_url, str) or not isinstance(model, str):
            raise DirectorError("Director base_url and model must be strings.")
        return cls(
            base_url=base_url.strip(),
            model=model.strip(),
            api_key=os.environ.get("VIDEO_LLM_API_KEY", "").strip(),
            timeout_seconds=config.get("timeout_seconds", 120),
            max_attempts=config.get("max_attempts", 2),
            json_mode=config.get("json_mode", True),
        )

    @property
    def configured(self) -> bool:
        if bool(self.base_url) != bool(self.model):
            raise DirectorError("Configure both VIDEO_LLM_BASE_URL and VIDEO_LLM_MODEL.")
        return bool(self.base_url and self.model)

    def endpoint(self) -> str:
        if not self.configured:
            raise DirectorError("Set VIDEO_LLM_BASE_URL and VIDEO_LLM_MODEL to use the LLM director.")
        if not isinstance(self.timeout_seconds, int) or self.timeout_seconds < 1:
            raise DirectorError("Director timeout_seconds must be a positive integer.")
        if not isinstance(self.max_attempts, int) or self.max_attempts < 1:
            raise DirectorError("Director max_attempts must be a positive integer.")
        if not isinstance(self.json_mode, bool):
            raise DirectorError("Director json_mode must be true or false.")
        parts = urlsplit(self.base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise DirectorError("The LLM base URL must be an HTTP(S) API base without credentials, query or fragment.")
        base = self.base_url.rstrip("/")
        return base if base.endswith("/chat/completions") else base + "/chat/completions"


def complete(settings: LLMSettings, messages: list[dict]) -> str:
    payload = {"model": settings.model, "messages": messages, "stream": False}
    if settings.json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if settings.api_key:
        headers["Authorization"] = f"Bearer {settings.api_key}"
    request = Request(
        settings.endpoint(),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=settings.timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise DirectorError(f"Director API returned HTTP {error.code}.") from error
    except (URLError, OSError) as error:
        raise DirectorError("Could not reach the director API or the request timed out.") from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise DirectorError("Director API did not return valid JSON.") from error

    try:
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise DirectorError("Director API response has no chat completion message.") from error
    if choice.get("finish_reason") == "length":
        raise DirectorError("Director API response was truncated; use a model with a larger output budget.")
    if not isinstance(content, str) or not content.strip():
        raise DirectorError("Director API returned empty or unsupported message content.")
    return content


def parse_json_plan(content: str) -> dict:
    content = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL | re.IGNORECASE)
    if fenced:
        content = fenced.group(1)
    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError("The director must return one JSON object.") from error
    if not isinstance(result, dict):
        raise ValueError("The director must return one JSON object.")
    return result
