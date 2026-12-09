"""Phase 9c: MCP registry over stdio JSON-RPC, against an inline fake server.

No network and no real MCP server: the fake speaks the same newline-delimited
JSON-RPC as a real one (initialize / tools/list / tools/call), echoes ids and
exits on EOF.
"""
import json
import os
import sys

import pytest

from core import mcp_registry as mcp


FAKE_MCP = r"""
import json, sys

def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()

TOOLS = [{"name": "echo", "description": "Echo the arguments",
          "inputSchema": {"type": "object"}},
         {"name": "hang", "description": "Never answers",
          "inputSchema": {"type": "object"}}]

while True:
    line = sys.stdin.readline()
    if not line:
        break
    message = json.loads(line)
    mid, method = message.get("id"), message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "1.0"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "hang":
            continue
        if name == "boom":
            send({"jsonrpc": "2.0", "id": mid,
                  "error": {"code": -32000, "message": "tool exploded"}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(args)}],
                "structuredContent": args}})
    elif method != "notifications/initialized":
        send({"jsonrpc": "2.0", "id": mid,
              "error": {"code": -32601, "message": "Method not found: " + str(method)}})
"""


def _spec(env=None, **extra):
    return {"command": sys.executable, "args": ["-c", FAKE_MCP],
            "env": env or {}, "enabled": True,
            "description": "inline fake MCP server", **extra}


def _write_config(path, servers):
    path.write_text(json.dumps({"servers": servers}), encoding="utf-8")
    return path


@pytest.fixture()
def server():
    srv = mcp.MCPServer("fake", _spec())
    srv.start()
    yield srv
    srv.stop()


# ── one server ──────────────────────────────────────────────────────────────
def test_start_initialize_handshake(server):
    assert server.running is True
    health = server.health()
    assert health["running"] is True and health["pid"] > 0
    assert server.protocol_version == "2025-06-18"
    assert server.server_info["name"] == "fake"


def test_list_tools(server):
    tools = server.list_tools()
    assert [t["name"] for t in tools] == ["echo", "hang"]
    assert tools[0]["description"] == "Echo the arguments"
    assert tools[0]["inputSchema"] == {"type": "object"}
    assert server.health()["tools_count"] == 2
    assert server.tools == tools


def test_call_tool_result_and_argument_validation(server):
    result = server.call_tool("echo", {"text": "hi"})
    assert result["structuredContent"] == {"text": "hi"}
    assert json.loads(result["content"][0]["text"]) == {"text": "hi"}
    with pytest.raises(ValueError):
        server.call_tool("echo", "not-a-dict")
    with pytest.raises(ValueError):
        server.call_tool("echo", {"bad": object()})


def test_protocol_errors_surfaced(server):
    with pytest.raises(mcp.MCPError) as info:
        server.request("bogus/method", {})
    assert info.value.code == -32601
    assert "Method not found" in str(info.value)
    with pytest.raises(mcp.MCPError) as info:
        server.call_tool("boom", {})
    assert info.value.code == -32000
    assert "tool exploded" in str(info.value)


def test_stop_reaps_process(server):
    pid = server.health()["pid"]
    assert pid
    server.stop()
    assert server.running is False
    assert server.health()["pid"] is None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_timeout_then_stop(server):
    with pytest.raises(TimeoutError):
        server.call_tool("hang", {}, timeout=0.3)
    assert "timed out" in server.health()["last_error"]
    server.stop()
    assert server.running is False


def test_events_and_context_manager():
    seen = []
    srv = mcp.MCPServer("evt", _spec(),
                        on_event=lambda kind, data: seen.append(kind))
    with srv:
        assert srv.running is True
        srv.list_tools()
        srv.call_tool("echo", {"a": 1})
    assert seen[0] == "server_started"
    assert "tools_listed" in seen and "tool_called" in seen
    assert seen[-1] == "server_stopped"
    assert srv.running is False


def test_output_truncated(server, monkeypatch):
    monkeypatch.setattr(mcp, "MAX_OUTPUT_BYTES", 64)
    result = server.call_tool("echo", {"text": "x" * 500})
    assert result["truncated"] is True
    assert len(result["content"][0]["text"]) < 200


# ── config ─────────────────────────────────────────────────────────────────
def test_example_config_loads_empty():
    doc = json.loads(mcp.EXAMPLE_PATH.read_text(encoding="utf-8"))
    assert doc == {"servers": {}}
    assert mcp.load_config(mcp.EXAMPLE_PATH) == {}
    assert mcp.load_config(mcp.EXAMPLE_PATH.parent / "does-not-exist.json") == {}


def test_config_validation_keeps_only_valid_servers(tmp_path):
    cfg = _write_config(tmp_path / "mcp_servers.json", {
        "good": {"command": "python3", "env": {"API_TOKEN": "x"}},
        "no_command": {"args": []},
        "bad_args": {"command": "python3", "args": "oops"},
        "bad_env": {"command": "python3", "env": []},
        "disabled": {"command": "python3", "enabled": False},
    })
    specs = mcp.load_config(cfg)
    assert set(specs) == {"good", "disabled"}
    assert specs["good"]["args"] == [] and specs["good"]["enabled"] is True
    assert specs["disabled"]["enabled"] is False


# ── registry ───────────────────────────────────────────────────────────────
def test_health_rows_never_expose_env(tmp_path):
    cfg = _write_config(tmp_path / "mcp_servers.json",
                        {"fake": _spec({"GITHUB_TOKEN": "supersecret"})})
    registry = mcp.MCPRegistry(cfg)
    try:
        rows = registry.list_servers()
        assert "supersecret" not in json.dumps(rows)
        row = rows[0]
        assert row["name"] == "fake" and row["enabled"] is True
        assert row["running"] is False and row["tools"] == 0
        assert set(row) == {"name", "description", "enabled", "running",
                            "pid", "uptime_s", "tools", "error"}
        assert mcp.redact_env({"GITHUB_TOKEN": "abc", "MY_SECRET": "x",
                               "PATH": "/bin"}) == {
            "GITHUB_TOKEN": "***", "MY_SECRET": "***", "PATH": "/bin"}
    finally:
        registry.stop_all()


def test_failed_start_does_not_leak_env(tmp_path):
    cfg = _write_config(tmp_path / "mcp_servers.json", {"broken": {
        "command": "marklii-no-such-mcp-binary",
        "env": {"API_KEY": "supersecret"}}})
    registry = mcp.MCPRegistry(cfg)
    try:
        assert registry.start_all() == []
        row = registry.list_servers()[0]
        assert row["running"] is False
        assert "could not start" in row["error"]
        assert "supersecret" not in json.dumps(row)
    finally:
        registry.stop_all()


def test_registry_start_all_tools_flattening_and_stop(tmp_path):
    cfg = _write_config(tmp_path / "mcp_servers.json", {
        "alpha": _spec(), "beta": _spec(),
        "off": {**_spec(), "enabled": False},
    })
    registry = mcp.MCPRegistry(cfg)
    try:
        assert registry.names() == ["alpha", "beta", "off"]
        assert sorted(registry.start_all()) == ["alpha", "beta"]
        assert registry.get("off").running is False

        flat = registry.tools()
        assert set(flat) == {"alpha", "beta", "off"}
        assert [t["name"] for t in flat["alpha"]] == ["echo", "hang"]
        assert flat["beta"] == flat["alpha"]
        assert flat["off"] == []

        result = registry.call("alpha", "echo", {"n": 1})
        assert result["structuredContent"] == {"n": 1}
        with pytest.raises(mcp.MCPError):
            registry.call("off", "echo", {})
        with pytest.raises(mcp.MCPError):
            registry.call("missing", "echo", {})
    finally:
        registry.stop_all()
    assert all(row["running"] is False for row in registry.list_servers())
    with pytest.raises(mcp.MCPError):
        registry.call("alpha", "echo", {})
