"""An authenticated model catalog for tests that exercise presentation or discovery."""
from unittest.mock import patch


def connected_account(test):
    def query_account():
        return 200, {}, {"credit": 10, "disabled_models": []}

    return patch("holycrab_runtime.tasks.query_account", new=query_account)(test)
