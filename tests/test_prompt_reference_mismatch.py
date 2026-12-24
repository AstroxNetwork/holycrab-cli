from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "holycrab/scripts"))

import holycrab_cli as cli
from holycrab_runtime import mcp, workflows


def ok(data: object) -> tuple[int, dict]:
    return 200, {"code": 0, "data": data}


class PromptReferenceMismatchUnitTests(unittest.TestCase):
    def test_video_reference_matching_with_duplicates_and_multilingual_tokens(self) -> None:
        payload = {
            "model": "dreamina-seedance-2-5-260628",
            "prompt": "从 @图片1 切换到 @Image2，再回到 (Image 1)，动作参考 @视频1，配乐 @Audio1",
            "imageAssetIds": ["img1", "img2"],
            "videoAssetIds": ["vid1"],
            "audioAssetIds": ["aud1"],
        }
        self.assertIsNone(cli.detect_prompt_reference_mismatch("video", payload))

    def test_detects_missing_zero_and_out_of_range_across_all_three_kinds(self) -> None:
        payload = {
            "model": "dreamina-seedance-2-5-260628",
            "prompt": "只提了 @图片1 和 @图片4，还提了 @视频2",
            "imageAssetIds": ["img1", "img2", "img3"],
            "videoAssetIds": [],
            "audioAssetIds": ["aud1"],
        }
        mismatch = cli.detect_prompt_reference_mismatch("video", payload)
        self.assertIsNotNone(mismatch)
        by_kind = {item["kind"]: item for item in mismatch["items"]}
        self.assertEqual(by_kind["image"]["missingIndices"], [2, 3])
        self.assertEqual(by_kind["image"]["outOfRangeIndices"], [4])
        self.assertEqual(by_kind["video"]["selectedCount"], 0)
        self.assertEqual(by_kind["video"]["outOfRangeIndices"], [2])
        self.assertEqual(by_kind["audio"]["missingIndices"], [1])

    def test_skips_non_reference_modes(self) -> None:
        cases = [
            ("video", {"model": "dreamina-seedance-2-5-260628", "prompt": "smooth pan", "videoTaskType": "frames", "firstFrameAssetId": "img1"}),
            ("video", {"model": "dreamina-seedance-2-5-260628", "prompt": "smooth pan", "firstFrameAssetId": "img1", "lastFrameAssetId": "img2"}),
            ("video", {"model": "dreamina-seedance-2-5-260628", "prompt": "make brighter", "videoTaskType": "edit", "imageAssetIds": ["img1"]}),
            ("video", {"model": "dreamina-seedance-2-5-260628", "prompt": "continue", "videoTaskType": "extend", "imageAssetIds": ["img1"]}),
            ("video", {"sourceDraftTaskUniqId": "draft123", "resolution": "720p"}),
            ("video", {"model": "holycrab-h3-upscale", "videoAssetId": "vid1", "scale": 2}),
            ("image", {"model": "gemini-nano-banana-3", "mode": "upscale", "imageAssetIds": ["img1"]}),
            ("image", {"model": "gemini-nano-banana-3", "mode": "layers_png", "imageAssetIds": ["img1"]}),
            ("audio", {"model": "seed-audio-1.5", "operation": "video_translation", "sourceVideoAssetId": "vid1", "referenceAudioAssetIds": ["aud1"]}),
        ]
        for kind, payload in cases:
            with self.subTest(kind=kind, payload=payload):
                self.assertIsNone(cli.detect_prompt_reference_mismatch(kind, payload))

    def test_checks_image_audio_magi_and_kling_named_references(self) -> None:
        img_mismatch = cli.detect_prompt_reference_mismatch(
            "image",
            {"model": "seedream-5-0-lite-260128", "prompt": "render @图片1", "imageAssetIds": ["i1", "i2"]},
        )
        self.assertEqual(img_mismatch["items"][0]["missingIndices"], [2])

        audio15_mismatch = cli.detect_prompt_reference_mismatch(
            "audio",
            {
                "model": "seed-audio-1.5",
                "operation": "generate",
                "textPrompt": "hello world",
                "referenceAudioAssetIds": ["a1"],
            },
        )
        self.assertEqual(audio15_mismatch["items"][0]["kind"], "audio")
        self.assertEqual(audio15_mismatch["items"][0]["missingIndices"], [1])

        audio10_mismatch = cli.detect_prompt_reference_mismatch(
            "audio",
            {
                "textPrompt": "narrate @音频1",
                "references": [
                    {"assetId": "a1", "type": "audio"},
                    {"assetId": "i1", "type": "image"},
                ],
            },
        )
        self.assertEqual(audio10_mismatch["items"][0]["kind"], "image")

        magi_mismatch = cli.detect_prompt_reference_mismatch(
            "video",
            {
                "model": "magi-2",
                "prompt": "follow @图片1",
                "references": [{"role": "image", "assetId": "i1"}, {"role": "video", "assetId": "v1"}],
            },
        )
        self.assertEqual(magi_mismatch["items"][0]["kind"], "video")

        kling_ok = cli.detect_prompt_reference_mismatch(
            "video",
            {
                "model": "kling-3.0-omni",
                "prompt": "<<<hero>>> walks into the café",
                "references": [
                    {"id": "first", "type": "first_frame", "assetId": "i1"},
                    {"id": "hero", "type": "refer_image", "assetId": "i2"},
                ],
            },
        )
        self.assertIsNone(kling_ok)

        kling_mismatch = cli.detect_prompt_reference_mismatch(
            "video",
            {
                "model": "kling-3.0-omni",
                "prompt": "<<<ghost>>> walks",
                "references": [{"id": "hero", "type": "refer_image", "assetId": "i2"}],
            },
        )
        self.assertEqual(kling_mismatch["items"][0]["missingIds"], ["hero"])
        self.assertEqual(kling_mismatch["items"][0]["unknownIds"], ["ghost"])


class PromptReferenceMismatchFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(
            os.environ,
            {
                "HOLYCRAB_CONFIG_DIR": str(Path(self.tmp.name) / "config"),
                "HOLYCRAB_API_KEY": "hc_test_mismatch_only",
                "HOLYCRAB_NO_UPDATE_CHECK": "1",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def _video_payload(self, prompt: str) -> dict:
        return {
            "model": "dreamina-seedance-2-5-260628",
            "prompt": prompt,
            "duration": 5,
            "resolution": "720p",
            "ratio": "16:9",
            "imageAssetIds": ["img1", "img2"],
        }

    def test_estimate_warns_and_create_blocks_unless_allowed(self) -> None:
        calls: list[tuple[str, str]] = []

        def fake_send(method: str, path: str, **kwargs: object) -> tuple:
            calls.append((method, path))
            if "freeze-credit" in path:
                return ok({"frozenCredit": 42})
            return ok({"uniqId": "task123"})

        payload = self._video_payload("Only mention @图片1")
        with patch("holycrab_runtime.transport.send", side_effect=fake_send):
            est = cli.estimate_generation("video", payload)
            self.assertEqual(est["estimate"]["frozenCredit"], 42)
            self.assertIn("referenceMismatch", est)
            self.assertEqual(est["referenceMismatch"]["items"][0]["missingIndices"], [2])

            calls.clear()
            blocked = cli.create_generation("video", payload, confirmed=True, attempt_id="att-block")
            self.assertEqual(blocked["state"], "failed")
            self.assertEqual(blocked["errorCode"], "PROMPT_REFERENCE_MISMATCH")
            self.assertTrue(all("freeze-credit" in path for _, path in calls))
            self.assertFalse(cli.attempt_exists("att-block"))

            allowed = cli.create_generation(
                "video",
                payload,
                confirmed=True,
                attempt_id="att-allow",
                allow_reference_mismatch=True,
            )
            self.assertEqual(allowed["state"], "created")
            self.assertEqual(allowed["taskId"], "task123")

    def test_cli_non_interactive_and_mcp_enforce_explicit_override(self) -> None:
        created: list[str] = []

        def fake_send(method: str, path: str, **kwargs: object) -> tuple:
            if "freeze-credit" in path:
                return ok({"frozenCredit": 20})
            created.append(path)
            return ok({"uniqId": "task456"})

        payload = self._video_payload("No mention at all")
        with patch("holycrab_runtime.transport.send", side_effect=fake_send):
            out = io.StringIO()
            err = io.StringIO()
            with patch.object(sys, "argv", ["holycrab", "generate", "create", "--kind", "video", "--json", json.dumps(payload), "--yes"]), \
                    redirect_stdout(out), redirect_stderr(err):
                code = cli.main()
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue())["errorCode"], "PROMPT_REFERENCE_MISMATCH")
            self.assertEqual(created, [])

            out = io.StringIO()
            with patch.object(sys, "argv", [
                "holycrab", "generate", "create", "--kind", "video",
                "--json", json.dumps(payload), "--yes", "--allow-reference-mismatch",
            ]), redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = cli.main()
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["state"], "created")
            self.assertEqual(len(created), 1)

            mcp_blocked = mcp._mcp_tool_call(
                "generation_create",
                {"kind": "video", "request": payload, "confirmed": True, "attemptId": "mcp-att-1"},
            )
            self.assertEqual(mcp_blocked["errorCode"], "PROMPT_REFERENCE_MISMATCH")

            mcp_allowed = mcp._mcp_tool_call(
                "generation_create",
                {
                    "kind": "video",
                    "request": payload,
                    "confirmed": True,
                    "attemptId": "mcp-att-2",
                    "allowReferenceMismatch": True,
                },
            )
            self.assertEqual(mcp_allowed["state"], "created")

    def test_workflow_blocks_entire_batch_when_later_step_has_mismatch(self) -> None:
        created: list[str] = []

        def fake_send(method: str, path: str, **kwargs: object) -> tuple:
            if "freeze-credit" in path:
                return ok({"frozenCredit": 10})
            if path.startswith("/api/user-assets/"):
                return ok({"uniqId": path.rsplit("/", 1)[-1], "step": "SUCCESS", "url": "https://cdn.example/a.jpg"})
            if path == "/api/user/me":
                return ok({"credit": 500, "disabled_models": []})
            created.append(path)
            return ok({"uniqId": f"task{len(created)}"})

        plan = {
            "title": "Two segment ad",
            "steps": [
                {"id": "seg1", "kind": "video", "request": self._video_payload("Show @图片1 and @图片2")},
                {"id": "seg2", "kind": "video", "request": self._video_payload("Show only @图片1")},
            ],
        }
        with patch("holycrab_runtime.transport.send", side_effect=fake_send), \
                patch("holycrab_runtime.real_human.get_asset", side_effect=lambda asset_id, model=None: {"uniqId": asset_id, "ready": True, "step": "SUCCESS"}):
            wf = workflows.prepare(plan)
            est = workflows.estimate(wf["workflowId"])
            self.assertEqual([m["stepId"] for m in est["referenceMismatches"]], ["seg2"])

            blocked = workflows.run_next(wf["workflowId"], approval_id=est["approvalId"], confirmed=True)
            self.assertEqual(blocked["errorCode"], "PROMPT_REFERENCE_MISMATCH")
            self.assertEqual([m["stepId"] for m in blocked["referenceMismatches"]], ["seg2"])
            self.assertEqual(created, [])

            # Even seg1 was NOT submitted and approval remains unconsumed; explicit override proceeds.
            allowed = workflows.run_next(
                wf["workflowId"],
                approval_id=est["approvalId"],
                confirmed=True,
                allow_reference_mismatch=True,
            )
            self.assertEqual(len(created), 1)
            self.assertEqual(allowed["steps"][0]["state"], "submitted")

    def test_cli_interactive_tty_prompts_before_ignoring_mismatch(self) -> None:
        created: list[str] = []

        def fake_send(method: str, path: str, **kwargs: object) -> tuple:
            if "freeze-credit" in path:
                return ok({"frozenCredit": 15})
            created.append(path)
            return ok({"uniqId": "tasktty"})

        class FakeTty(io.StringIO):
            def isatty(self) -> bool:
                return True

        payload = self._video_payload("Only @图片1")
        argv = ["holycrab", "generate", "create", "--kind", "video", "--json", json.dumps(payload)]
        with patch("holycrab_runtime.transport.send", side_effect=fake_send):
            with patch.object(sys, "argv", argv), patch.object(sys, "stdin", FakeTty()), \
                    patch("holycrab_runtime.presentation.read_confirmation", side_effect=["n"]), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = cli.main()
            self.assertEqual(code, 2)
            self.assertEqual(created, [])

            with patch.object(sys, "argv", argv), patch.object(sys, "stdin", FakeTty()), \
                    patch("holycrab_runtime.presentation.read_confirmation", side_effect=["y", "y"]), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = cli.main()
            self.assertEqual(code, 0)
            self.assertEqual(len(created), 1)


if __name__ == "__main__":
    unittest.main()
