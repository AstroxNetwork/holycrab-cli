"""v0.12.0 model additions, account-scoped capability narrowing, H3 Upscale and task mode projection."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_cli import holycrab as cli
from holycrab_runtime import capabilities as caps, downloads, generation, presentation, tasks, transport

SEEDANCE_26 = "dreamina-seedance-2-6-261215"
SEEDANCE_26_FLASH = "dreamina-seedance-2-6-flash-261215"
SEEDANCE_25 = "dreamina-seedance-2-5-260628"
MINIMAX_OLARES = "minimax-olares"
H3_UPSCALE = "holycrab-h3-upscale"


def ok(data):
    return 200, {"code": 200, "data": data}


class Release0120Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        env = patch.dict(
            os.environ,
            {
                "HOLYCRAB_CONFIG_DIR": temporary.name,
                "HOLYCRAB_API_KEY": "fixture-0120",
                "HOLYCRAB_NO_UPDATE_CHECK": "1",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_seedance_26_is_first_default_video_model_and_enforces_rules(self):
        video_models = [row for row in caps.all_models() if row["kind"] == "video"]
        self.assertEqual(video_models[0]["id"], SEEDANCE_26)
        spec = caps.find_model(SEEDANCE_26)
        self.assertEqual(spec["resolutions"], ["720p", "1080p", "4k"])
        self.assertFalse(spec["draftSupported"])
        self.assertEqual(spec["referenceLimits"]["images"], 30)
        self.assertEqual(spec["referenceLimits"]["videos"], 10)
        self.assertEqual(spec["referenceLimits"]["audio"], 10)
        self.assertEqual(spec["referenceLimits"]["total"], 50)

        for mode in ("reference", "frames", "edit", "extend"):
            request = {
                "model": SEEDANCE_26,
                "prompt": "sunlit table",
                "duration": -1 if mode == "edit" else 5,
                "resolution": "720p",
                "videoTaskType": mode,
            }
            if mode == "frames":
                request["firstFrameAssetId"] = "img1"
            if mode in ("edit", "extend"):
                request["sourceVideoAssetId"] = "vid1"
            normalized = caps.normalize_generation_request("video", request)
            self.assertTrue(normalized["generateAudio"])
            self.assertEqual(normalized["model"], SEEDANCE_26)

        ratio_norm = caps.normalize_generation_request(
            "video",
            {"model": SEEDANCE_26, "prompt": "sunlit table", "duration": 5, "resolution": "1080p", "ratio": "source"},
        )
        self.assertEqual(ratio_norm["ratio"], "adaptive")

        for bad in (
            {"resolution": "480p"},
            {"draft": True},
            {"duration": 3},
            {"duration": 31},
            {"videoTaskType": "edit", "sourceVideoAssetId": "vid1", "duration": 5},
        ):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                caps.normalize_generation_request(
                    "video",
                    {"model": SEEDANCE_26, "prompt": "sunlit table", "duration": 5, "resolution": "720p", **bad},
                )

    def test_seedance_26_flash_is_second_video_model_and_enforces_rules(self):
        video_models = [row for row in caps.all_models() if row["kind"] == "video"]
        self.assertEqual(video_models[1]["id"], SEEDANCE_26_FLASH)
        spec = caps.find_model(SEEDANCE_26_FLASH)
        self.assertEqual(spec["resolutions"], ["480p", "720p", "1080p"])
        self.assertFalse(spec["draftSupported"])
        self.assertEqual(spec["referenceLimits"]["images"], 10)
        self.assertEqual(spec["referenceLimits"]["videos"], 5)
        self.assertEqual(spec["referenceLimits"]["audio"], 5)
        self.assertEqual(spec["referenceLimits"]["total"], 20)

        for mode in ("reference", "frames", "edit", "extend"):
            request = {
                "model": SEEDANCE_26_FLASH,
                "prompt": "sunlit table",
                "duration": -1 if mode == "edit" else 5,
                "resolution": "480p",
                "videoTaskType": mode,
            }
            if mode == "frames":
                request["firstFrameAssetId"] = "img1"
            if mode in ("edit", "extend"):
                request["sourceVideoAssetId"] = "vid1"
            normalized = caps.normalize_generation_request("video", request)
            self.assertTrue(normalized["generateAudio"])
            self.assertEqual(normalized["model"], SEEDANCE_26_FLASH)

        ratio_norm = caps.normalize_generation_request(
            "video",
            {"model": SEEDANCE_26_FLASH, "prompt": "sunlit table", "duration": 5, "resolution": "1080p", "ratio": "source"},
        )
        self.assertEqual(ratio_norm["ratio"], "adaptive")

        for bad in (
            {"resolution": "4k"},
            {"draft": True},
            {"duration": 3},
            {"duration": 31},
            {"videoTaskType": "edit", "sourceVideoAssetId": "vid1", "duration": 5},
        ):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                caps.normalize_generation_request(
                    "video",
                    {"model": SEEDANCE_26_FLASH, "prompt": "sunlit table", "duration": 5, "resolution": "720p", **bad},
                )

        with patch.object(
            transport,
            "send",
            side_effect=[ok({"frozenCredit": 21}), ok({"uniqId": "task0121", "step": 1})],
        ) as send:
            result = generation.create_generation(
                "video",
                {"model": SEEDANCE_26_FLASH, "prompt": "crab dash", "duration": 4, "resolution": "480p"},
                confirmed=True,
                approved_credits=21,
            )
            self.assertEqual(result["taskId"], "task0121")
            expected = {
                "model": SEEDANCE_26_FLASH,
                "prompt": "crab dash",
                "duration": 4,
                "resolution": "480p",
                "generateAudio": True,
            }
            self.assertEqual(
                [(c.args[:2], c.kwargs["payload"]) for c in send.call_args_list],
                [
                    (("POST", "/api/tasks/generation/freeze-credit"), expected),
                    (("POST", "/api/tasks/generation"), expected),
                ],
            )

    def test_seedance_26_and_minimax_olares_estimate_and_create_exact_payloads(self):
        cases = [
            (
                {"model": SEEDANCE_26, "prompt": "crab walk", "duration": 5, "resolution": "4k"},
                {"model": SEEDANCE_26, "prompt": "crab walk", "duration": 5, "resolution": "4k", "generateAudio": True},
                "/api/tasks/generation",
            ),
            (
                {"model": MINIMAX_OLARES, "prompt": "ocean breeze", "duration": 8, "ratio": "16:9"},
                {"model": MINIMAX_OLARES, "prompt": "ocean breeze", "duration": 8, "ratio": "16:9"},
                "/api/tasks/minimax-generation",
            ),
        ]
        for request, expected_payload, route in cases:
            with self.subTest(model=request["model"]), patch.object(
                transport,
                "send",
                side_effect=[ok({"frozenCredit": 12}), ok({"uniqId": "task0120", "step": 1})],
            ) as send:
                result = generation.create_generation("video", request, confirmed=True, approved_credits=12)
                self.assertEqual(result["taskId"], "task0120")
                self.assertEqual(
                    [(c.args[:2], c.kwargs["payload"]) for c in send.call_args_list],
                    [
                        (("POST", route + "/freeze-credit"), expected_payload),
                        (("POST", route), expected_payload),
                    ],
                )

    def test_minimax_olares_rejects_unsupported_fields(self):
        for bad in (
            {"resolution": "720p"},
            {"firstFrameAssetId": "img1"},
            {"referenceImageAssetIds": ["img1"]},
            {"duration": 3},
            {"duration": 16},
            {"ratio": "adaptive"},
        ):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                caps.normalize_generation_request(
                    "video",
                    {"model": MINIMAX_OLARES, "prompt": "ocean", "duration": 6, "ratio": "16:9", **bad},
                )

    def test_h3_upscale_request_submit_fetch_normalize_and_download(self):
        request = {
            "model": H3_UPSCALE,
            "videoAssetId": "vid_123",
            "scale": 2,
            "crf": 18,
            "project": "demo",
            "force": True,
        }
        expected_wire = {"videoAssetId": "vid_123", "scale": 2, "crf": 18, "project": "demo", "force": True}
        h3_task_id = "h3_upscale-task_0120"
        with patch.object(
            transport,
            "send",
            side_effect=[ok({"frozenCredit": 7}), ok({"task_id": h3_task_id, "status": "queued"})],
        ) as send:
            result = generation.create_generation("video", request, confirmed=True, approved_credits=7)
            self.assertEqual(result["taskId"], h3_task_id)
            self.assertEqual(
                [(c.args[:2], c.kwargs["payload"]) for c in send.call_args_list],
                [
                    (("POST", "/api/tasks/holycrab-h3/upscale/freeze-credit"), expected_wire),
                    (("POST", "/api/tasks/holycrab-h3/upscale"), expected_wire),
                ],
            )

        for bad in (
            {"videoAssetId": ""},
            {"videoAssetId": "vid_123", "scale": 4},
            {"videoAssetId": "vid_123", "crf": 13},
            {"videoAssetId": "vid_123", "crf": 29},
        ):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                caps.normalize_generation_request("video", {"model": H3_UPSCALE, **bad})

        self.assertEqual(presentation.public_task_id(h3_task_id), h3_task_id)
        with self.assertRaises(ValueError):
            presentation.public_task_id("bad/id")

        h3_raw = {
            "task_id": h3_task_id,
            "status": "completed",
            "file": "https://cdn.example.com/upscaled.mp4?sig=secret",
            "error": "",
        }
        with patch.object(
            transport,
            "send",
            side_effect=[(404, {"code": 404, "message": "not found"}), ok(h3_raw)],
        ) as send:
            status, response = tasks.fetch_task(h3_task_id)
            self.assertEqual(status, 200)
            self.assertEqual(send.call_args_list[0].args[:2], ("GET", f"/api/tasks/{h3_task_id}"))
            self.assertEqual(send.call_args_list[1].args[:2], ("GET", f"/api/tasks/holycrab-h3/tasks/{h3_task_id}"))
            data = response["data"]
            self.assertEqual(data["taskId"], h3_task_id)
            self.assertEqual(data["model"], H3_UPSCALE)
            self.assertEqual(data["step"], 2)
            self.assertEqual(data["videoUrl"], "https://cdn.example.com/upscaled.mp4?sig=secret")

        class _FakeDownload:
            status = 200
            headers = {"Content-Length": "8"}

            def __init__(self):
                self._chunks = [b"mp4bytes", b""]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _size):
                return self._chunks.pop(0) if self._chunks else b""

        with tempfile.TemporaryDirectory() as out_dir:
            target = Path(out_dir) / "upscaled.mp4"
            with patch.object(tasks, "fetch_task", return_value=(200, {"code": 200, "data": presentation.normalize_h3_upscale_task(h3_raw)})), \
                 patch.object(transport, "validate_download_url", side_effect=lambda url: url), \
                 patch.object(transport, "open_download", return_value=_FakeDownload()):
                downloaded = downloads.download_task(h3_task_id, str(target))
                self.assertEqual(Path(downloaded["output"]).read_bytes(), b"mp4bytes")

    def test_account_capabilities_narrow_only_and_filter_disabled_models(self):
        account_payload = {
            "disabled_models": [MINIMAX_OLARES, "wan2.7-i2v"],
            "model_capabilities": {
                SEEDANCE_25: {
                    "resolutions": ["480p", "720p", "8k"],
                    "minDuration": 6,
                    "maxDuration": 12,
                    "edit": False,
                    "extend": False,
                    "draft": False,
                    "maxImages": 9,
                    "maxVideos": 3,
                    "maxAudios": 2,
                    "maxAudioDuration": 15,
                },
                SEEDANCE_26: {
                    "resolutions": ["480p", "720p", "1080p", "4k"],
                    "minDuration": 1,
                    "maxDuration": 99,
                    "maxImages": 99,
                },
            },
        }
        with patch.object(tasks, "query_account", return_value=(200, {"code": 200, "data": account_payload}, account_payload)):
            snapshot = caps.capability_snapshot()
        by_id = {m["id"]: m for m in snapshot["models"]}
        self.assertNotIn(MINIMAX_OLARES, by_id)
        self.assertNotIn("wan-2.7-i2v", by_id)
        self.assertIn(SEEDANCE_26, by_id)

        s25 = by_id[SEEDANCE_25]
        self.assertEqual(s25["resolutions"], ["480p", "720p"])
        self.assertEqual(s25["requestSchema"]["properties"]["resolution"]["enum"], ["480p", "720p"])
        self.assertEqual(s25["durationSeconds"], {"min": 6, "max": 12})
        self.assertEqual(s25["taskTypes"], ["reference", "frames"])
        self.assertEqual(s25["requestSchema"]["properties"]["videoTaskType"]["enum"], ["reference", "frames"])
        self.assertFalse(s25["draftSupported"])
        self.assertNotIn("finalRequestSchema", s25)
        self.assertEqual(s25["referenceLimits"]["images"], 9)
        self.assertEqual(s25["referenceLimits"]["videos"], 3)
        self.assertEqual(s25["referenceLimits"]["audio"], 2)
        self.assertEqual(s25["referenceLimits"]["combinedAudioSeconds"], 15)

        # Account overrides must NEVER broaden bundled capabilities.
        s26 = by_id[SEEDANCE_26]
        self.assertEqual(s26["resolutions"], ["720p", "1080p", "4k"])
        self.assertEqual(s26["durationSeconds"], {"min": 4, "max": 30})
        self.assertEqual(s26["referenceLimits"]["images"], 30)

        with patch.object(tasks, "query_account", return_value=(401, {"code": 401}, None)):
            with self.assertRaisesRegex(ValueError, "holycrab setup"):
                caps.capability_snapshot()

    def test_task_mode_projection_across_video_image_audio_and_single_mode_models(self):
        cases = [
            (
                {"uniqId": "t1", "taskType": "VIDEO", "model": SEEDANCE_26, "step": 2,
                 "request": json.dumps({"model": SEEDANCE_26, "firstFrameAssetId": "img1"})},
                {"generationMode": "frames", "videoTaskType": "frames"},
            ),
            (
                {"uniqId": "t2", "taskType": "VIDEO", "model": SEEDANCE_26, "step": 2,
                 "request": json.dumps({"model": SEEDANCE_26, "sourceVideoAssetId": "vid1", "duration": -1})},
                {"generationMode": "edit", "videoTaskType": "edit"},
            ),
            (
                {"uniqId": "t3", "taskType": "VIDEO", "model": SEEDANCE_26, "step": 2,
                 "request": json.dumps({"model": SEEDANCE_26, "sourceVideoAssetId": "vid1", "duration": 5})},
                {"generationMode": "extend", "videoTaskType": "extend"},
            ),
            (
                {"uniqId": "t4", "taskType": "VIDEO", "model": SEEDANCE_26, "step": 2, "audioOperation": None,
                 "request": {"model": SEEDANCE_26, "prompt": "hi", "duration": 4, "resolution": "720p"}},
                {"generationMode": "reference", "videoTaskType": "reference"},
            ),
            (
                {"uniqId": "t5", "taskType": "IMAGE", "model": "kling-image-o3", "step": 2,
                 "request": json.dumps({"mode": "series"})},
                {"generationMode": "series"},
            ),
            (
                {"uniqId": "t6", "taskType": "AUDIO", "model": "seed-audio-1.5", "step": 2,
                 "audioOperation": "t2a"},
                {"generationMode": "t2a"},
            ),
            (
                {"uniqId": "t7", "taskType": "VIDEO", "model": MINIMAX_OLARES, "step": 2,
                 "request": json.dumps({"model": MINIMAX_OLARES, "prompt": "waves"})},
                {},
            ),
            (
                {"uniqId": "t8", "taskType": "VIDEO", "model": H3_UPSCALE, "step": 2,
                 "request": json.dumps({"videoAssetId": "vid1", "scale": 1.5})},
                {"scale": 1.5},
            ),
        ]
        for raw, expected in cases:
            with self.subTest(task=raw["uniqId"]):
                projected = presentation.public_task_data(raw)
                for key in ("generationMode", "videoTaskType", "scale"):
                    if key in expected:
                        self.assertEqual(projected.get(key), expected[key])
                    else:
                        self.assertNotIn(key, projected)

    def test_v0120_guidance_and_release_notes_cover_recent_rules(self):
        root = Path(__file__).resolve().parents[1]
        api_doc = (root / "holycrab/references/api.md").read_text(encoding="utf-8")
        skill_doc = (root / "holycrab/SKILL.md").read_text(encoding="utf-8")
        release_note = (root / ".github/releases/v0.12.0.md").read_text(encoding="utf-8")
        for needle in (SEEDANCE_26, MINIMAX_OLARES, H3_UPSCALE, "model_capabilities", "generationMode", "30"):
            self.assertIn(needle, api_doc)
        self.assertIn("30", skill_doc)
        self.assertIn("Seedance 2.6", release_note)
        self.assertEqual(cli.VERSION, "0.12.2")


if __name__ == "__main__":
    unittest.main()
