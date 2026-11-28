import shutil
from html import escape
from pathlib import Path
from string import Template

from src.materials.local import prepare_asset
from src.planning.storyboard import scene_asset_references, scene_asset_ranges
from src.rendering.scene_templates import render_visual


def _media_class(layout: str, index: int) -> str:
    if layout in {"split", "pip"}:
        return f"media-{layout}-{index}"
    return "media-product" if layout == "product" else "media-single"


def render_media(scene: dict, script_dir: Path, root: Path, composition: Path, ffmpeg: str) -> list[str]:
    markup = []
    pairs = zip(scene_asset_references(scene), scene_asset_ranges(scene), strict=True)
    for index, (reference, source_range) in enumerate(pairs, 1):
        clip_id = f'{scene["id"]}-asset-{index}'
        source, is_video = prepare_asset(
            reference, clip_id, scene["duration"], script_dir, root, composition, ffmpeg, source_range,
        )
        timing = f'data-start="{scene["start"]:.6f}" data-duration="{scene["duration"]:.6f}"'
        media_class = _media_class(scene["layout"], index)
        attrs = (
            f'id="media-{clip_id}" class="clip media {media_class}" {timing} '
            f'data-track-index="{index - 1}" data-scene="{scene["id"]}"'
        )
        if is_video:
            markup.append(f'<video {attrs} src="{source}" muted playsinline></video>')
        elif scene.get("motion", "none") == "none":
            markup.append(f'<img {attrs} src="{source}" alt="">')
        else:
            markup.append(
                f'<div {attrs} data-motion="{scene["motion"]}">'
                f'<img class="motion-image" src="{source}" alt=""></div>'
            )
    return markup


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
        media_markup.extend(render_media(scene, script_dir, root, composition, ffmpeg))
        visual = render_visual(scene)
        detail = escape(str(scene.get("detail", "")))
        pace = scene.get("pace", "normal")
        transition = scene.get("transition", "cut")
        media_modifier = " with-media" if scene_asset_references(scene) else ""
        scene_markup.append(
            f'<section id="{scene_id}" class="clip scene {layout}{media_modifier}" {timing} '
            f'data-track-index="2" data-pace="{pace}" data-transition="{transition}">'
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
