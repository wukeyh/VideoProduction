import json
import re
from pathlib import Path

LAYOUTS = {"title", "statement", "steps", "media"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_TYPES = {".mp4", ".mov", ".webm", ".mkv"}


def load_storyboard(script: Path) -> dict:
    raw = script.read_text(encoding="utf-8-sig")
    if script.suffix.lower() == ".txt":
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        if not lines:
            raise ValueError("The script is empty.")
        title, *paragraphs = lines
        if not paragraphs:
            paragraphs = [title]
        storyboard = {
            "title": title,
            "scenes": [
                {
                    "title": re.split(r"[，。！？；：,.!?;:]", paragraph, maxsplit=1)[0][:24],
                    "narration": paragraph,
                    "layout": "title" if index == 0 else "statement",
                }
                for index, paragraph in enumerate(paragraphs)
            ],
        }
    elif script.suffix.lower() == ".json":
        storyboard = json.loads(raw)
    else:
        raise ValueError("Use a UTF-8 .txt or .json script.")

    if not isinstance(storyboard, dict) or not isinstance(storyboard.get("title"), str):
        raise ValueError("The script requires a title.")
    scenes = storyboard.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("The script requires at least one scene.")
    for index, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict):
            raise ValueError(f"Scene {index}: expected an object.")
        for name in ("title", "narration"):
            if not isinstance(scene.get(name), str) or not scene[name].strip():
                raise ValueError(f"Scene {index}: missing {name}.")
        scene.setdefault("layout", "statement")
        if scene["layout"] not in LAYOUTS:
            raise ValueError(f"Scene {index}: unknown layout: {scene['layout']}")
        if scene["layout"] == "steps":
            items = scene.get("items")
            if not isinstance(items, list) or not 2 <= len(items) <= 4 or any(
                not isinstance(item, str) or not item.strip() for item in items
            ):
                raise ValueError(f"Scene {index}: steps requires 2–4 nonempty strings.")
        if scene["layout"] == "media":
            asset = scene.get("asset")
            if not isinstance(asset, str) or Path(asset).suffix.lower() not in IMAGE_TYPES | VIDEO_TYPES:
                raise ValueError(f"Scene {index}: media requires a local image or video asset.")
        scene["id"] = f"scene-{index:02}"
    return storyboard


def split_narration(text: str) -> list[str]:
    sentences = re.findall(r"[^，。！？；,.!?;\n]+[，。！？；,.!?;]*", text)
    captions = []
    for sentence in sentences:
        sentence = sentence.strip()
        while len(sentence) > 28:
            captions.append(sentence[:24])
            sentence = sentence[24:]
        if sentence:
            captions.append(sentence)
    return captions or [text.strip()]
