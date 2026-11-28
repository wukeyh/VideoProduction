import array
import copy
import json
import math
import tempfile
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from src.audio.cosyvoice import speak_cosyvoice
from src.audio.mixer import render_audio_mix
from src.audio.planning import nearest_beat
from src.editing.tracks import build_visual_tracks, load_timeline, validate_timeline
from src.planning.storyboard import validate_storyboard
from src.rendering.render import find_tools
from src.subtitles.timing import word_timings


ROOT = Path(__file__).resolve().parents[1]


class EditingTests(unittest.TestCase):
    def timeline(self):
        storyboard = validate_storyboard({"title": "Editing", "scenes": [
            {"title": "First", "narration": "First", "layout": "media", "asset": "video.mp4",
             "media_edits": [{"keyframes": [{"at": 0, "scale": 1}, {"at": 1, "scale": 1.1}]}]},
            {"title": "Second", "narration": "Second", "transition": "crossfade",
             "overlays": [{"type": "text", "text": "Overlay", "at": 0.25}]},
        ]})
        timeline = {"schema_version": 2, "title": "Editing", "width": 1280, "height": 720, "fps": 24,
                    "duration": 4, "scenes": [{**scene, "start": index * 2, "duration": 2}
                                              for index, scene in enumerate(storyboard["scenes"])],
                    "captions": [{"start": 0.2, "end": 1.5, "text": "First"}]}
        timeline["tracks"] = build_visual_tracks(timeline)
        return timeline

    def test_transition_and_keyframe_overlap(self):
        timeline = validate_timeline(self.timeline())
        graphics = timeline["tracks"][2]["clips"]
        outgoing = graphics[0]["transition_out"]["duration"]
        self.assertAlmostEqual(graphics[0]["duration"], 2 + outgoing)
        self.assertEqual(graphics[1]["transition_in"], graphics[0]["transition_out"])
        self.assertEqual(timeline["tracks"][0]["clips"][0]["keyframes"][-1]["time"], 2 + outgoing)
        self.assertEqual(timeline["tracks"][3]["clips"][0]["start"], 2.5)

    def test_reloaded_edits_and_validation(self):
        data = self.timeline()
        clip = data["tracks"][4]["clips"][0]
        clip.update(start=0.5, text="Edited")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeline.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            timeline = load_timeline(path, Path(folder))
            self.assertEqual(timeline["captions"][0]["start"], 0.5)
            self.assertEqual(timeline["captions"][0]["text"], "Edited")
            self.assertEqual("".join(word["text"] for word in timeline["captions"][0]["words"]), "Edited")
        bad = copy.deepcopy(data)
        bad["tracks"][0]["clips"][0]["id"] = "../outside"
        with self.assertRaises(ValueError):
            validate_timeline(bad)
        bad = copy.deepcopy(data)
        bad["tracks"][3]["clips"][0]["color"] = "invalid"
        with self.assertRaises(ValueError):
            validate_timeline(bad)

    def test_word_alignment_and_beats(self):
        words, source = word_timings("One two.", 2, [{"position": 4, "seconds": 1}], "sapi", ["two"])
        self.assertEqual(source, "sapi")
        word = next(word for word in words if word["text"] == "two")
        self.assertEqual(word["start"], 1)
        self.assertTrue(word["emphasis"])
        plan = {"beats": [0.5, 1.5, 2.5], "music_period": 3,
                "music": {"source_start": 1, "loop": True},
                "config": {"beat_sync": {"max_shift": 0.2}}}
        self.assertAlmostEqual(nearest_beat(plan, 2.55, 2), 2.5)

    def test_mixer_and_cosyvoice_mock(self):
        try:
            ffmpeg, _ = find_tools(ROOT)
        except RuntimeError:
            self.skipTest("FFmpeg unavailable")
        received = {}
        pcm = array.array("h", (round(10000 * math.sin(2 * math.pi * 440 * n / 22050)) for n in range(22050))).tobytes()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received["path"] = self.path
                received["data"] = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                self.send_response(200)
                self.end_headers()
                self.wfile.write(pcm)

            def log_message(self, *_):
                pass

        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                build = Path(folder)
                speech = build / "speech.wav"
                speak_cosyvoice("Hello", {"base_url": f"http://127.0.0.1:{server.server_port}",
                    "mode": "instruct", "speaker": "Demo", "emotion": "Happy", "sample_rate": 22050},
                    speech, ffmpeg)
                self.assertEqual(received["path"], "/inference_instruct")
                self.assertEqual(received["data"]["instruct_text"], ["Happy"])
                with wave.open(str(speech), "rb") as wav:
                    self.assertEqual(wav.getframerate(), 24000)
                    self.assertEqual(wav.getnframes(), 24000)
                timeline = {"duration": 2, "tracks": [
                    {"id": "voice", "kind": "audio", "role": "narration", "clips": [
                        {"source": str(speech), "start": .5, "duration": 1}]},
                    {"id": "music", "kind": "audio", "role": "music", "clips": [
                        {"source": str(speech), "start": 0, "duration": 2, "loop": True}]},
                ]}
                mix, stems = render_audio_mix(timeline, build, ffmpeg)
                self.assertEqual(set(stems), {"narration", "music"})
                with wave.open(str(mix), "rb") as wav:
                    self.assertEqual(wav.getnframes(), 96000)
                    self.assertEqual(wav.getnchannels(), 2)
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
