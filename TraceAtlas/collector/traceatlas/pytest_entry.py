"""Start pytest and label the process that actually runs its controller."""
import os
import sys

import pytest


if __name__ == "__main__":
    # A Windows venv executable can start a second Python process.
    os.environ["TRACEATLAS_PYTEST_ROOT_PID"] = str(os.getpid())
    sys.exit(pytest.main(["-p", "traceatlas.pytest_plugin", *sys.argv[1:]]))
