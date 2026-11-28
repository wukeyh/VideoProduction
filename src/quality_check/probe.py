import json
import subprocess
from fractions import Fraction
from pathlib import Path


def check_video(ffprobe: str, output: Path, timeline: dict) -> dict:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output)],
        check=True, capture_output=True, text=True,
    )
    metadata = json.loads(result.stdout)
    video = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
    audio = next(stream for stream in metadata["streams"] if stream["codec_type"] == "audio")
    duration = float(metadata["format"]["duration"])
    if (video["width"], video["height"]) != (timeline["width"], timeline["height"]):
        raise ValueError("Rendered resolution does not match the timeline.")
    if Fraction(video["avg_frame_rate"]) != timeline["fps"]:
        raise ValueError("Rendered frame rate does not match the timeline.")
    if abs(duration - timeline["duration"]) > 0.15:
        raise ValueError(f"Rendered duration mismatch: {duration:.3f}s")
    return {
        "width": video["width"], "height": video["height"],
        "duration": duration, "video_codec": video["codec_name"],
        "audio_codec": audio["codec_name"], "fps": video["avg_frame_rate"],
        "size_bytes": output.stat().st_size,
    }
