import json
import shutil
from html import escape
from pathlib import Path
from string import Template

from src.editing.tracks import build_visual_tracks
from src.materials.local import prepare_asset
from src.rendering.scene_templates import render_visual


def _media_class(layout: str, index: int) -> str:
    if layout in {"split", "pip"}:
        return f"media-{layout}-{index}"
    if layout == "overlay":
        return "media-custom"
    return "media-product" if layout == "product" else "media-single"


def _json_attribute(data) -> str:
    return escape(json.dumps(data, ensure_ascii=False, separators=(",", ":")), quote=True)


def _clip_attributes(clip: dict, lane: int) -> str:
    return (
        f'id="{escape(clip["id"], quote=True)}" data-start="{clip["start"]:.9f}" '
        f'data-duration="{clip["duration"]:.9f}" data-track-index="{lane}" '
        f'data-transform="{_json_attribute(clip.get("transform", {}))}" '
        f'data-keyframes="{_json_attribute(clip.get("keyframes", []))}" '
        f'data-transition-in="{_json_attribute(clip.get("transition_in"))}" '
        f'data-transition-out="{_json_attribute(clip.get("transition_out"))}"'
    )


def _box_style(clip: dict) -> str:
    box = clip.get("box")
    if box is None and clip.get("layout") == "overlay":
        box = {"x": .65, "y": .12, "width": .25, "height": .25}
    if box:
        return (
            f'left:{box["x"]*100:.6f}%;top:{box["y"]*100:.6f}%;'
            f'width:{box["width"]*100:.6f}%;height:{box["height"]*100:.6f}%;right:auto;bottom:auto;'
        )
    return ""


def render_media_clip(clip: dict, lane: int, script_dir: Path, root: Path, composition: Path, ffmpeg: str) -> str:
    source, is_video = prepare_asset(
        clip["asset"], clip["id"], clip["duration"], script_dir, root, composition, ffmpeg,
        clip.get("source_range"), clip.get("playback"), clip.get("grade"),
    )
    attrs = _clip_attributes(clip, lane)
    media_class = _media_class(clip.get("layout", "media"), clip.get("slot", 1))
    attrs += (
        f' class="clip media {media_class}" data-scene="{escape(clip.get("scene_id", ""), quote=True)}" '
        f'data-legacy-transition="{escape(clip.get("legacy_transition", "cut"), quote=True)}" '
        f'style="z-index:{lane+1};{_box_style(clip)}"'
    )
    if is_video:
        return f'<video {attrs} src="{source}" muted playsinline></video>'
    if clip.get("motion", "none") == "none":
        return f'<img {attrs} src="{source}" alt="">'
    return f'<div {attrs} data-motion="{clip["motion"]}"><img class="motion-image" src="{source}" alt=""></div>'


def _lane_clips(tracks: list[dict]) -> list[tuple[dict, int, str]]:
    result, lane_offset = [], 0
    for track in tracks:
        if track["kind"] == "audio" or track.get("muted"):
            continue
        ends = []
        for clip in sorted(track["clips"], key=lambda item: (item["start"], item["id"])):
            lane = next((index for index, end in enumerate(ends) if end <= clip["start"] + 1e-7), len(ends))
            if lane == len(ends):
                ends.append(0)
            ends[lane] = clip["start"] + clip["duration"]
            result.append((clip, lane_offset + lane, track["kind"]))
        lane_offset += max(1, len(ends))
    return result


def _render_graphics(clip: dict, lane: int, has_media: bool) -> str:
    scene = clip["scene"]
    layout = scene["layout"]
    modifier = " with-media" if has_media else ""
    style = f"z-index:{lane+1};" + _box_style(clip)
    nominal = clip["duration"] - (clip.get("transition_out") or {}).get("duration", 0)
    return (
        f'<section {_clip_attributes(clip, lane)} class="clip scene {layout}{modifier}" '
        f'data-pace="{scene.get("pace", "normal")}" data-legacy-transition="{scene.get("transition", "cut")}" '
        f'data-nominal-duration="{max(.000001, nominal):.9f}" style="{style}">'
        f'<div class="scene-inner"><h1>{escape(scene["title"])}</h1>'
        f'<p class="detail">{escape(str(scene.get("detail", "")))}</p>{render_visual(scene)}</div></section>'
    )


def _render_text_overlay(clip: dict, lane: int) -> str:
    style = f"z-index:{lane+1};" + _box_style({**clip, "layout": "overlay"})
    style += f'color:{clip.get("color", "#ffffff")};font-size:{clip.get("font_size", 40)}px;'
    return f'<div {_clip_attributes(clip, lane)} class="clip custom-overlay" style="{style}">{escape(clip["text"])}</div>'


def _render_caption(clip: dict, lane: int, fonts: dict) -> str:
    style = clip.get("style", {})
    mode = style.get("mode", "plain")
    words = clip.get("words", [])
    content = escape(clip["text"])
    if mode == "karaoke" and words:
        content = "".join(
            f'<span class="caption-word{" emphasis" if word.get("emphasis") else ""}" '
            f'data-word-start="{word["start"]:.6f}" data-word-end="{word["end"]:.6f}" '
            f'data-pronounced="{str(word.get("pronounced", True)).lower()}">{escape(word["text"])}</span>'
            for word in words
        )
    css = (
        f'z-index:{lane+1};--caption-color:{style.get("color", "#ffffff")};--active-color:{style.get("active_color", "#74e6d1")};'
        f'--keyword-color:{style.get("keyword_color", "#f3c67b")};'
    )
    if style.get("font_size"):
        css += f'font-size:{style["font_size"]}px;'
    font = style.get("font_family", "")
    font_class = ""
    if font:
        fonts.setdefault(font, f"caption-font-{len(fonts)+1}")
        font_class = " " + fonts[font]
    return (
        f'<div {_clip_attributes(clip, lane)} class="clip caption caption-{style.get("position", "bottom")} '
        f'caption-{mode}{font_class}" data-caption-animation="{style.get("animation", "none")}" style="{css}">'
        f'{content}</div>'
    )


def make_composition(timeline: dict, script_dir: Path, root: Path, build: Path, ffmpeg: str,
                     clean: bool = False) -> Path:
    composition = build / "composition"
    composition.mkdir(exist_ok=True)
    templates = root / "templates"
    shutil.copy2(templates / "styles" / "base.css", composition / "base.css")
    shutil.copy2(templates / "scenes" / "animation.js", composition / "animation.js")
    shutil.copy2(root / "node_modules" / "gsap" / "dist" / "gsap.min.js", composition / "gsap.min.js")
    tracks = timeline.get("tracks") or build_visual_tracks(timeline)
    clips = _lane_clips(tracks)
    scene_data = {clip["id"]: clip for clip, _, kind in clips if kind == "graphics"}
    media_scene_ids = {clip.get("scene_id") for clip, _, kind in clips if kind == "video"}
    media_markup, scene_markup, captions, fonts = [], [], [], {}
    for clip, lane, kind in clips:
        if clip["type"] == "media":
            parent = scene_data.get(clip.get("scene_id"))
            if parent:
                clip = {**clip, "legacy_transition": parent["scene"].get("transition", "cut")}
            media_markup.append(render_media_clip(clip, lane, script_dir, root, composition, ffmpeg))
        elif clip["type"] == "scene":
            scene_markup.append(_render_graphics(clip, lane, clip["id"] in media_scene_ids))
        elif clip["type"] == "text":
            scene_markup.append(_render_text_overlay(clip, lane))
        elif clip["type"] == "caption":
            captions.append(_render_caption(clip, lane, fonts))
    if fonts:
        with (composition / "base.css").open("a", encoding="utf-8") as css:
            for name, class_name in fonts.items():
                css.write(f'\n@font-face{{font-family:"{class_name}";src:local("{name}");}}\n.{class_name}{{font-family:"{class_name}",sans-serif;}}\n')
    template = Template((templates / "scenes" / "index.html").read_text(encoding="utf-8"))
    values = {
        "title": escape(timeline["title"]), "width": timeline["width"], "height": timeline["height"],
        "fps": timeline["fps"], "duration": f'{timeline["duration"]:.9f}',
        "media": "\n".join(media_markup), "scenes": "\n".join(scene_markup),
        "captions": "\n".join(captions),
    }
    (composition / "index.html").write_text(template.substitute(**values), encoding="utf-8")
    (composition / "clean.html").unlink(missing_ok=True)
    if clean:
        clean_composition = build / "composition-clean"
        clean_composition.mkdir(exist_ok=True)
        for name in ("base.css", "animation.js", "gsap.min.js"):
            shutil.copy2(composition / name, clean_composition / name)
        if (composition / "media").exists():
            shutil.copytree(composition / "media", clean_composition / "media", dirs_exist_ok=True)
        (clean_composition / "index.html").write_text(template.substitute(**{**values, "captions": ""}), encoding="utf-8")
    return composition
