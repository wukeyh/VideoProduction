import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from src.materials.analysis import detect_shots, probe_media
from src.materials.catalog import AssetCandidate, discover_assets, sidecar_path, write_json_atomic
from src.materials.index import AssetIndex
from src.materials.local import prepare_asset
from src.materials.search import EmbeddingClient, rank_assets
from src.materials.settings import MaterialSettings
from src.materials.stock import Pexels
from src.materials.vision import APIVision, MetadataVision
from src.materials.workflow import MaterialSession
from src.planning.director import compile_plan, script_units
from src.planning.llm import LLMSettings
from src.planning.storyboard import validate_storyboard
from src.rendering.render import find_tools

ROOT = Path(__file__).resolve().parents[1]


def record(reference, title, *, kind="image", tags=(), shots=(), digest=None):
    return {
        "id": reference, "reference": reference, "title": title, "kind": kind,
        "sha256": digest or reference, "orientation": "landscape", "duration": 4 if kind == "video" else 0,
        "description": "", "tags": list(tags), "manual_tags": [], "filename_tags": [],
        "shots": list(shots), "thumbnail": "thumb.jpg", "source": {"provider": "local"},
    }


@contextmanager
def embedding_server():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body))
            vectors = []
            for index, text in enumerate(body["input"]):
                vector = [1.0, 0.0] if text in {"犬", "canine animal"} else [0.0, 1.0]
                vectors.append({"index": index, "embedding": vector})
            payload = json.dumps({"data": list(reversed(vectors))}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            worker.join()


class SearchTests(unittest.TestCase):
    def test_shot_tags_choose_relevant_range_and_duplicate_content_is_deduplicated(self):
        shots = [
            {"index": 0, "start": 0, "end": 2, "thumbnail": "first.jpg", "description": "", "tags": []},
            {"index": 1, "start": 2, "end": 4, "thumbnail": "second.jpg", "description": "狗", "tags": ["狗"]},
        ]
        clip = record("clip.mp4", "neutral", kind="video", tags=["狗"], shots=shots, digest="same")
        copy = {**clip, "reference": "copy.mp4"}
        hits = rank_assets("狗的画面", [clip, copy])
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["range"], {"start": 2, "end": 4})
        self.assertEqual(hits[0]["shot_tags"], ["狗"])

    def test_reuse_penalty_and_kind_filters(self):
        first = record("a.jpg", "photo", tags=["城市"])
        second = record("b.jpg", "photo", tags=["城市"])
        video = record("c.mp4", "video", kind="video", tags=["城市"])
        hits = rank_assets("城市", [first, second, video], kind="image", used={first["sha256"]})
        self.assertEqual(hits[0]["record"]["reference"], "b.jpg")
        self.assertEqual(len(hits), 2)

    def test_embedding_api_semantic_ranking_and_persistent_cache(self):
        with tempfile.TemporaryDirectory() as directory, embedding_server() as (url, requests):
            root = Path(directory)
            assets = [record("animal.jpg", "canine animal"), record("city.jpg", "city lights")]
            with AssetIndex(root) as index:
                client = EmbeddingClient(LLMSettings(url, "test-embedding"), index)
                hits = rank_assets("犬", assets, embedding=client)
                self.assertEqual(hits[0]["record"]["reference"], "animal.jpg")
                self.assertEqual(hits[0]["lexical"], 0)
                self.assertGreater(hits[0]["semantic"], 0.9)
                self.assertEqual(requests[0][0], "/v1/embeddings")
            with AssetIndex(root) as index:
                client = EmbeddingClient(LLMSettings(url, "test-embedding"), index)
                rank_assets("犬", assets, embedding=client)
                self.assertEqual(len(requests), 1)

    def test_director_can_submit_unresolved_media_query(self):
        plan = {"brief": {"theme": "交通", "tone": "清晰", "audience": "大众", "visual_style": "实拍"},
                "scenes": [{"unit_ids": [1], "title": "交通", "layout": "media", "purpose": "展示",
                            "visual_direction": "城市道路实拍", "asset_keywords": ["汽车"],
                            "asset_query": "城市汽车", "asset_kind": "video", "pace": "normal", "transition": "cut"}]}
        result = compile_plan(plan, "交通", script_units(["城市道路。"]), [], "test")
        self.assertEqual(result["scenes"][0]["asset_query"], "城市汽车")
        self.assertNotIn("asset", result["scenes"][0])
    def test_invalid_ranges_are_rejected(self):
        base = {"title": "素材", "narration": "内容", "layout": "media"}
        for extra in ({"asset": "image.jpg", "asset_range": {"start": 0, "end": 1}},
                      {"asset": "clip.mp4", "asset_range": {"start": 2, "end": 1}},
                      {"asset_query": "城市", "asset_range": {"start": 0, "end": 1}}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_storyboard({"title": "测试", "scenes": [{**base, **extra}]})
        valid = validate_storyboard({"title": "测试", "scenes": [{**base, "asset_query": "城市"}]})
        self.assertEqual(valid["scenes"][0]["asset_query"], "城市")


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.ffmpeg, cls.ffprobe = find_tools(ROOT)
        except RuntimeError as error:
            raise unittest.SkipTest(str(error))

    def make_image(self, path):
        subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=green:size=240x160", "-frames:v", "1",
                        "-update", "1", str(path)], check=True)

    def make_video(self, path):
        subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=2",
                        "-f", "lavfi", "-i", "color=blue:size=320x180:rate=24:duration=2",
                        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)

    def test_real_scene_detection_and_selected_shot_loop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "sample.mp4"
            self.make_video(clip)
            meta = probe_media(clip, "video", self.ffprobe)
            shots = detect_shots(clip, meta["duration"], .3, .75, self.ffmpeg)
            self.assertEqual(len(shots), 2)
            self.assertAlmostEqual(shots[1]["start"], 2, places=1)
            composition = root / "composition"
            composition.mkdir()
            relative, is_video = prepare_asset(
                clip.name, "clip", 3, root, root, composition, self.ffmpeg, {"start": 2, "end": 4},
            )
            self.assertTrue(is_video)
            for timestamp in (0.2, 2.5):
                pixel = subprocess.run([
                    self.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", str(timestamp),
                    "-i", str(composition / relative), "-frames:v", "1", "-vf", "scale=1:1",
                    "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
                ], check=True, capture_output=True).stdout
                self.assertEqual(len(pixel), 3)
                self.assertGreater(pixel[2], pixel[0] + 100)

    def test_incremental_scan_sidecar_update_and_usage_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "assets").mkdir()
            image = root / "assets" / "green.png"
            self.make_image(image)
            candidates = discover_assets(root)
            settings, vision = MaterialSettings(), MetadataVision()
            with AssetIndex(root) as index:
                records, summary = index.refresh(candidates, settings, vision, self.ffmpeg, self.ffprobe)
                self.assertEqual(summary["updated"], 1)
                self.assertTrue(Path(records[0]["thumbnail"]).is_file())
                self.assertEqual(index.refresh(candidates, settings, vision, self.ffmpeg, self.ffprobe)[1]["unchanged"], 1)
                write_json_atomic(sidecar_path(image), {"tags": ["绿色"], "description": "人工标签"})
                with patch("src.materials.index.analyze_asset", side_effect=AssertionError("Unexpected reanalysis")):
                    records, summary = index.refresh(candidates, settings, vision, self.ffmpeg, self.ffprobe)
                self.assertEqual(summary["updated"], 1)
                self.assertIn("绿色", records[0]["tags"])
                index.record_usage("test", root / "out.mp4", [{
                    "asset_id": records[0]["id"], "reference": "green.png", "scene": "scene-01", "slot": 1,
                }])
                image.unlink()
                self.assertEqual(index.refresh([], settings, vision, self.ffmpeg, self.ffprobe)[1]["removed"], 1)
                self.assertEqual(len(index.history("test")), 1)

    def test_material_queries_resolve_and_manual_layouts_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = root / "assets"
            assets.mkdir()
            image = assets / "sample.png"
            self.make_image(image)
            write_json_atomic(sidecar_path(image), {"tags": ["森林", "树木"]})
            with patch("src.materials.workflow.find_tools", return_value=(self.ffmpeg, self.ffprobe)), patch.dict(
                os.environ, {"VIDEO_ASSET_EMBEDDING_BASE_URL": "", "VIDEO_ASSET_EMBEDDING_MODEL": ""}
            ), MaterialSession(root, root, "metadata", "off") as session:
                authored = validate_storyboard({"title": "森林", "scenes": [
                    {"title": "森林", "narration": "森林画面", "layout": "statement"},
                    {"title": "森林", "narration": "查找森林", "layout": "media", "asset_query": "森林"},
                ]})
                resolved, manifest = session.resolve(authored, 1280, 720, automatic=False)
                self.assertEqual(resolved["scenes"][0]["layout"], "statement")
                self.assertEqual(resolved["scenes"][1]["asset"], "sample.png")
                self.assertEqual(len(manifest["selections"]), 1)
                resolved, manifest = session.resolve(authored, 1280, 720, automatic=True)
                self.assertEqual(resolved["scenes"][0]["layout"], "media")
                self.assertEqual(len(manifest["selections"]), 2)
                missing = validate_storyboard({"title": "海洋", "scenes": [
                    {"title": "海", "narration": "海浪", "layout": "media", "asset_query": "海洋"},
                ]})
                fallback, manifest = session.resolve(missing, 1280, 720, automatic=True)
                self.assertEqual(fallback["scenes"][0]["layout"], "statement")
                self.assertEqual(len(manifest["unmatched"]), 1)
                with self.assertRaisesRegex(ValueError, "no material matched"):
                    session.resolve(missing, 1280, 720, automatic=False)


class ProviderTests(unittest.TestCase):
    def test_vision_api_sends_a_thumbnail_and_validates_tags(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.jpg"
            path.write_bytes(b"example")
            vision = APIVision(LLMSettings("http://example.com/v1", "vision-test"))
            with patch("src.materials.vision.complete", return_value='{"description":"城市街道","tags":["城市","street"]}') as call:
                result = vision.analyze(path)
            self.assertEqual(result["tags"], ["城市", "street"])
            messages = call.call_args.args[1]
            self.assertTrue(messages[1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_pexels_video_uses_current_endpoint_and_limits_resolution(self):
        provider = Pexels("test-key")
        video = {"id": 8, "width": 3840, "height": 2160, "duration": 8,
                 "url": "https://www.pexels.com/video/example-8/", "user": {"name": "Example"},
                 "video_files": [
                     {"width": 3840, "height": 2160, "file_type": "video/mp4", "link": "https://example.com/4k.mp4"},
                     {"width": 1920, "height": 1080, "file_type": "video/mp4", "link": "https://example.com/hd.mp4"},
                     {"width": 640, "height": 360, "file_type": "video/mp4", "link": "https://example.com/sd.mp4"},
                 ]}
        with patch.object(provider, "_get", return_value={"videos": [video]}) as request:
            self.assertEqual(provider.search("city", "video")[0]["duration"], 8)
            self.assertEqual(request.call_args.args[0], "/videos/search")
        self.assertEqual(provider._download_url(video, "video"), "https://example.com/hd.mp4")
    def test_pexels_search_download_and_attribution(self):
        photo = {"id": 7, "width": 1280, "height": 720, "url": "https://www.pexels.com/photo/example-7/",
                 "photographer": "Example", "alt": "Forest", "src": {"large2x": "https://images.pexels.com/example.jpg"}}
        provider = Pexels("test-key")
        with patch.object(provider, "_get", return_value={"photos": [photo]}) as request:
            result = provider.search("森林", "image", "landscape", 1)
            self.assertEqual(result[0]["author"], "Example")
            self.assertEqual(request.call_args.args[0], "/search")
        class Response(io.BytesIO):
            headers = {"Content-Length": "4"}
        with tempfile.TemporaryDirectory() as directory, patch.object(provider, "_get", return_value=photo), patch(
            "src.materials.stock.urlopen", return_value=Response(b"test")
        ) as download:
            path = provider.download(Path(directory), 7, "image", ["森林"])
            self.assertEqual(path.read_bytes(), b"test")
            source = json.loads(sidecar_path(path).read_text(encoding="utf-8"))["source"]
            self.assertEqual(source["provider"], "pexels")
            self.assertEqual(source["license_url"], "https://www.pexels.com/license/")
            self.assertNotIn("Authorization", download.call_args.args[0].headers)


if __name__ == "__main__":
    unittest.main()
