from difflib import SequenceMatcher
from pathlib import Path

from src.quality_check.audit import issue


def character_agreement(expected: str, recognized: str) -> float:
    def normalize(value):
        return "".join(char.lower() for char in value if char.isalnum())
    expected, recognized = normalize(expected), normalize(recognized)
    if not expected:
        raise ValueError("Speech review requires a source containing spoken characters.")
    return SequenceMatcher(None, expected, recognized, autojunk=False).ratio()


def inspect_speech(root: Path, video: Path, expected: str, settings: dict) -> tuple[dict, list[dict]]:
    if not settings.get("enabled", False):
        return {"status": "disabled"}, []
    try:
        from faster_whisper import WhisperModel
    except ImportError as error:
        raise RuntimeError("Speech review requires pip install -r requirements-alignment.txt.") from error
    model = WhisperModel(settings["model"], device="cpu", compute_type="int8",
                         download_root=str(root / "cache" / "whisper"))
    segments, information = model.transcribe(str(video), vad_filter=False, beam_size=5)
    transcript = "".join(segment.text for segment in segments)
    agreement = character_agreement(expected, transcript)
    report = {"status": "complete", "model": settings["model"], "language": information.language,
              "character_agreement": round(agreement, 4), "transcript": transcript}
    issues = []
    if agreement < settings["min_character_agreement"]:
        issues.append(issue("speech_transcript_mismatch", "error",
                            "Independent speech recognition disagrees with the source narration.",
                            evidence={"character_agreement": round(agreement, 4),
                                      "minimum": settings["min_character_agreement"]}))
    return report, issues
