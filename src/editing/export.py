import json
import shutil
import sys
from pathlib import Path


def _scene_ranges(timeline: dict) -> list[tuple[str, int, int]]:
    fps = timeline["fps"]
    end = round(timeline["duration"] * fps)
    cuts = {0: "Picture", end: ""}
    for scene in timeline.get("scenes", []):
        frame = min(end, round(scene["start"] * fps))
        if frame < end:
            cuts[frame] = scene["title"]
    boundaries = sorted(cuts)
    return [(cuts[start], start, stop) for start, stop in zip(boundaries, boundaries[1:]) if stop > start]


def _export_otio(output: Path, name: str, timeline: dict, picture: Path, stems: dict, srt: Path) -> None:
    import opentimelineio as otio

    fps = timeline["fps"]
    schema, time = otio.schema, otio.opentime
    project = schema.Timeline(name=name)
    project.metadata["videoproduction"] = {
        "subtitles": srt.name, "timeline": "timeline.json",
        "captions": timeline["captions"],
    }

    def span(start, length):
        return time.TimeRange(time.RationalTime(start, fps), time.RationalTime(length, fps))

    length = round(timeline["duration"] * fps)
    video = schema.Track(name="Picture", kind=schema.TrackKind.Video)
    for title, start, stop in _scene_ranges(timeline):
        reference = schema.ExternalReference(target_url=picture.as_uri(), available_range=span(0, length))
        video.append(schema.Clip(name=title, media_reference=reference, source_range=span(start, stop-start)))
    project.tracks.append(video)
    for role, path in stems.items():
        track = schema.Track(name=role.title(), kind=schema.TrackKind.Audio)
        reference = schema.ExternalReference(target_url=path.as_uri(), available_range=span(0, length))
        track.append(schema.Clip(name=role, media_reference=reference, source_range=span(0, length)))
        project.tracks.append(track)
    otio.adapters.write_to_file(project, str(output / "project.otio"))
    reopened = otio.adapters.read_from_file(str(output / "project.otio"))
    if len(reopened.tracks) != 1 + len(stems):
        raise ValueError("OTIO export track verification failed.")


def _export_jianying(output: Path, name: str, timeline: dict, picture: Path, stems: dict, srt: Path) -> None:
    import pyJianYingDraft as draft

    folder = output / "jianying"
    folder.mkdir(exist_ok=True)
    # Generate in a new folder on repeat exports, preserving any manual edits.
    draft_name = name
    version = 2
    while (folder / draft_name).exists():
        draft_name = f"{name}-{version}"
        version += 1
    project = draft.DraftFolder(str(folder)).create_draft(
        draft_name, timeline["width"], timeline["height"], timeline["fps"], maintrack_adsorb=False,
    )
    project.append_track(draft.TrackSpec(draft.TrackType.video, "Picture"))
    media = draft.VideoMaterial(str(picture))
    fps = timeline["fps"]
    for _, start, stop in _scene_ranges(timeline):
        begin = round(start / fps * draft.SEC)
        end = min(media.duration, round(stop / fps * draft.SEC))
        if end > begin:
            span = draft.Timerange(begin, end - begin)
            project.add_segment(draft.VideoSegment(media, span, source_timerange=span, volume=0), "Picture")

    for role, path in stems.items():
        project.append_track(draft.TrackSpec(draft.TrackType.audio, role))
        audio = draft.AudioMaterial(str(path))
        duration = min(audio.duration, round(timeline["duration"] * draft.SEC))
        project.add_segment(draft.AudioSegment(audio, draft.Timerange(0, duration)), role)
    if timeline["captions"]:
        project.import_srt(str(srt), "Subtitles")
    project.save()
    content = json.loads((folder / draft_name / "draft_content.json").read_text(encoding="utf-8"))
    if len(content["tracks"]) != 1 + len(stems) + bool(timeline["captions"]):
        raise ValueError("Jianying export track verification failed.")
    print(f"Jianying draft: {folder / draft_name}", flush=True)


def export_editors(root: Path, output: Path, name: str, timeline: dict, clean_picture: Path,
                   stems: dict, srt: Path, formats: list[str]) -> None:
    packages = root / "cache" / "python_packages"
    if packages.is_dir():
        sys.path.insert(0, str(packages))
    try:
        if "otio" in formats:
            import opentimelineio
        if "jianying" in formats:
            import pyJianYingDraft
    except ImportError as error:
        raise RuntimeError("Install optional editor exports with pip install -r requirements-export.txt") from error

    # Keep media alongside the exported project so it survives future renders.
    media = output / "editor_media"
    media.mkdir(exist_ok=True)
    picture = media / "picture.mp4"
    version = 2
    while picture.exists():
        picture = media / f"picture-{version}.mp4"
        version += 1
    shutil.copy2(clean_picture, picture)
    exported_stems = {}
    for role, source in stems.items():
        target = media / f"{picture.stem}-{role}.wav"
        shutil.copy2(source, target)
        exported_stems[role] = target
    if "otio" in formats:
        _export_otio(output, name, timeline, picture, exported_stems, srt)
    if "jianying" in formats:
        _export_jianying(output, name, timeline, picture, exported_stems, srt)
