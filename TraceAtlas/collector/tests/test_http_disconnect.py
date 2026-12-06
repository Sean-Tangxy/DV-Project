"""Deterministically reproduce browser disconnects during headers, SSE and JSON."""
import io
from types import SimpleNamespace

import pytest

from traceatlas import ui_server


class BrowserSocket:
    def __init__(self, route, *, failure=None, fault=None, occurrence=1):
        self.input = io.BytesIO((
            f"GET {route} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n"
            "X-TraceAtlas-Token: test-token\r\nConnection: close\r\n\r\n"
        ).encode())
        self.output = bytearray()
        self.failure = failure
        self.fault = fault
        self.occurrence = occurrence
        self.matches = 0
        self.failed = False
        self.failed_writes = 0

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        if self.failure and self.failure in data:
            self.matches += 1
        if self.failed or (self.failure and self.failure in data and self.matches == self.occurrence):
            self.failed = True
            self.failed_writes += 1
            raise self.fault(10053, "browser closed this connection")
        self.output.extend(data)


@pytest.fixture
def handler_factory(tmp_path, monkeypatch):
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<html>preview</html>", encoding="utf-8")
    hub = SimpleNamespace(
        _get_store=lambda wid: object(),
        _full_bundle=lambda *a, **kw: {},
        bundle=lambda *a, **kw: {"as_of_sequence": 1, "syncing": False},
        list_workspaces=lambda: [],
        shutdown=lambda: None,
    )
    captured = []

    class Server:
        server_port = 8765

        def __init__(self, address, handler):
            captured.append(handler)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def serve_forever(self):
            pass

    make_hub = lambda *a, **kw: hub
    make_hub._ensure_venv_pytest_plugin = lambda *a: None
    monkeypatch.setattr(ui_server, "WorkspaceHub", make_hub)
    monkeypatch.setattr(ui_server, "ThreadingHTTPServer", Server)
    monkeypatch.setattr(ui_server.secrets, "token_urlsafe", lambda _: "test-token")
    ui_server.serve_ui(frontend, tmp_path / "projects.json", 8765)

    def run(route, **kwargs):
        sock = BrowserSocket(route, **kwargs)
        handler = captured[0](sock, ("127.0.0.1", 54727), SimpleNamespace(server_port=8765))
        return handler, sock

    return run, hub


@pytest.mark.parametrize("fault", [ConnectionAbortedError, ConnectionResetError, BrokenPipeError])
@pytest.mark.parametrize("phase", ["headers", "progress", "final_progress", "error", "json"])
def test_disconnected_browser_is_not_sent_another_response(handler_factory, fault, phase):
    run, hub = handler_factory
    route = "/api/bundle-stream?workspace=w&token=test-token"
    failure = b"HTTP/1.0 200" if phase == "headers" else b"event: progress"
    if phase == "error":
        def failed_build(*a, **kw):
            raise ValueError("invalid project")
        hub.bundle = failed_build
        failure = b"event: error"
    if phase == "json":
        route, failure = "/api/workspaces", b'{"workspaces"'
    handler, sock = run(route, fault=fault, failure=failure, occurrence=2 if phase == "final_progress" else 1)
    assert sock.failed_writes == 1, "server retried writing to an already disconnected browser"
    assert handler.close_connection
    assert b"HTTP/1.0 400" not in sock.output


def test_normal_stream_and_json_still_return_data(handler_factory):
    run, _ = handler_factory
    _, sock = run("/api/bundle-stream?workspace=w&token=test-token")
    assert b"event: progress" in sock.output and b"event: ready" in sock.output
    _, sock = run("/api/workspaces")
    assert b'HTTP/1.0 200' in sock.output and b'{"workspaces":[]}' in sock.output


def test_actual_build_errors_still_report_error_event(handler_factory):
    run, hub = handler_factory

    def failed_build(*a, **kw):
        raise OSError("unreadable evidence file")

    hub.bundle = failed_build
    _, sock = run("/api/bundle-stream?workspace=w&token=test-token")
    assert b"event: error" in sock.output and b"unreadable evidence file" in sock.output
    assert b"event: ready" not in sock.output
