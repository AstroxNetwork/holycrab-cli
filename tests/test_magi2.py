"""Magi-2's CLI selector, ordered references and approval are shared by both requests."""
import os
import tempfile
import unittest
from unittest.mock import patch

from tests.test_cli import holycrab as cli
from holycrab_runtime import generation, transport


def ref(kind, asset):
    return {"type": kind, "assetId": asset}


def ok(data):
    return 200, {"code": 200, "data": data}


class Magi2Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {"HOLYCRAB_CONFIG_DIR": directory.name,
                                      "HOLYCRAB_NO_UPDATE_CHECK": "1", "HOLYCRAB_API_KEY": "fixture-only"})
        env.start()
        self.addCleanup(env.stop)
        self.request = {"model": "magi-2", "prompt": "A bird takes flight"}

    def test_text_defaults_and_model_capabilities(self):
        model = cli.find_model("magi-2")
        self.assertEqual(model["kind"], "video")
        self.assertEqual(model["referenceLimits"], {"images": 10, "videos": 5})
        with patch.object(transport, "send", return_value=ok({"frozenCredit": 7})) as send:
            result = generation.create_generation("video", self.request, confirmed=False)
            self.assertTrue(result["confirmationRequired"])
            self.assertEqual(result["estimate"]["frozenCredit"], 7)
            send.assert_called_once_with("POST", "/api/tasks/sand-generation/freeze-credit",
                                         payload={"prompt": "A bird takes flight", "duration": 5,
                                                  "aspectRatio": "16:9", "references": []})

    def test_quote_and_create_preserve_interleaved_references(self):
        references = [ref("video", "clip"), ref("image", "one"), ref("video", "two")]
        request = dict(self.request, prompt="A bird takes flight @Video1 @Image1 @Video2", duration=8, aspectRatio="9:16", references=references,
                       generateAudio=False, enhancePrompt=True, seed=0)
        expected = {key: value for key, value in request.items() if key != "model"}
        with patch.object(transport, "send", side_effect=[ok({"frozenCredit": 11}), ok({"uniqId": "abc123"})]) as send:
            options = {"confirmed": True, "approved_credits": 11, "attempt_id": "magi-session"}
            result = generation.create_generation("video", request, **options)
            self.assertEqual(result["taskId"], "abc123")
            with self.assertRaisesRegex(SystemExit, "already exists"):
                generation.create_generation("video", request, **options)
            self.assertEqual([(c.args, c.kwargs["payload"]) for c in send.call_args_list], [
                (("POST", "/api/tasks/sand-generation/freeze-credit"), expected),
                (("POST", "/api/tasks/sand-generation"), expected),
            ])
        self.assertEqual(request["model"], "magi-2")

    def test_stale_quote_stops_before_create(self):
        with patch.object(transport, "send", return_value=ok({"frozenCredit": 15})) as send:
            with self.assertRaisesRegex(ValueError, "Credit estimate changed"):
                generation.create_generation("video", self.request, confirmed=True, approved_credits=10)
            self.assertEqual(send.call_count, 1)

    def test_legacy_ids_and_matching_aliases(self):
        ordered = [ref("video", "v1"), ref("image", "i1")]
        for args, expected in (
            ({"imageAssetIds": ["i1"], "videoAssetIds": ["v1"]}, list(reversed(ordered))),
            ({"references": ordered, "imageAssetIds": ["i1"], "videoAssetIds": ["v1"]}, ordered),
        ):
            with self.subTest(args=args):
                normalized = cli.normalize_generation_request("video", dict(self.request, **args))
                self.assertEqual(normalized["references"], expected)
                self.assertNotIn("imageAssetIds", normalized)
                self.assertNotIn("videoAssetIds", normalized)

    def test_shape_errors_stop_before_quote(self):
        cases = [
            {"prompt": " "}, {"prompt": "🌄" * 15001}, {"duration": 0}, {"duration": True},
            {"aspectRatio": "adaptive"}, {"aspectRatio": "1:0"}, {"aspectRatio": "123456:1"},
            {"seed": -2}, {"seed": 4294967296}, {"enhancePrompt": 0}, {"generateAudio": 1},
            {"imageAssetIds": ["a"] * 11}, {"videoAssetIds": ["b"] * 6},
            {"references": [ref("audio", "x")]}, {"references": [ref("video", "https://example.org/v.mp4")]},
            {"references": [ref("image", " ")]}, {"references": [], "imageAssetIds": ["x"]},
            {"references": [ref("image", "x")], "imageAssetIds": ["y"]},
            {"firstFrameAssetId": "a"}, {"resolution": "720p"}, {"audioAssetIds": []},
        ]
        with patch.object(transport, "send") as send:
            for case in cases:
                with self.subTest(fields=list(case)), self.assertRaises(SystemExit):
                    generation.estimate_generation("video", dict(self.request, **case))
            send.assert_not_called()

    def test_inclusive_boundaries(self):
        refs = [ref("image", "i")] * 10 + [ref("video", "v")] * 5
        for seed in (-1, 4294967295):
            request = dict(self.request, prompt="🌄" * 15000, aspectRatio="12345:1", duration=1,
                           references=refs, seed=seed)
            self.assertEqual(cli.normalize_generation_request("video", request), request)
