import os
import subprocess
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


def _multipart(fields: dict, reference: Path) -> tuple[bytes, str]:
    boundary = "VideoProduction-" + uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"prompt_wav\"; filename=\"prompt.wav\"\r\nContent-Type: audio/wav\r\n\r\n".encode())
    parts.extend([reference.read_bytes(), f"\r\n--{boundary}--\r\n".encode()])
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def speak_cosyvoice(text: str, voice: dict, destination: Path, ffmpeg: str) -> None:
    base = os.environ.get("VIDEO_COSYVOICE_BASE_URL", voice.get("base_url", "")).rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Configure a valid CosyVoice HTTP API base URL.")
    mode = voice.get("mode", "sft")
    if mode not in {"sft", "instruct", "instruct2", "zero_shot"}:
        raise ValueError("Unsupported CosyVoice inference mode.")
    fields = {"tts_text": text}
    if mode in {"sft", "instruct"}:
        fields["spk_id"] = voice.get("speaker", "")
        if not fields["spk_id"]:
            raise ValueError("CosyVoice preset speaker is required.")
    if mode in {"instruct", "instruct2"}:
        fields["instruct_text"] = voice.get("emotion") or voice.get("instruct_text") or "自然清晰地朗读。"
    if mode == "zero_shot":
        fields["prompt_text"] = voice.get("prompt_text", "")
        if not fields["prompt_text"]:
            raise ValueError("CosyVoice zero_shot requires prompt_text.")
    if mode in {"instruct2", "zero_shot"}:
        reference = Path(voice.get("reference_audio", ""))
        if not reference.is_file():
            raise ValueError("CosyVoice reference_audio must be an existing WAV file.")
        body, content_type = _multipart(fields, reference)
    else:
        body, content_type = urlencode(fields).encode("utf-8"), "application/x-www-form-urlencoded"
    headers = {"Content-Type": content_type}
    if key := os.environ.get("VIDEO_COSYVOICE_API_KEY"):
        headers["Authorization"] = f"Bearer {key}"
    request = Request(base + "/inference_" + mode, data=body, headers=headers, method="POST")
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".audio", delete=False) as temporary:
        raw = Path(temporary.name)
    try:
        try:
            with urlopen(request, timeout=voice.get("timeout_seconds", 120)) as response, raw.open("wb") as stream:
                while chunk := response.read(1024 * 1024):
                    stream.write(chunk)
        except HTTPError as error:
            raise RuntimeError(f"CosyVoice HTTP {error.code}.") from error
        except (URLError, OSError) as error:
            raise RuntimeError("CosyVoice service could not be reached.") from error
        if not raw.stat().st_size:
            raise ValueError("CosyVoice returned empty audio.")
        with raw.open("rb") as stream:
            is_wav = stream.read(4) == b"RIFF"
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if not is_wav:
            command.extend(["-f", "s16le", "-ar", str(voice.get("sample_rate", 22050)), "-ac", "1"])
        command.extend(["-i", str(raw)])
        speed = voice.get("speed", 1)
        if speed != 1:
            command.extend(["-af", f"atempo={speed}"])
        command.extend(["-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(destination)])
        subprocess.run(command, check=True)
    finally:
        raw.unlink(missing_ok=True)
