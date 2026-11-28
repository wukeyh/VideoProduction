import copy
import json
import os
import tempfile
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from src.agents.repair import apply_repairs
from src.agents.reviewer import review_with_model
from src.agents.settings import load_agent_config
from src.agents.state import JobState
from src.agents.tools import ProductionTools, visual_range
from src.agents.writer import draft_script, source_narration
from src.materials.catalog import file_hash
from src.editing.tracks import build_visual_tracks
from src.planning.storyboard import validate_storyboard
from src.quality_check.audit import inspect_timeline, _audio_balance
from src.quality_check.speech import character_agreement
from src.rendering.render import find_tools


ROOT = Path(__file__).resolve().parents[1]


def sample_timeline(voice: Path) -> dict:
    scenes = validate_storyboard({"title": "Demo", "scenes": [
        {"title": "First example", "narration": "First", "transform": {"x": 700}, "layout": "media", "asset": "one.jpg"},
        {"title": "Second", "narration": "Second"},
    ]})["scenes"]
    timeline = {"schema_version": 2, "title": "Demo", "duration": 4, "width": 1280, "height": 720, "fps": 24,
                "scenes": [{**scene, "start": i * 2, "duration": 2} for i, scene in enumerate(scenes)],
                "captions": [{"start": .2, "end": 1.5, "text": "First", "timing_source": "sapi"},
                             {"start": 2.2, "end": 3.5, "text": "Second", "timing_source": "sapi"}]}
    timeline["tracks"] = build_visual_tracks(timeline) + [
        {"id": "narration", "kind": "audio", "role": "narration", "clips": [
            {"id": "voice-1", "type": "audio", "source": str(voice), "start": .2, "duration": 1.3, "text": "First"},
            {"id": "voice-2", "type": "audio", "source": str(voice), "start": 2.2, "duration": 1.3, "text": "Second"},
        ]},
        {"id": "music", "kind": "audio", "role": "music", "clips": []},
    ]
    return timeline


class AgentTests(unittest.TestCase):
    def test_checkpoint_resume_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "artifact.json"
            state = JobState(folder, {"name": "test"})
            calls = []

            def fail():
                calls.append("failed")
                raise RuntimeError("temporary problem")

            with self.assertRaises(RuntimeError):
                state.run_stage("voice", fail, [target], 1)
            resumed = JobState(folder)

            def finish():
                calls.append("done")
                target.write_text("{}", encoding="utf-8")

            resumed.run_stage("voice", finish, [target], 1)
            resumed.run_stage("voice", fail, [target], 1)
            self.assertEqual(calls, ["failed", "done"])
            self.assertEqual(resumed.data["stages"]["voice"]["attempts"], 2)
            target.write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Checkpoint changed"):
                resumed.run_stage("voice", finish, [target], 1)

    def test_repairs_are_bounded_and_partial(self):
        original = sample_timeline(Path("voice.wav"))
        repaired, changes = apply_repairs(original, [
            {"code": "overflow", "repair": {"action": "fit_scene", "target": "scene-01"}},
            {"code": "masking", "repair": {"action": "lower_background", "target": "music"}},
            {"code": "model", "repair": {"action": "shorten_title", "target": "scene-01", "value": "Fake"}},
            {"code": "model", "repair": {"action": "replace_asset", "target": "scene-01-asset-1", "value": "foreign.jpg"}},
        ], {})
        self.assertEqual([entry["action"] for entry in changes], ["fit_scene", "lower_background"])
        self.assertEqual(visual_range(original, repaired), (0, 48))
        self.assertEqual(repaired["tracks"][2]["clips"][0]["transform"]["x"], 0)
        self.assertEqual(repaired["tracks"][2]["clips"][0]["transform"].get("scale", 1), 1)
        self.assertEqual(original["tracks"][5], repaired["tracks"][5])
        self.assertEqual(original["tracks"][2]["clips"][0]["scene"]["narration"],
                         repaired["tracks"][2]["clips"][0]["scene"]["narration"])
        audio_only, _ = apply_repairs(original, [{"code": "peak", "repair": {"action": "limit_peak", "target": "audio"}}], {})
        self.assertIsNone(visual_range(original, audio_only))
        changed = copy.deepcopy(original)
        changed["tracks"][2]["clips"][0]["start"] = .1
        self.assertEqual(visual_range(original, changed), (0, 96))

    def test_source_and_caption_gate(self):
        policy = load_agent_config(ROOT)["quality"]
        with tempfile.TemporaryDirectory() as temporary:
            voice = Path(temporary) / "voice.wav"
            voice.touch()
            timeline = sample_timeline(voice)
            self.assertEqual(inspect_timeline(timeline, "FirstSecond", policy), [])
            timeline["tracks"][4]["clips"][0]["text"] = "Wrong"
            codes = {item["code"] for item in inspect_timeline(timeline, "FirstSecond", policy)}
            self.assertIn("source_integrity", codes)
            self.assertIn("caption_sync", codes)
            self.assertIn("caption_words", codes)

    def test_audio_masking_detected(self):
        try:
            ffmpeg, _ = find_tools(ROOT)
        except RuntimeError:
            self.skipTest("FFmpeg unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for name in ("narration", "music"):
                with wave.open(str(folder / f"{name}.wav"), "wb") as sound:
                    sound.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                    sound.writeframes((10000).to_bytes(2, "little", signed=True) * 32000)
            timeline = sample_timeline(folder / "narration.wav")
            metrics, problems = _audio_balance(ffmpeg, folder, timeline, load_agent_config(ROOT)["quality"])
            self.assertAlmostEqual(metrics["music"], 0, places=1)
            self.assertEqual(problems[0]["repair"]["action"], "lower_background")

    def test_model_review_multimodal_payload_and_repair_validation(self):
        requests = []
        answer = {"issues": [{"severity": "error", "target": "scene-01", "message": "Title too large",
                              "repair": {"action": "fit_scene", "target": "scene-01"}}]}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                response = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(response)

            def log_message(self, *_):
                pass

        with tempfile.TemporaryDirectory() as temporary, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                timeline = sample_timeline(Path("voice.wav"))
                # Review a single scene with a real HTTP request to the mock service.
                timeline["tracks"][2]["clips"] = timeline["tracks"][2]["clips"][:1]
                frame = Path(temporary) / "frame.jpg"
                frame.write_bytes(b"sample frame")
                config = load_agent_config(ROOT)
                config["review"]["mode"] = "model"
                config["review"]["vision"] = True
                with patch.dict(os.environ, {"VIDEO_REVIEW_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                                             "VIDEO_REVIEW_MODEL": "mock", "VIDEO_REVIEW_API_KEY": ""}):
                    report, issues = review_with_model(config, timeline, [{"scene_id": "scene-01", "path": str(frame)}], {}, [])
                    self.assertTrue(report["vision"])
                    self.assertEqual(issues[0]["repair"]["action"], "fit_scene")
                    content = requests[0]["messages"][1]["content"]
                    self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
                    answer["issues"][0]["repair"]["action"] = "run_shell"
                    with self.assertRaisesRegex(ValueError, "disallowed"):
                        review_with_model(config, timeline, [{"scene_id": "scene-01", "path": str(frame)}], {}, [])
            finally:
                server.shutdown()
                thread.join()

    def test_source_asset_mutation_blocks_render(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            voice = folder / "voice.wav"
            voice.write_bytes(b"speech")
            (folder / "one.jpg").write_bytes(b"image")
            tools = ProductionTools.__new__(ProductionTools)
            tools.script_dir, tools.root = folder, folder
            timeline = sample_timeline(voice)
            snapshot = {key: {"path": str(path.resolve()), "sha256": file_hash(path)}
                        for key, path in tools._sources(timeline).items()}
            tools.verify_sources(timeline, snapshot)
            (folder / "one.jpg").write_bytes(b"edited image")
            with self.assertRaisesRegex(RuntimeError, "Source media changed"):
                tools.verify_sources(timeline, snapshot)

    def test_topic_writer_preserves_generated_script_checkpoint(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                response = {"title": "Demo title", "paragraphs": ["First paragraph.", "Second paragraph."]}
                data = json.dumps({"choices": [{"message": {"content": json.dumps(response)}}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        with tempfile.TemporaryDirectory() as temporary, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                destination = Path(temporary) / "source.txt"
                with patch.dict(os.environ, {"VIDEO_LLM_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                                             "VIDEO_LLM_MODEL": "mock", "VIDEO_LLM_API_KEY": ""}):
                    draft_script(ROOT, "Demo topic", ["Source reference"], [], destination)
                self.assertEqual(source_narration(destination), "Firstparagraph.Secondparagraph.")
                payload = json.loads(requests[0]["messages"][1]["content"])
                self.assertEqual(payload["references"], ["Source reference"])
            finally:
                server.shutdown()
                worker.join()

    def test_speech_agreement_ignores_punctuation(self):
        self.assertEqual(character_agreement("Hello, World!", "hello world"), 1)
        self.assertLess(character_agreement("Hello world", "Something else"), .7)


if __name__ == "__main__":
    unittest.main()
