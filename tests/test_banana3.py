from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests.test_cli import holycrab
from holycrab_runtime import capabilities, downloads, generation, mcp, presentation, results, transport

MODEL = "gemini-nano-banana-3"
ESTIMATE = "/api/tasks/image-generation/freeze-credit"
CREATE = "/api/tasks/image-generation"


def ok(data):
    return 200, {"code": 200, "data": data}


class Banana3Tests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        environment = patch.dict("os.environ", {"HOLYCRAB_CONFIG_DIR": temp.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_routes_and_payloads_match_for_estimate_and_create(self):
        cases = (
            ({"prompt": " A mug @图片1 @图片2 ", "imageAssetIds": ["second", "first"]},
             {"mode": "reference", "prompt": "A mug @图片1 @图片2", "imageAssetIds": ["second", "first"], "resolution": "1K"}),
            ({"prompt": "A mug", "resolution": "4k"},
             {"mode": "reference", "prompt": "A mug", "resolution": "4K"}),
            ({"prompt": "A mug @图片1 @图片2", "resolution": "4K", "imageAssetIds": ["a", "b"]},
             {"mode": "reference", "prompt": "A mug @图片1 @图片2", "resolution": "4K", "imageAssetIds": ["a", "b"]}),
            ({"mode": "cutout", "prompt": "Keep the mug @图片1", "imageAssetIds": ["a"]},
             {"mode": "cutout", "prompt": "Keep the mug @图片1", "imageAssetIds": ["a"], "resolution": "1K"}),
            ({"mode": "upscale", "resolution": "8k", "aspectRatio": "auto", "imageUrls": ["https://cdn.example/a.png"]},
             {"mode": "upscale", "resolution": "8K", "imageUrls": ["https://cdn.example/a.png"]}),
            ({"mode": "layers_png", "imageAssetIds": ["a"]},
             {"mode": "layers_png", "imageAssetIds": ["a"], "resolution": "1K", "layerFormat": "png"}),
        )
        for given, expected in cases:
            with self.subTest(mode=expected["mode"]), TemporaryDirectory() as temp:
                with patch.dict("os.environ", {"HOLYCRAB_CONFIG_DIR": temp}), patch.object(
                    transport, "send", side_effect=[ok({"frozenCredit": 3}), ok({"uniqId": "banana123", "step": 0})]
                ) as send:
                    result = generation.create_generation("image", {"model": MODEL, **given}, confirmed=True, approved_credits=3)
                    self.assertEqual(result["taskId"], "banana123")
                    self.assertEqual([call.args[:2] for call in send.call_args_list], [("POST", ESTIMATE), ("POST", CREATE)])
                    for call in send.call_args_list:
                        self.assertEqual(call.kwargs["payload"], {"model": MODEL, **expected})

    def test_invalid_inputs_are_rejected_before_http(self):
        invalid = [
            {"mode": "reference", "prompt": "x", "resolution": "8K"},
            {"mode": "cutout", "prompt": "x", "resolution": "4K", "imageAssetIds": ["a"]},
            {"mode": "layers_png", "resolution": "4K", "imageAssetIds": ["a"]},
            {"mode": "reference", "prompt": "x", "imageAssetIds": ["a"] * 15},
            {"mode": "upscale", "imageAssetIds": ["a", "b"]},
            {"mode": "upscale", "imageAssetIds": ["a"], "resolution": "2K"},
            {"mode": "upscale", "imageAssetIds": ["a"], "prompt": "x"},
            {"mode": "upscale", "imageAssetIds": ["a"], "aspectRatio": "1:1"},
            {"mode": "cutout", "prompt": " ", "imageAssetIds": ["a"]},
            {"mode": "reference", "prompt": "x", "imageAssetIds": ["a"], "imageUrls": ["https://example.com/a"]},
            {"mode": "reference", "prompt": "x", "imageAssetIds": [" "]},
            {"mode": "layers_png", "layerFormat": "svg", "imageAssetIds": ["a"]},
        ]
        with patch.object(transport, "send") as send:
            for request in invalid:
                with self.subTest(request=request), self.assertRaises(SystemExit):
                    generation.estimate_generation("image", {"model": MODEL, **request})
            send.assert_not_called()

    def test_mcp_reference_4k_estimate_and_create(self):
        request = {"model": MODEL, "mode": "reference", "prompt": "A mug", "resolution": "4K"}
        arguments = {"kind": "image", "request": request}
        quote = ok({"frozenCredit": 8})
        with patch.object(transport, "send", side_effect=[quote, quote, ok({"uniqId": "mug4k"})]) as send:
            estimate = mcp.mcp_tool_call("generation_estimate", arguments)
            self.assertEqual(estimate["estimate"]["frozenCredit"], 8)
            result = mcp.mcp_tool_call("generation_create", {**arguments, "confirmed": True, "attemptId": "reference-4k"})
            self.assertEqual(result["taskId"], "mug4k")
            self.assertEqual([call.args[1] for call in send.call_args_list], [ESTIMATE, ESTIMATE, CREATE])
            self.assertTrue(all(call.kwargs["payload"] == request for call in send.call_args_list))

    def test_mcp_catalog_visibility_and_quote_change(self):
        with patch.object(capabilities._tasks, "query_account", return_value=(200, {}, {"disabled_models": [MODEL]})):
            self.assertNotIn(MODEL, [row["id"] for row in capabilities.capability_snapshot()["models"]])
        request = {"model": MODEL, "mode": "upscale", "imageAssetIds": ["a"]}
        with patch.object(transport, "send", return_value=ok({"frozenCredit": 5})) as send:
            result = mcp.mcp_tool_call("generation_estimate", {"kind": "image", "request": request})
            self.assertEqual(result["estimate"]["frozenCredit"], 5)
            self.assertEqual(send.call_args.kwargs["payload"]["resolution"], "4K")
        with patch.object(transport, "send", return_value=ok({"frozenCredit": 6})) as send:
            with self.assertRaisesRegex(ValueError, "changed"):
                generation.create_generation("image", request, confirmed=True, approved_credits=5)
            self.assertEqual(send.call_count, 1)

    def test_layer_metadata_and_index_are_shared_with_download(self):
        bg = {"url": "https://example.com/background.png", "index": 0, "mimeType": "image/png", "role": "background"}
        fg = {"url": "https://example.com/subject.png", "index": 1, "mimeType": "image/png", "role": "foreground"}
        task = {"step": 2, "uniqId": "banana123", "imageFiles": [{**fg, "objectKey": "private"}, bg],
                "imageUrls": ["https://example.com/legacy.png"]}
        self.assertEqual(presentation.public_task_data(task)["imageFiles"], [bg, fg])
        self.assertEqual(results.task_output_urls({"imageUrls": task["imageUrls"]}), task["imageUrls"])
        with TemporaryDirectory() as temp, patch.object(transport, "send", return_value=ok(task)), patch.object(
            transport, "validate_download_url", side_effect=ValueError("Intercept before HTTP download")
        ) as selected:
            with self.assertRaisesRegex(ValueError, "Intercept"):
                downloads.download_task("banana123", str(Path(temp) / "layer_1.png"), index=1)
            selected.assert_called_once_with(fg["url"])
