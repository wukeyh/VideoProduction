import shutil
from html import escape
from pathlib import Path
from string import Template

from src.materials.local import prepare_asset


def make_composition(timeline: dict, script_dir: Path, root: Path, build: Path, ffmpeg: str) -> Path:
    composition = build / "composition"
    composition.mkdir(exist_ok=True)
    templates = root / "templates"
    shutil.copy2(templates / "styles" / "base.css", composition / "base.css")
    shutil.copy2(templates / "scenes" / "animation.js", composition / "animation.js")
    shutil.copy2(root / "node_modules" / "gsap" / "dist" / "gsap.min.js", composition / "gsap.min.js")
    scene_markup, media_markup = [], []
    for scene in timeline["scenes"]:
        scene_id = scene["id"]
        start, duration = scene["start"], scene["duration"]
        layout = scene["layout"]
        timing = f'data-start="{start:.6f}" data-duration="{duration:.6f}"'
        visual = ""
        if layout == "steps":
            cards = [
                f'<div class="step"><span>{index:02}</span><b>{escape(item)}</b></div>'
                for index, item in enumerate(scene["items"], 1)
            ]
            visual = '<div class="steps">' + "".join(cards) + "</div>"
        elif layout == "media":
            source, is_video = prepare_asset(scene, script_dir, root, composition, ffmpeg)
            attrs = f'id="media-{scene_id}" class="clip media" {timing} data-track-index="1" src="{source}"'
            media_markup.append(f"<video {attrs} muted playsinline></video>" if is_video else f"<img {attrs} alt=\"\">")
        else:
            visual = '<div class="graphic" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>'
        detail = escape(str(scene.get("detail", "")))
        scene_markup.append(
            f'<section id="{scene_id}" class="clip scene {layout}" {timing} data-track-index="2">'
            f'<div class="scene-inner"><h1>{escape(scene["title"])}</h1>'
            f'<p class="detail">{detail}</p>{visual}</div></section>'
        )
    captions = [
        f'<div id="caption-{index}" class="clip caption" data-track-index="8" '
        f'data-start="{caption["start"]:.6f}" data-duration="{caption["end"] - caption["start"]:.6f}">'
        f'{escape(caption["text"])}</div>'
        for index, caption in enumerate(timeline["captions"], 1)
    ]
    template = Template((templates / "scenes" / "index.html").read_text(encoding="utf-8"))
    html = template.substitute(
        title=escape(timeline["title"]),
        width=timeline["width"],
        height=timeline["height"],
        fps=timeline["fps"],
        duration=f'{timeline["duration"]:.6f}',
        media="\n".join(media_markup),
        scenes="\n".join(scene_markup),
        captions="\n".join(captions),
    )
    (composition / "index.html").write_text(html, encoding="utf-8")
    return composition
