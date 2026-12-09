"""Account model discovery at the CLI and MCP boundaries."""
import argparse
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from tests.test_cli import holycrab as cli
from holycrab_runtime import capabilities, tasks, transport


class AccountCatalogTests(unittest.TestCase):
    def test_each_entry_point_uses_current_key_once_and_hides_aliases_and_schema_enums(self):
        def account(method, path):
            self.assertEqual((method, path), ("GET", "/api/user/me"))
            hidden = [" BERRY-1.0 ", "magi-2"] if os.environ["HOLYCRAB_API_KEY"] == "first" else []
            return 200, {"data": {"credit": 1, "disabled_models": hidden}}

        with patch.object(transport, "send", side_effect=account) as send:
            for key in ("first", "second", "first"):
                with patch.dict(os.environ, {"HOLYCRAB_API_KEY": key}):
                    for fmt in (False, True):
                        out = io.StringIO()
                        with redirect_stdout(out):
                            cli.command_models_list(argparse.Namespace(json=fmt))
                        self.assertEqual("magi-2" in out.getvalue(), key == "second")
                        self.assertEqual('"wan3-stand"' in out.getvalue(), key == "second")
                        send.assert_called_once()
                        send.reset_mock()
                    snapshot = cli.mcp_tool_call("capabilities_list", {})
                    self.assertEqual(any(m["id"] == "magi-2" for m in snapshot["models"]), key == "second")
                    send.assert_called_once()
                    send.reset_mock()
                    for name in ("berry-1.0", "wan3-stand", "magi-2", "absent-model"):
                        for invoke in (lambda: cli.command_models_show(argparse.Namespace(model=name)),
                                       lambda: cli.mcp_tool_call("capability_get", {"model": name})):
                            with redirect_stdout(io.StringIO()):
                                if key == "first" or name == "absent-model":
                                    with self.assertRaisesRegex(SystemExit, "^未找到该模型，请运行 `holycrab models list`$"):
                                        invoke()
                                else:
                                    invoke()
                            send.assert_called_once()
                            send.reset_mock()

    def test_incomplete_account_and_failed_requests_never_return_offline_catalog(self):
        for account in (None, {}, {"disabled_models": None}, {"disabled_models": "invalid"},
                        {"disabled_models": [""]}, {"disabled_models": [1]}):
            with self.subTest(account=account), patch.object(tasks, "query_account", return_value=(200, {}, account)):
                with self.assertRaisesRegex(ValueError, "retry"):
                    capabilities.capability_snapshot()
        with patch.object(tasks, "query_account", side_effect=TimeoutError()):
            with self.assertRaisesRegex(ValueError, "retry"):
                capabilities.capability_snapshot()
        for status, code in ((401, 401), (403, 403), (200, 401)):
            with patch.object(tasks, "query_account", return_value=(status, {"code": code}, None)):
                with self.assertRaisesRegex(ValueError, "holycrab setup"):
                    capabilities.capability_snapshot()
