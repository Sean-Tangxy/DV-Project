"""Zero-config pytest11 autoloader: activates only inside connected TraceAtlas workspaces."""
from __future__ import annotations

import os
from pathlib import Path


def _discover_connected_workspace(config) -> tuple[Path, Path] | None:
    candidates: list[Path] = []
    try:
        cwd = Path.cwd().resolve()
        candidates.append(cwd)
    except OSError:
        cwd = None

    raw_root = getattr(config, "rootpath", None)
    if raw_root:
        try:
            rp = Path(str(raw_root)).resolve()
            if rp not in candidates:
                candidates.append(rp)
        except OSError:
            pass

    if cwd:
        for parent in list(cwd.parents)[:3]:
            if parent not in candidates:
                candidates.append(parent)

    home = Path.home().resolve()
    for folder in candidates:
        if folder == Path(folder.anchor) or folder == home:
            continue
        state = folder / ".traceatlas"
        if (state / "events.sqlite3").is_file():
            return folder, state
    return None


def pytest_configure(config):
    if os.environ.get("TRACEATLAS_DISABLE_AUTO") == "1":
        return
    if config.pluginmanager.hasplugin("traceatlas-probe"):
        return

    from . import pytest_plugin

    if os.environ.get("TRACEATLAS_PROJECT") and os.environ.get("TRACEATLAS_STATE"):
        pytest_plugin.pytest_configure(config)
        return

    found = _discover_connected_workspace(config)
    if not found:
        return
    project_root, state_dir = found
    try:
        store = pytest_plugin.Store(project_root, state_dir)
    except Exception:
        return
    ids = {"run_id": pytest_plugin.new_id("run")}
    config.pluginmanager.register(
        pytest_plugin.Plugin(config, store, ids, direct=True),
        "traceatlas-probe",
    )
