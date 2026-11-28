import json
import os
import tempfile
import threading
import unittest
import wave
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from src.audio.narration import SAMPLE_RATE
from src.editing.timeline import build_timeline
from src.planning.director import asset_catalog, compile_plan, plan_storyboard, script_units
from src.planning.llm import DirectorError, LLMSettings, parse_json_plan
from src.planning.storyboard import load_storyboard, split_narration, validate_storyboard
from src.rendering.scene_templates import render_visual

ROOT = Path(__file__).resolve().parents[1]
BRIEF = {"theme": "测试", "tone": "清晰", "audience": "创作者", "visual_style": "动态图形"}


def scene(ids, **kwargs):
    return {
        "unit_ids": ids, "layout": "statement", "title": "画面",
        "purpose": "说明", "visual_direction": "展示重点",
        "asset_keywords": [], "pace": "normal", "transition": "cut", **kwargs,
    }


@contextmanager
def model_server(replies):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, payload, self.headers.get("Authorization")))
            status, reply = replies[min(len(received) - 1, len(replies) - 1)]
            body = json.dumps({"choices": [{"message": {"content": json.dumps(reply)}, "finish_reason": "stop"}]}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", received
        finally:
            server.shutdown()
            worker.join()


class DirectorTests(unittest.TestCase):
    def test_legacy_json_and_offline_rule(self):
        legacy = load_storyboard(ROOT / "projects" / "demo" / "script.json")
        self.assertEqual(legacy["scenes"][0]["pace"], "normal")
        self.assertEqual(legacy["scenes"][0]["transition"], "cut")
        rule = plan_storyboard(ROOT / "projects" / "director_demo" / "script.txt", ROOT, "rule")
        self.assertEqual(rule["planner"]["engine"], "rule")
        self.assertIn("steps", [item["layout"] for item in rule["scenes"]])

    def test_narration_units_and_decimal_caption(self):
        parts = script_units(["第一句。第二句！", "第三句。"])
        self.assertEqual([item["id"] for item in parts], [1, 2, 3])
        self.assertEqual([item["text"] for item in parts], ["第一句。", "第二句！", "第三句。"])
        self.assertEqual(split_narration("数值3.5，合计1,200。"), ["数值3.5，", "合计1,200。"])
        long_text = "连续文本" * 120
        long_units = script_units([long_text])
        self.assertEqual("".join(unit["text"] for unit in long_units), long_text)
        self.assertTrue(all(len(unit["text"]) <= 180 for unit in long_units))

    def test_model_plan_cannot_omit_reorder_or_rewrite_source(self):
        units = script_units(["第一句。第二句。第三句。"])
        valid = {"brief": BRIEF, "scenes": [scene([1, 2], narration="ignored"), scene([3])]}
        result = compile_plan(valid, "主题", units, [], "test-model")
        self.assertEqual(result["scenes"][0]["narration"], "第一句。\n第二句。")
        for invalid in ([scene([2, 1]), scene([3])], [scene([1, 1, 3])], [scene([1])], [scene([True, 2, 3])]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                compile_plan({"brief": BRIEF, "scenes": invalid}, "主题", units, [], "test-model")

    def test_catalog_paths_and_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "project"
            source.mkdir()
            (source / "photo.jpg").touch()
            (source / "notes.txt").touch()
            (root / "assets" / "videos").mkdir(parents=True)
            (root / "assets" / "videos" / "clip.mp4").touch()
            catalog = asset_catalog(source, root)
            self.assertEqual(catalog, [{"path": "photo.jpg", "kind": "image"}, {"path": "videos/clip.mp4", "kind": "video"}])
            units = script_units(["看这里。"])
            valid = {"brief": BRIEF, "scenes": [scene([1], layout="media", asset="photo.jpg")]}
            self.assertEqual(compile_plan(valid, "主题", units, catalog, "test")["scenes"][0]["asset"], "photo.jpg")
            valid["scenes"][0]["asset"] = "../unknown.jpg"
            with self.assertRaisesRegex(ValueError, "catalog"):
                compile_plan(valid, "主题", units, catalog, "test")

    def test_http_director_retries_invalid_plan_and_receives_only_source_units(self):
        invalid = {"brief": BRIEF, "scenes": [scene([1])]}
        valid = {"brief": BRIEF, "scenes": [scene([1, 2], layout="number", value=3.5, unit="项", pace="fast")]}
        with tempfile.TemporaryDirectory() as directory, model_server([(200, invalid), (200, valid)]) as (url, received):
            root = Path(directory)
            script = root / "script.txt"
            script.write_text("主题\n第一句。数值3.5项。", encoding="utf-8")
            settings = LLMSettings(url, "test-model", "test-token")
            result = plan_storyboard(script, root, "llm", settings)
            self.assertEqual(result["planner"], {"engine": "llm", "model": "test-model"})
            self.assertEqual(result["scenes"][0]["narration"], "第一句。\n数值3.5项。")
            self.assertEqual(len(received), 2)
            path, payload, auth = received[0]
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(auth, "Bearer test-token")
            self.assertEqual(payload["model"], "test-model")
            self.assertEqual(payload["response_format"], {"type": "json_object"})
            request = json.loads(payload["messages"][1]["content"])
            self.assertEqual(request["narration_units"][1]["text"], "数值3.5项。")
            self.assertIn("Validation error", received[1][1]["messages"][-1]["content"])

    def test_auto_falls_back_and_llm_mode_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as directory, model_server([(503, {})]) as (url, received):
            root = Path(directory)
            script = root / "script.txt"
            script.write_text("主题\n第一句。", encoding="utf-8")
            settings = LLMSettings(url, "test-model", json_mode=False)
            with self.assertWarns(RuntimeWarning):
                result = plan_storyboard(script, root, "auto", settings)
            self.assertEqual(result["planner"]["engine"], "rule")
            self.assertNotIn("response_format", received[0][1])
            with self.assertRaisesRegex(DirectorError, "HTTP 503"):
                plan_storyboard(script, root, "llm", settings)
            with self.assertRaisesRegex(DirectorError, "VIDEO_LLM"):
                plan_storyboard(script, root, "llm", LLMSettings("", ""))

    def test_settings_from_env_and_json_fences(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "director.json"
            path.write_text(json.dumps({"model": "config-model", "base_url": "http://example.com/v1"}), encoding="utf-8")
            with patch.dict(os.environ, {"VIDEO_LLM_MODEL": "env-model", "VIDEO_LLM_API_KEY": "secret-placeholder"}, clear=True):
                settings = LLMSettings.from_file(path)
                self.assertEqual(settings.model, "env-model")
                self.assertNotIn("secret-placeholder", repr(settings))
            self.assertEqual(settings.endpoint(), "http://example.com/v1/chat/completions")
        self.assertEqual(parse_json_plan('```json\n{"scenes":[]}\n```'), {"scenes": []})


class TemplateTests(unittest.TestCase):
    def test_validation_rejects_bad_chart_points_and_media(self):
        base = {"title": "模板", "scenes": [{"title": "场景", "narration": "说明"}]}
        for extra in (
            {"layout": "bar_chart", "points": [{"label": "甲", "value": float("nan")}, {"label": "乙", "value": 2}]},
            {"layout": "number", "value": True},
            {"layout": "split", "assets": ["a.mp4"]},
            {"layout": "media", "asset": "wrong.exe"},
            {"layout": "timeline", "items": [{"label": "A"}, {"label": "B"}]},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_storyboard({"title": base["title"], "scenes": [{**base["scenes"][0], **extra}]})

    def test_chart_zero_negative_and_escaping(self):
        html = render_visual({"layout": "bar_chart", "points": [{"label": "<A>", "value": -10}, {"label": "B", "value": 5}]})
        self.assertIn("bar-fill negative", html)
        self.assertIn("&lt;A&gt;", html)
        self.assertNotIn("<A>", html)
        zero = render_visual({"layout": "bar_chart", "points": [{"label": "甲", "value": 0}, {"label": "乙", "value": 0}]})
        self.assertIn("top:50.000000%", zero)

    def test_pacing_affects_timing_while_captions_stay_aligned(self):
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory)
            source = build / "source.wav"
            with wave.open(str(source), "wb") as audio:
                audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
                audio.writeframes(bytes(SAMPLE_RATE * 2))
            storyboard = validate_storyboard({"title": "节奏", "scenes": [
                {"title": "快", "narration": "甲", "pace": "fast"},
                {"title": "慢", "narration": "乙", "pace": "slow"},
            ]})
            config = json.loads((ROOT / "config" / "defaults.json").read_text())
            segments = [[{"text": text, "path": str(source)}] for text in ("甲", "乙")]
            timeline = build_timeline(storyboard, segments, build, config)
            self.assertLess(timeline["scenes"][0]["duration"], timeline["scenes"][1]["duration"])
            for caption in timeline["captions"]:
                self.assertAlmostEqual(caption["end"] - caption["start"], 1)
            self.assertAlmostEqual(timeline["scenes"][1]["start"], timeline["scenes"][0]["duration"])


if __name__ == "__main__":
    unittest.main()
