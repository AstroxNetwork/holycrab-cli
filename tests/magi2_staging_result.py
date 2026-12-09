"""Verify a browser-created staging task through the CLI without creating a task."""

import argparse
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "holycrab/scripts"))

from holycrab_runtime import cli, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task_id")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    api_key = os.environ.get("HOLYCRAB_STAGING_API_KEY", "").strip()
    if not api_key:
        parser.error("Set HOLYCRAB_STAGING_API_KEY to a test key owned by the browser task's account")
    with tempfile.TemporaryDirectory() as config, patch.dict(os.environ, {
        "HOLYCRAB_CONFIG_DIR": config,
        "HOLYCRAB_API_KEY": api_key,
        "HOLYCRAB_NO_UPDATE_CHECK": "1",
    }), patch.object(settings, "DEFAULT_BASE_URL", "https://falenx.holycrab.ai"):
        for command in (["tasks", "get", args.task_id], ["download", args.task_id, "--output", args.output]):
            with patch.object(sys, "argv", ["holycrab", *command]):
                status = cli.main()
            if status:
                return status
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
