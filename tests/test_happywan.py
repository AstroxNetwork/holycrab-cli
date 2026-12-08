"""HappyWan estimates and paid creation share the same public request boundary."""
import os
import tempfile
import unittest
from unittest.mock import patch

from tests.test_cli import holycrab as cli
from holycrab_runtime import capabilities, generation, transport


MODELS = ("happywan", "happywan-prime")


def ref(role, asset_id):
    return {"type": role, "assetId": asset_id}


class HappyWanTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {
            "HOLYCRAB_CONFIG_DIR": home.name, "HOLYCRAB_API_KEY": "local-fixture",
            "HOLYCRAB_NO_UPDATE_CHECK": "1",
        })
        env.start()
        self.addCleanup(env.stop)

    def test_quote_create_and_retry(self):
        refs = [ref("reference_audio", "clip-b"), ref("reference_image", "scene-a")]
        route = "/api/tasks/happywan-generation"
        for model in MODELS:
            request = {"model": model, "resolution": "480p", "references": refs,
                       "referenceTaskType": "reference", "duration": 2, "audio": False}
            expected = dict(request, resolution="480P")
            responses = [(200, {"code": 200, "data": data}) for data in
                         ({"frozenCredit": 11}, {"uniqId": "taskresult", "step": 1})]
            with self.subTest(model=model), patch.object(transport, "send", side_effect=responses) as send:
                args = {"confirmed": True, "approved_credits": 11, "attempt_id": model}
                result = generation.create_generation("video", request, **args)
                self.assertEqual(result["taskId"], "taskresult")
                with self.assertRaisesRegex(SystemExit, "already exists"):
                    generation.create_generation("video", request, **args)
                self.assertEqual([(call.args[:2], call.kwargs["payload"]) for call in send.call_args_list], [
                    (("POST", route + "/freeze-credit"), expected), (("POST", route), expected)])

    def test_valid_modes(self):
        videos = [ref("reference_video", "v1"), ref("reference_video", "v2")]
        for payload in (
            {"prompt": "🌊" * 12500, "duration": 45},
            {"references": [ref("last_frame", "end")]},
            {"references": videos, "referenceTaskType": "edit", "ratio": "adaptive", "duration": -1},
            {"references": videos, "referenceTaskType": "extend", "ratio": "adaptive", "duration": 2},
            {"references": [ref(role, str(i)) for role, count in (
                ("reference_image", 50), ("reference_video", 10), ("reference_audio", 10)) for i in range(count)]},
        ):
            request = dict(payload, model=MODELS[0])
            self.assertEqual(capabilities.normalize_generation_request("video", request), request)

    def test_invalid_requests_stop_before_estimation(self):
        video = ref("reference_video", "v1")
        for payload in (
            {}, {"prompt": "🌊" * 12500 + "a"}, {"prompt": "scene", "duration": 1},
            {"prompt": "scene", "duration": 46}, {"prompt": "scene", "videoTaskType": "edit"},
            {"references": [ref("first_frame", "a"), video]},
            {"references": [ref("last_frame", "a"), ref("last_frame", "b")]},
            {"references": [video] * 11}, {"references": [ref("unknown", "a")]},
            {"references": [ref("reference_image", "https://example.invalid/img.png")]},
            {"references": [ref("reference_audio", "data:audio/wav;base64,YQ==")]},
            {"references": [video], "referenceTaskType": "extend", "ratio": "16:9"},
            {"references": [video], "referenceTaskType": "edit", "ratio": "adaptive", "duration": 2},
        ):
            with self.subTest(fields=list(payload)), patch.object(transport, "send") as send:
                with self.assertRaises(SystemExit):
                    generation.estimate_generation("video", dict(payload, model=MODELS[1]))
                send.assert_not_called()
