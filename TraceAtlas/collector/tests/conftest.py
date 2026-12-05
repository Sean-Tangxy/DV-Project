import os
import subprocess

import pytest


@pytest.fixture
def directory_redirect():
    """Create a directory redirect using an ordinary account on each OS."""
    def create(link, target):
        if os.name == "nt":
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "$ErrorActionPreference='Stop'; New-Item -ItemType Junction "
                 "-Path $env:TRACEATLAS_TEST_LINK -Target $env:TRACEATLAS_TEST_TARGET | Out-Null"],
                env=dict(os.environ, TRACEATLAS_TEST_LINK=str(link), TRACEATLAS_TEST_TARGET=str(target)),
                check=True, capture_output=True, timeout=15,
            )
        else:
            link.symlink_to(target, target_is_directory=True)
    return create
