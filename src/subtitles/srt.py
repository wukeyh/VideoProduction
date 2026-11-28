from pathlib import Path


def timestamp(seconds: float) -> str:
    hours, rest = divmod(round(seconds * 1000), 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, milliseconds = divmod(rest, 1_000)
    return f"{hours:02}:{minutes:02}:{secs:02},{milliseconds:03}"


def write_srt(captions: list[dict], output: Path) -> None:
    blocks = [
        f"{index}\n{timestamp(caption['start'])} --> {timestamp(caption['end'])}\n{caption['text']}"
        for index, caption in enumerate(captions, 1)
    ]
    output.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
