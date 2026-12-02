from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_cli import holycrab as cli
from holycrab_runtime import downloads, presentation, results, transport

MODEL = {"model": "seed-audio-1.5"}
CREATE = {**MODEL, "operation": "generate", "textPrompt": "Read this line: Good morning."}
DUB = {**MODEL, "operation": "video_dubbing", "sourceVideoAssetId": "Vid1",
       "referenceAudioAssetIds": ["Voice1"], "textPrompt": "Use @Audio1 to say: Good morning."}
TRANSLATE = {**MODEL, "operation": "video_translation", "sourceVideoAssetId": "Vid1",
             "dubbingConfig": {"targetLanguage": "zh", "glossaries": [{"source": "HolyCrab", "target": "HolyCrab"}]}}
SPLIT = {**MODEL, "operation": "stem_separation", "sourceAudioAssetId": "Mix1",
         "textPrompt": "Separate the narration and background music."}
ESTIMATE = "/api/tasks/audio-generation/freeze-credit"
SUBMIT = "/api/tasks/audio-generation/seed-audio-1.5"


class SeedAudio15Tests(unittest.TestCase):
    def test_estimate_and_single_submission_use_identical_requests(self):
        with tempfile.TemporaryDirectory() as config, patch.dict(os.environ, {"HOLYCRAB_CONFIG_DIR": config}):
            for index, request in enumerate((CREATE, DUB, TRANSLATE, SPLIT)):
                with self.subTest(mode=request["operation"]), patch.object(transport, "send", side_effect=[
                    (200, {"code": 0, "data": {"frozenCredit": 10}}),
                    (200, {"code": 0, "data": {"uniqId": "Task1", "step": 0}}),
                ]) as send:
                    created = cli.create_generation("audio", request, confirmed=True, approved_credits=10,
                                                    attempt_id=f"audio15-{index}")
                    self.assertEqual(created["taskId"], "Task1")
                    self.assertEqual([(call.args, call.kwargs["payload"]) for call in send.call_args_list],
                                     [(("POST", ESTIMATE), request), (("POST", SUBMIT), request)])
                    with self.assertRaises(SystemExit):
                        cli.create_generation("audio", request, confirmed=True, attempt_id=f"audio15-{index}")
                    self.assertEqual(send.call_count, 2)

    def test_mcp_estimate_and_legacy_audio_route(self):
        with patch.object(transport, "send", return_value=(200, {"code": 0, "data": {"frozenCredit": 10}})) as send:
            result = cli.mcp_tool_call("generation_estimate", {"kind": "audio", "request": TRANSLATE})
        self.assertEqual(result["estimate"]["frozenCredit"], 10)
        send.assert_called_once_with("POST", ESTIMATE, payload=TRANSLATE)
        legacy = {"textPrompt": "hello", "audioConfig": {"sample_rate": 24000}}
        for request in (legacy, {**legacy, "model": "seed-audio-1.0"}):
            normalized = cli.normalize_generation_request("audio", request)
            self.assertEqual(normalized, legacy)
            self.assertEqual(cli.generation_endpoints("audio", normalized),
                             (ESTIMATE, "/api/tasks/audio-generation"))

    def test_prompt_boundary_matches_web_utf16_count(self):
        for value in ("字" * 10000, "🎶" * 5000):
            self.assertEqual(cli.normalize_generation_request("audio", {**CREATE, "textPrompt": value})["textPrompt"], value)
            with self.assertRaisesRegex(SystemExit, "invalid length"):
                cli.normalize_generation_request("audio", {**CREATE, "textPrompt": value + "字"})

    def test_model_rejects_invalid_contract_fields_before_any_request(self):
        invalid = [
            {**CREATE, "model": "seed-audio-unknown"},
            {**CREATE, "operation": "dubbing"},
            {**CREATE, "textPrompt": " "},
            {**CREATE, "textPrompt": "@Image1"},
            {**CREATE, "referenceImageAssetId": "Picture1", "referenceAudioAssetIds": ["Voice1"]},
            {**CREATE, "referenceImageAssetId": "Picture1", "sourceVideoAssetId": "Vid1"},
            {**CREATE, "referenceAudioAssetIds": ["Voice1"] * 7},
            {**CREATE, "referenceAudioAssetIds": ["  "]},
            {**CREATE, "textPrompt": "@Audio3", "referenceAudioAssetIds": ["Voice1"]},
            {**CREATE, "audioConfig": {"format": "ogg_opus", "sampleRate": 44100}},
            {**CREATE, "audioConfig": {"pitchRate": 13}},
            {**DUB, "sourceVideoAssetId": " "},
            {**DUB, "referenceImageAssetId": "Picture1"},
            {**TRANSLATE, "textPrompt": ""},
            {**TRANSLATE, "dubbingConfig": {"targetLanguage": "pt"}},
            {**TRANSLATE, "dubbingConfig": {"targetLanguage": "zh", "glossaries": [{"source": " ", "target": "term"}]}},
            {**TRANSLATE, "dubbingConfig": {"targetLanguage": "zh", "glossaries": [{"source": "en", "target": "zh"}] * 1001}},
            {**TRANSLATE, "audioConfig": {"speechRate": 0}},
            {**SPLIT, "audioConfig": {"pitchRate": None}},
            {**SPLIT, "sourceVideoAssetId": "Vid1"},
        ]
        with patch.object(transport, "send") as send:
            for payload in invalid:
                with self.subTest(payload=repr(payload)[:230]), self.assertRaises(SystemExit):
                    cli.estimate_generation("audio", payload)
        send.assert_not_called()

    def test_single_image_and_video_plus_six_refs(self):
        for request in (
            {**CREATE, "textPrompt": "Describe @图片1.", "referenceImageAssetId": "Picture1"},
            {**CREATE, "sourceVideoAssetId": "Vid1", "textPrompt": "Use @Audio6.",
             "referenceAudioAssetIds": [f"Voice{i}" for i in range(1, 7)]},
            {**CREATE, "audioConfig": {"format": "ogg_opus"}},
        ):
            self.assertEqual(cli.normalize_generation_request("audio", request), request)

    def test_track_discovery_and_download_share_index_with_legacy_fallback(self):
        first, second, legacy = ("https://cdn.holycrab.ai/" + name + ".wav" for name in ("voice", "music", "legacy"))
        input_task = {"uniqId": "Task1", "step": 2, "audioIds": [legacy], "audioTracks": [
            {"url": first, "description": "Narration", "objectKey": "private"},
            {"url": second, "type": "music", "description": "Music"},
        ]}
        task = presentation.public_task_data(input_task)
        self.assertEqual(results.task_output_urls(input_task), results.task_output_urls(task))
        self.assertEqual(results.task_output_urls(task), [first, second])
        self.assertNotIn("objectKey", task["audioTracks"][0])
        self.assertEqual(task["nextAction"]["code"], "CHOOSE_DOWNLOAD_DESTINATION")
        self.assertIn("[1] Audio track: Music", presentation.format_terminal_result(task))
        self.assertEqual(results.task_output_urls({**input_task, "audioTracks": []}), [legacy])
        input_task["audioTracks"][0]["url"] += "?X-Amz-Signature=private-signature"
        signed_result = presentation.public_task_data(input_task)
        text = presentation.format_terminal_result(signed_result)
        self.assertIn("Outputs: 2", text)
        self.assertIn("[0] Audio track: Narration", text)
        self.assertIn("[1] Audio track: Music", text)
        self.assertNotIn("private-signature", text)
        self.assertNotIn("private-signature", str(presentation.sanitize_for_output(signed_result)))


        audio = io.BytesIO(b"second track")
        audio.headers = {"Content-Length": str(len(audio.getvalue()))}
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            transport, "send", return_value=(200, {"code": 0, "data": input_task})
        ), patch.object(transport, "open_download", return_value=audio) as open_download, patch.object(
            transport, "validate_download_url", side_effect=lambda value: value
        ):
            destination = Path(temporary) / "music.wav"
            downloads.download_task("Task1", str(destination), index=1)
            open_download.assert_called_once_with(second)
            self.assertEqual(destination.read_bytes(), b"second track")
