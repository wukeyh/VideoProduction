import argparse
import json
import sys
from pathlib import Path

from src.materials.catalog import read_sidecar, resolve_asset, sidecar_path, write_json_atomic
from src.materials.index import AssetIndex
from src.materials.search import public_hit
from src.materials.settings import MaterialSettings
from src.materials.stock import Pexels, PEXELS_SITE
from src.materials.workflow import MaterialSession
from src.planning.storyboard import MEDIA_TYPES

ROOT = Path(__file__).resolve().parent


def show(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def add_scope(parser) -> None:
    parser.add_argument("--script", type=Path, help="Include media next to this script and its assets folder")
    parser.add_argument("--vision", choices=("auto", "metadata", "local", "api"), help="Recognition backend")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Scan, search and manage VideoProduction materials.")
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="Incrementally index available media")
    add_scope(scan)
    scan.add_argument("--force", action="store_true", help="Reanalyze unchanged media")

    listing = commands.add_parser("list", help="List indexed materials")
    add_scope(listing)

    search = commands.add_parser("search", help="Find relevant images and video shots")
    add_scope(search)
    search.add_argument("query")
    search.add_argument("--kind", choices=("image", "video"))
    search.add_argument("--orientation", choices=("landscape", "portrait", "square"))
    search.add_argument("--limit", type=int, default=10)

    inspect = commands.add_parser("inspect", help="Show metadata and shot ranges for one asset")
    add_scope(inspect)
    inspect.add_argument("reference")

    tag = commands.add_parser("tag", help="Save editable metadata next to a local media file")
    tag.add_argument("reference")
    tag.add_argument("--title")
    tag.add_argument("--description")
    tag.add_argument("--tags", nargs="+")
    tag.add_argument("--author")
    tag.add_argument("--source-url")
    tag.add_argument("--license-url")
    tag.add_argument("--script", type=Path)

    history = commands.add_parser("history", help="Show successful material usage records")
    history.add_argument("--project")
    history.add_argument("--limit", type=int, default=100)

    stock_search = commands.add_parser("stock-search", help="Search Pexels with an existing API key")
    stock_search.add_argument("query")
    stock_search.add_argument("--kind", choices=("image", "video"), default="video")
    stock_search.add_argument("--orientation", choices=("landscape", "portrait", "square"))
    stock_search.add_argument("--limit", type=int, default=5)

    stock_download = commands.add_parser("stock-download", help="Download and index one selected Pexels item")
    stock_download.add_argument("id", type=int)
    stock_download.add_argument("--kind", choices=("image", "video"), default="video")
    stock_download.add_argument("--tags", nargs="+", default=[])
    stock_download.add_argument("--vision", choices=("auto", "metadata", "local", "api"))

    args = parser.parse_args()
    if getattr(args, "limit", 1) < 1:
        parser.error("--limit must be a positive integer.")
    script = getattr(args, "script", None)
    script_dir = script.resolve(strict=True).parent if script else None
    try:
        if args.command == "history":
            with AssetIndex(ROOT) as index:
                show(index.history(args.project, args.limit))
            return
        if args.command == "tag":
            path = Path(args.reference)
            path = path.resolve() if path.is_file() else resolve_asset(
                args.reference, script_dir or ROOT / "assets", ROOT,
            )
            if path.suffix.lower() not in MEDIA_TYPES:
                raise ValueError("Only supported image and video files can be tagged.")
            data = read_sidecar(path)
            for key in ("title", "description", "tags"):
                value = getattr(args, key)
                if value is not None:
                    data[key] = value
            source = dict(data.get("source", {"provider": "local"}))
            for key, value in (("author", args.author), ("url", args.source_url), ("license_url", args.license_url)):
                if value is not None:
                    source[key] = value
            data["source"] = source
            write_json_atomic(sidecar_path(path), data)
            show({"sidecar": str(sidecar_path(path)), "metadata": data})
            return
        if args.command in {"stock-search", "stock-download"}:
            settings = MaterialSettings.load(ROOT)
            provider = Pexels(max_megabytes=settings.max_file_megabytes)
            if args.command == "stock-search":
                show({"provider": PEXELS_SITE, "results": provider.search(args.query, args.kind, args.orientation, args.limit)})
                return
            path = provider.download(ROOT, args.id, args.kind, args.tags)
            reference = path.relative_to(ROOT / "assets").as_posix()
            with MaterialSession(ROOT, vision=args.vision, stock="off") as session:
                show(session.record_for(reference))
            return

        with MaterialSession(ROOT, script_dir, args.vision, "off", getattr(args, "force", False)) as session:
            if args.command == "scan":
                show({"vision": session.vision.key, "total": len(session.records), **session.summary})
            elif args.command == "list":
                show([{
                    "reference": item["reference"], "kind": item["kind"], "title": item["title"],
                    "tags": item["tags"], "duration": item["duration"], "orientation": item["orientation"],
                    "shots": len(item["shots"]), "thumbnail": item["thumbnail"], "warnings": item["warnings"],
                } for item in session.records])
            elif args.command == "search":
                show([public_hit(hit) for hit in session.search(
                    args.query, kind=args.kind, orientation=args.orientation, limit=args.limit,
                ) if hit["score"] > 0])
            elif args.command == "inspect":
                show(session.record_for(args.reference))
    except (RuntimeError, ValueError, OSError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
