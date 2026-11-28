import difflib
import re
from pathlib import Path

TOKEN_PATTERN = re.compile(r"[\u3400-\u9fff]|[A-Za-z0-9]+(?:[.,'’-][A-Za-z0-9]+)*|\s+|.", re.DOTALL)


def word_timings(text: str, duration: float, events: list[dict] | None = None,
                 source: str = "estimated", keywords: list[str] | None = None) -> tuple[list[dict], str]:
    pieces = list(TOKEN_PATTERN.finditer(text))
    anchors = {0: 0.0, len(text): duration}
    has_events = False
    for event in events or []:
        position, seconds = event.get("position"), event.get("seconds")
        if isinstance(position, int) and 0 <= position < len(text) and isinstance(seconds, (int, float)) and 0 <= seconds <= duration:
            anchors[position] = min(duration, max(0.0, seconds))
            has_events = True
    ordered = sorted(anchors.items())
    monotonic = []
    for position, seconds in ordered:
        monotonic.append((position, max(seconds, monotonic[-1][1] if monotonic else 0)))
    def at(position: int) -> float:
        for (left, start), (right, end) in zip(monotonic, monotonic[1:]):
            if left <= position <= right:
                return start + (end - start) * (position - left) / max(1, right - left)
        return duration
    keyword_ranges = []
    for keyword in keywords or []:
        for match in re.finditer(re.escape(keyword), text, re.IGNORECASE):
            keyword_ranges.append((match.start(), match.end()))
    words = []
    for piece in pieces:
        start, end = piece.span()
        words.append({
            "text": piece.group(), "start": at(start), "end": at(end),
            "emphasis": any(start < right and end > left for left, right in keyword_ranges),
            "pronounced": any(char.isalnum() for char in piece.group()),
        })
    return words, source if has_events else "estimated"


class WhisperAlignment:
    def __init__(self, model: str, cache: Path):
        try:
            from faster_whisper import WhisperModel
        except ImportError as error:
            raise RuntimeError("Whisper alignment requires faster-whisper.") from error
        self.model = WhisperModel(model, device="cpu", compute_type="int8", download_root=str(cache))

    def events(self, text: str, wav: Path) -> list[dict]:
        language = "zh" if re.search(r"[\u3400-\u9fff]", text) else None
        segments, _ = self.model.transcribe(str(wav), language=language, word_timestamps=True)
        recognized, times = [], []
        for segment in segments:
            for word in segment.words or []:
                characters = [char.lower() for char in word.word if char.isalnum()]
                for index, char in enumerate(characters):
                    recognized.append(char)
                    times.append(word.start + (word.end - word.start) * index / len(characters))
        original = [(index, char.lower()) for index, char in enumerate(text) if char.isalnum()]
        matcher = difflib.SequenceMatcher(None, [char for _, char in original], recognized, autojunk=False)
        matches = matcher.get_matching_blocks()
        if sum(match.size for match in matches) < max(1, len(original) / 2):
            return []
        return [
            {"position": original[match.a + offset][0], "seconds": times[match.b + offset]}
            for match in matches for offset in range(match.size)
        ]
