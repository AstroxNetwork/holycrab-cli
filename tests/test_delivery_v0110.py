import os
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tests.test_cli import holycrab as cli
from holycrab_runtime import capabilities, downloads, generation, mcp, presentation, results, tasks, transport, workflows


def response(**data):
    return 200, {"code": 200, "data": data}


class DeliveryTests(unittest.TestCase):
    def test_qwen_batch_and_requote(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {
                "HOLYCRAB_CONFIG_DIR": home, "HOLYCRAB_API_KEY": "fixture"}):
            for model in ("qwen-image-3.0", "qwen-image-3.0-pro"):
                payload = dict(model=model, prompt="boat @图片1 @图片2 @图片3", imageAssetIds=["a", "b", "c"], n=6, size="2048*256")
                with patch.object(transport, "send", side_effect=[
                        response(frozenCredit=12, modelAvailableCredit=15), response(uniqId="abc", step=1)]) as send:
                    task = generation.create_generation("image", payload, confirmed=True,
                                                        approved_credits=12, attempt_id=model.replace(".", ""))
                    self.assertEqual(task["taskId"], "abc")
                    self.assertEqual([call.args[1] for call in send.call_args_list],
                                     ["/api/tasks/image-generation/freeze-credit", "/api/tasks/image-generation"])
                    for call in send.call_args_list:
                        self.assertEqual(call.kwargs["payload"], dict(payload, size="2048x256"))
                with patch.object(transport, "send", return_value=response(frozenCredit=13)) as send:
                    with self.assertRaisesRegex(ValueError, "changed"):
                        generation.create_generation("image", payload, confirmed=True, approved_credits=12)
                    self.assertEqual(send.call_count, 1)
        self.assertEqual(results.task_output_urls({"imageUrls": ["first", "second"]}), ["first", "second"])

    def test_qwen_limits_and_account_changes(self):
        model = "qwen-image-3.0"
        request = dict(model=model, prompt="boat")
        self.assertEqual(capabilities.normalize_generation_request("image", request), dict(request, size="1K", n=1))
        for invalid in (dict(n=True), dict(n=0), dict(n=7), dict(size="4K"), dict(size="512x511"),
                        dict(size="2049x2048"), dict(size="2049x256"), dict(imageUrls=["url"]),
                        dict(imageAssetIds=["a"] * 4), dict(imageAssetIds=[" "]), dict(prompt=" ")):
            with self.subTest(invalid=invalid), self.assertRaises(SystemExit):
                capabilities.normalize_generation_request("image", {**request, **invalid})
        with patch.object(transport, "send", side_effect=[
                response(credit=1, disabled_models=[model]), response(credit=1, disabled_models=[])]):
            for available in (False, True):
                listed = capabilities.capability_snapshot()["models"]
                self.assertEqual(model in {m["id"] for m in listed}, available)
                pro = next(m for m in listed if m["id"] == model + "-pro")
                self.assertEqual(model in pro["requestSchema"]["properties"]["model"]["enum"], available)

    def test_transfer_wait_mcp_and_expiry(self):
        video = dict(uniqId="abc", step=2, videoUrl="https://example.org/v", videoTransferPending=True)
        ready = dict(video, videoTransferPending=False, videoExpiresAt="2099-01-01T00:00:00+08:00")
        expired = dict(video, videoExpiresAt="2020-01-01T00:00:00Z")
        with patch.object(transport, "send", side_effect=[response(**video), response(**ready)]) as send:
            self.assertEqual(tasks.poll_task("abc", 5, .001), (0, response(**ready)[1]))
            self.assertEqual([c.args for c in send.call_args_list], [("GET", "/api/tasks/abc")] * 2)
        for data, code, action in ((video, 2, "WAIT_FOR_TASK"), (expired, 1, "VIDEO_EXPIRED")):
            with patch.object(transport, "send", return_value=response(**data)):
                self.assertEqual(tasks.poll_task("abc", 0, 1)[0], code)
                public = mcp.mcp_tool_call("generation_get", {"taskId": "abc"})
                self.assertEqual(public["nextAction"]["code"], action)
                self.assertNotIn("videoUrl", public)
                with self.assertRaisesRegex(SystemExit, "expired|transfer"):
                    downloads.download_task("abc", "unused")
        self.assertIn(ready["videoExpiresAt"], presentation.public_task_data(ready)["nextAction"]["instruction"])
        self.assertEqual(presentation.terminal_task_status(expired), "Expired")
        self.assertEqual(presentation.terminal_task_status(video), "Transferring")
        self.assertEqual(results.task_output_urls(dict(ready, cdnUrl=ready["videoUrl"])), [ready["videoUrl"]])

    def test_standalone_download_refresh_never_writes_or_reuses_approval(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {
                "HOLYCRAB_CONFIG_DIR": home, "HOLYCRAB_API_KEY": "fixture"}):
            path = os.path.join(home, "clip.mp4")
            plan = {"title": "Delivery", "steps": [{"id": "d", "kind": "download",
                    "request": {"taskId": "abc", "output": path}}]}
            key = workflows.prepare(plan)["workflowId"]
            approval = workflows.estimate(key)["approvalId"]
            with patch.object(transport, "send", side_effect=[
                    response(step=2, videoTransferPending=True), response(step=2, videoUrl="https://example.org/v")]):
                result = workflows.run_next(key, approval_id=approval, confirmed=True)
                self.assertEqual(result["state"], "waiting")
                self.assertEqual(workflows.get(key, refresh=True)["state"], "pending")
            with patch.object(downloads, "download_task", return_value={"output": path}) as download:
                workflows.run_next(key, approval_id=approval, confirmed=True)
                download.assert_not_called()
                approval = workflows.estimate(key)["approvalId"]
                self.assertEqual(workflows.run_next(key, approval_id=approval, confirmed=True)["state"], "succeeded")
                download.assert_called_once()

    def test_workflow_waits_for_delivery(self):
        for finish, expected in ((dict(videoExpiresAt="2020-01-01T00:00:00Z"), "failed"),
                                 (dict(videoUrl="https://example.org/v"), "succeeded")):
            row = {"state": "submitted", "taskId": "abc"}
            value = {"plan": {"steps": [{"kind": "video", "id": "v", "request": {}}]}, "steps": {"v": row}}
            with patch.object(workflows, "bind_account"), patch.object(transport, "send", side_effect=[
                    response(step=2, videoTransferPending=True), response(step=2, **finish)]):
                workflows._reconcile(value)
                self.assertEqual(row["state"], "submitted")
                self.assertNotIn("outputs", row)
                workflows._reconcile(value)
                self.assertEqual(row["state"], expected)
                self.assertEqual("outputs" in row, expected == "succeeded")

    def test_legacy_and_zoned_calendar_queries(self):
        day = "2026-03-08"
        legacy = dict(tasks.task_list_query(1, 20, day, day))
        self.assertEqual(legacy, dict(page="1", pageSize="20", startDate=day, endDate=day))
        with self.assertRaises(results.CommandUsageError):
            tasks.task_list_query(1, 20, day, day, time_zone="Invalid/Zone")
        with patch.object(transport, "send", return_value=response(records=[])) as send:
            mcp.mcp_tool_call("generation_list", dict(startDate=day, endDate=day, timeZone="UTC"))
            query = dict(send.call_args.kwargs["query"])
            self.assertNotIn("startDate", query)
            self.assertEqual(query["endTime"], "2026-03-09T08:00:00")
        try:
            ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            self.skipTest("No IANA zone data installed")
        query = dict(tasks.task_list_query(1, 20, day, day, time_zone="America/New_York"))
        self.assertEqual(query["startTime"], "2026-03-08T13:00:00")
        self.assertEqual(query["endTime"], "2026-03-09T12:00:00")
