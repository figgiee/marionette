"""Unit tests for the loopback client's decoding, error mapping, and config.

End-to-end behaviour against Cascadeur's real script server is covered by
``test_native_protocol.py``; these tests pin down the failure modes that make
tool calls pleasant to diagnose.
"""

from __future__ import annotations

import json
import urllib.error

import pytest

from marionette_mcp import _expression
from marionette_mcp.cascadeur_connection import (
    CascadeurConnection,
    CascadeurNotRunning,
    CascadeurProtocolError,
    CascadeurScriptError,
    CascadeurTimeout,
)
from marionette_mcp.runtime import load_source, runtime_version, source_digest


def test_runtime_source_declares_version_once():
    source = load_source()
    assert source.count("\nRUNTIME_VERSION = ") == 1
    assert runtime_version() in source


def test_decode_value_round_trips_json_string():
    value = json.dumps({"status": "success", "result": {"x": 1}})
    assert CascadeurConnection._decode_value({"value": repr(value)}) == {
        "status": "success",
        "result": {"x": 1},
    }


def test_decode_value_rejects_empty_value():
    with pytest.raises(CascadeurProtocolError):
        CascadeurConnection._decode_value({"value": ""})


def test_decode_value_rejects_non_json_string():
    with pytest.raises(CascadeurProtocolError):
        CascadeurConnection._decode_value({"value": "not json"})


def test_script_error_includes_traceback_in_message():
    error = CascadeurScriptError("boom", "Traceback (most recent call last): ...")
    assert "boom" in str(error)
    assert "Traceback" in str(error)


def test_url_error_is_reported_as_not_running():
    connection = CascadeurConnection(timeout=1.0)
    exc = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
    mapped = connection._describe_url_error(connection.url + "/health", exc)
    assert isinstance(mapped, CascadeurNotRunning)
    assert "marionette-bootstrap" in str(mapped)


def test_connection_defaults_track_environment(monkeypatch):
    monkeypatch.setenv("MARIONETTE_URL", "http://127.0.0.1:9999")
    monkeypatch.setenv("MARIONETTE_TIMEOUT", "12.5")
    connection = CascadeurConnection()
    assert connection.url == "http://127.0.0.1:9999"
    assert connection.timeout == 12.5


def test_timeout_payload_is_classified(monkeypatch):
    connection = CascadeurConnection(url="http://127.0.0.1:1", timeout=1.0)
    payload = {"ok": False, "error": "Timed out waiting for Cascadeur idle event"}
    monkeypatch.setattr(connection, "_request_json", lambda *a, **k: payload)
    with pytest.raises(CascadeurTimeout):
        connection._post_run("1+1", 1.0)


def test_run_script_returns_raw_failure_instead_of_raising(monkeypatch):
    connection = CascadeurConnection(url="http://127.0.0.1:1", timeout=1.0)
    payload = {"ok": False, "error": "ValueError: boom"}
    monkeypatch.setattr(connection, "_request_json", lambda *a, **k: payload)
    assert connection.run_script("raise ValueError") == payload


def test_request_raises_script_error_with_traceback(monkeypatch):
    connection = CascadeurConnection(url="http://127.0.0.1:1", timeout=1.0)
    inner = json.dumps({"status": "error", "message": "KeyError: 'nope'", "traceback": "tb-line"})
    monkeypatch.setattr(
        connection,
        "_request_json",
        lambda *a, **k: {"ok": True, "value": repr(inner), "messages": []},
    )
    with pytest.raises(CascadeurScriptError) as excinfo:
        connection.request("nope")
    assert "KeyError" in str(excinfo.value)
    assert "tb-line" in str(excinfo.value)


def test_bootstrap_marker_is_defined_and_used_by_expression():
    assert _expression.BOOTSTRAP_MARKER.startswith("__marionette_mcp")
    expression = _expression.dispatch_expression("{}", source_digest())
    assert _expression.BOOTSTRAP_MARKER in expression


class _Server:
    """A local HTTP server that answers /run like the script server does."""

    def __init__(self):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = b'{"ok": true, "value": "\\"pong\\""}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_restarted_cascadeur_on_another_port_is_followed(monkeypatch, tmp_path):
    # Live, 2026-12-03: the server kept asking port 8766 after Cascadeur restarted on 8765.
    import json

    from marionette_mcp import cascadeur_connection as cc

    monkeypatch.delenv("MARIONETTE_URL", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    state = tmp_path / cc.STATE_DIR_NAME
    state.mkdir()
    old_port = _free_port()
    (state / "server.json").write_text(json.dumps({"port": old_port}))
    conn = cc.CascadeurConnection(timeout=3)
    assert conn.url == f"http://127.0.0.1:{old_port}"

    server = _Server()
    try:
        (state / "server.json").write_text(json.dumps({"port": server.port}))
        out = conn._request_json("POST", "/run", {"code": "1"}, 3)
        assert out == {"ok": True, "value": '"pong"'}
        assert conn.url == f"http://127.0.0.1:{server.port}"
    finally:
        server.close()


def test_a_chosen_url_is_never_swapped(monkeypatch, tmp_path):
    import json

    from marionette_mcp import cascadeur_connection as cc

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    state = tmp_path / cc.STATE_DIR_NAME
    state.mkdir()
    server = _Server()
    try:
        (state / "server.json").write_text(json.dumps({"port": server.port}))
        pinned = f"http://127.0.0.1:{_free_port()}"
        conn = cc.CascadeurConnection(timeout=3, url=pinned)
        with pytest.raises(cc.CascadeurNotRunning):
            conn._request_json("POST", "/run", {"code": "1"}, 3)
        assert conn.url == pinned
    finally:
        server.close()


def test_a_stale_server_json_does_not_strand_the_connection(monkeypatch, tmp_path):
    # server.json names a port nobody listens on (a second Cascadeur wrote it and closed).
    # One refused connection must not move this client there for good.
    import json

    from marionette_mcp import cascadeur_connection as cc

    monkeypatch.delenv("MARIONETTE_URL", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    state = tmp_path / cc.STATE_DIR_NAME
    state.mkdir()
    live_port = _free_port()
    (state / "server.json").write_text(json.dumps({"port": live_port}))
    conn = cc.CascadeurConnection(timeout=3)
    (state / "server.json").write_text(json.dumps({"port": _free_port()}))
    with pytest.raises(cc.CascadeurNotRunning):
        conn._request_json("POST", "/run", {"code": "1"}, 3)
    assert conn.url == f"http://127.0.0.1:{live_port}"
