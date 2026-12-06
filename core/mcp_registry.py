"""MCP client registry (Phase 9c): dependency-free stdio JSON-RPC.

MCP servers are child processes speaking JSON-RPC 2.0 over stdin/stdout, one
JSON object per line. Minimal client, stdlib only, no ``mcp`` SDK:
initialize -> notifications/initialized -> tools/list / tools/call.

Config: config/mcp_servers.json (copy mcp_servers.example.json):
{"command": "npx", "args": [...], "env": {...}, "enabled": true, "description": "..."}
SECURITY: it is runtime state and MUST be gitignored -- it may hold tokens in
``env``. Env values are never logged: health rows carry no env and redact_env()
masks keys matching key|token|secret|password.

Only configured servers start; Popen gets a list (never shell=True); tool
arguments must be a JSON-serialisable dict; output is truncated to
MAX_OUTPUT_BYTES. One daemon reader per server routes responses by id to the
waiting request; requests hold no lock while waiting, so any thread (Qt's
included) may call in. Nothing here touches Qt.
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import re
import subprocess
import threading
import time
import weakref
from contextlib import suppress
from pathlib import Path
from typing import Callable, Optional

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "MarkLII", "version": "1.0"}
DEFAULT_TIMEOUT = 30.0
STOP_GRACE_S = 3.0
MAX_OUTPUT_BYTES = 100 * 1024
BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "mcp_servers.json"
EXAMPLE_PATH = BASE_DIR / "config" / "mcp_servers.example.json"
_SENSITIVE_ENV = re.compile(r"key|token|secret|password", re.I)


class MCPError(RuntimeError):
    """A JSON-RPC or transport error from an MCP server."""
    def __init__(self, message: str, code=None, data=None):
        super().__init__(str(message))
        self.code, self.data = code, data


def redact_env(env: Optional[dict]) -> dict:
    """Mask sensitive env values -- the only safe way to show env at all."""
    return {str(k): "***" if _SENSITIVE_ENV.search(str(k)) else str(v)
            for k, v in (env or {}).items()}


def _truncate(value, limit: Optional[int] = None):
    """Return `value` unless its JSON is over the limit, then a clipped envelope."""
    limit = MAX_OUTPUT_BYTES if limit is None else int(limit)
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text.encode("utf-8")) <= limit:
        return value
    clipped = text.encode("utf-8")[:limit].decode("utf-8", "ignore")
    return {"truncated": True,
            "content": [{"type": "text", "text": clipped + "\n…[truncated]"}]}


def load_config(path: Optional[Path] = None) -> dict:
    """Read mcp_servers.json -> {name: normalised spec}. Missing file is {}."""
    path = Path(path) if path is not None else CONFIG_PATH
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"[MCP] ⚠️ Could not read {path.name} ({e}) -- ignoring it")
        return {}
    servers = doc.get("servers") if isinstance(doc, dict) else None
    if not isinstance(servers, dict):
        print(f"[MCP] ⚠️ {path.name}: expected {{\"servers\": {{...}}}}")
        return {}
    out = {}
    for name, spec in servers.items():
        name = str(name).strip()
        if not name or not isinstance(spec, dict):
            continue
        command, args, env = spec.get("command"), spec.get("args"), spec.get("env")
        args = [] if args is None else args
        env = {} if env is None else env
        if not isinstance(command, str) or not command.strip():
            print(f"[MCP] ⚠️ {name}: missing command -- skipped")
        elif not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            print(f"[MCP] ⚠️ {name}: args must be a list of strings -- skipped")
        elif not isinstance(env, dict):
            print(f"[MCP] ⚠️ {name}: env must be an object -- skipped")
        else:
            out[name] = {"command": command, "args": list(args),
                         "env": {str(k): str(v) for k, v in env.items()},
                         "enabled": bool(spec.get("enabled", True)),
                         "description": str(spec.get("description") or "")}
    return out


# Live registries/servers; atexit stops them so a lost reference never leaves
# an orphan MCP process behind.
_LIVE_SERVERS: "weakref.WeakSet[MCPServer]" = weakref.WeakSet()
_LIVE_REGISTRIES: "weakref.WeakSet[MCPRegistry]" = weakref.WeakSet()


def _shutdown() -> None:
    for registry in list(_LIVE_REGISTRIES):
        with suppress(Exception):
            registry.stop_all()
    for server in list(_LIVE_SERVERS):
        with suppress(Exception):
            server.stop()


atexit.register(_shutdown)


class MCPServer:
    """One MCP child process and its JSON-RPC client (context manager)."""
    def __init__(self, name: str, spec: dict, on_event: Optional[Callable] = None):
        self.name = str(name)
        self.spec = dict(spec or {})
        self._on_event = on_event
        self._proc: Optional[subprocess.Popen] = None
        self._reader: Optional[threading.Thread] = None
        self._lock = threading.RLock()        # pending map, id counter, cached state
        self._write_lock = threading.Lock()   # one writer at a time on stdin
        self._lifecycle = threading.RLock()   # start/stop are exclusive
        self._pending: dict = {}
        self._next_id = 0
        self._last_error, self._started_at, self._stopping = "", 0.0, False
        self.tools: list = []
        self.server_info: dict = {}
        self.protocol_version = ""
    @property
    def running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None
    def _set_error(self, message: str) -> None:
        with self._lock:
            self._last_error = str(message)[:500]
    def _emit(self, kind: str, data: Optional[dict] = None) -> None:
        if not self._on_event:
            return
        with suppress(Exception):
            self._on_event(kind, dict(data or {}))
    def __enter__(self) -> "MCPServer":
        return self.start()
    def __exit__(self, *exc) -> bool:
        self.stop()
        return False
    def start(self) -> "MCPServer":
        with self._lifecycle:
            if self.running:
                return self
            command = str(self.spec.get("command") or "")
            if not command:
                raise MCPError(f"{self.name}: no command configured")
            cmd = [command, *[str(a) for a in self.spec.get("args") or []]]
            extra = self.spec.get("env") or {}
            env = ({**os.environ, **{str(k): str(v) for k, v in extra.items()}}
                   if extra else None)
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                        env=env)
            except (OSError, ValueError) as e:
                self._set_error(f"could not start {command!r}: {e}")
                raise MCPError(self._last_error) from e
            with self._lock:
                self._proc, self._started_at = proc, time.time()
                self._last_error, self.tools, self._stopping = "", [], False
            self._reader = threading.Thread(target=self._read_loop,
                                            name=f"mcp-{self.name}", daemon=True)
            self._reader.start()
            _LIVE_SERVERS.add(self)
            self._emit("server_started", {"server": self.name, "pid": proc.pid})
            try:
                result = self.request("initialize", {
                    "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                    "clientInfo": dict(CLIENT_INFO)}) or {}
                self.server_info = dict(result.get("serverInfo") or {})
                self.protocol_version = str(result.get("protocolVersion") or PROTOCOL_VERSION)
                self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            except Exception as e:
                self._set_error(str(e))
                self.stop()
                raise
            return self
    def stop(self) -> None:
        with self._lifecycle:
            proc, reader = self._proc, self._reader
            with self._lock:
                self._stopping = True
            if proc is not None:
                with suppress(OSError):
                    if proc.stdin is not None:
                        proc.stdin.close()
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=STOP_GRACE_S)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        with suppress(subprocess.TimeoutExpired):
                            proc.wait(timeout=STOP_GRACE_S)
                if proc.stdout is not None and not (reader and reader.is_alive()):
                    with suppress(OSError):
                        proc.stdout.close()
            if reader is not None and reader is not threading.current_thread():
                reader.join(timeout=STOP_GRACE_S + 1)
            with self._lock:
                was = self._proc is not None
                self._proc = self._reader = None
            self._fail_pending("server stopped")
            _LIVE_SERVERS.discard(self)
            with self._lock:
                self._stopping = False
            if was:
                self._emit("server_stopped", {"server": self.name})
    def request(self, method: str, params: Optional[dict] = None,
                timeout: float = DEFAULT_TIMEOUT):
        """Send a request and wait for its id-correlated response."""
        method = str(method)
        with self._lock:
            if not self.running:
                raise MCPError(f"{self.name}: server is not running")
            self._next_id += 1
            rid = self._next_id
            waiter: "queue.Queue[dict]" = queue.Queue(maxsize=1)
            self._pending[rid] = waiter
        message = {"jsonrpc": "2.0", "id": rid, "method": method,
                   **({"params": params} if params is not None else {})}
        try:
            self._send(message)
            try:
                response = waiter.get(timeout=max(0.01, float(timeout)))
            except queue.Empty:
                self._set_error(f"{method} timed out after {timeout}s")
                raise TimeoutError(f"{self.name}: {method} timed out after {timeout}s") from None
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if not isinstance(response, dict):
            raise MCPError(f"{self.name}: malformed response to {method}")
        error = response.get("error")
        if error:
            raise MCPError(f"{self.name}: {method}: {error.get('message', error)}",
                           code=error.get("code"), data=error.get("data"))
        return response.get("result")
    def _send(self, message: dict) -> None:
        data = json.dumps(message, separators=(",", ":")) + "\n"
        with self._write_lock:
            proc = self._proc
            if proc is None or proc.stdin is None or proc.poll() is not None:
                raise MCPError(f"{self.name}: server is not running")
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                raise MCPError(f"{self.name}: write failed: {e}") from e
    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        while True:
            try:
                line = proc.stdout.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            try:
                message = json.loads(line)
            except ValueError:
                self._set_error("invalid JSON from server")
                self._emit("error", {"server": self.name, "message": "invalid JSON from server"})
                continue
            if not isinstance(message, dict):
                continue
            mid = message.get("id")
            if mid is not None and ("result" in message or "error" in message):
                with self._lock:
                    waiter = self._pending.get(mid)
                if waiter is not None:
                    with suppress(queue.Full):
                        waiter.put_nowait(message)
            elif message.get("method") == "notifications/tools/list_changed":
                self._emit("tools_changed", {"server": self.name})
            # anything else (server requests, unknown notifications) is ignored
        with self._lock:
            stopping = self._stopping
        if not stopping:
            code = proc.poll()
            self._set_error(f"server exited (code {code})")
            self._emit("error", {"server": self.name, "message": f"server exited (code {code})"})
        self._fail_pending("server closed the connection")
    def _fail_pending(self, reason: str) -> None:
        with self._lock:
            waiters = list(self._pending.values())
            self._pending.clear()
        for waiter in waiters:
            with suppress(queue.Full):
                waiter.put_nowait({"error": {"code": -32000, "message": reason}})
    def list_tools(self, timeout: float = DEFAULT_TIMEOUT) -> list:
        result = self.request("tools/list", {}, timeout=timeout) or {}
        tools = [{"name": str(t["name"]),
                  "description": str(t.get("description") or ""),
                  "inputSchema": t.get("inputSchema") or {}}
                 for t in result.get("tools") or []
                 if isinstance(t, dict) and t.get("name")]
        with self._lock:
            self.tools = tools
        self._emit("tools_listed", {"server": self.name, "count": len(tools)})
        return [dict(t) for t in tools]
    def call_tool(self, name: str, arguments: Optional[dict] = None,
                  timeout: float = DEFAULT_TIMEOUT) -> dict:
        name = str(name or "").strip()
        if not name:
            raise ValueError("tool name is required")
        arguments = {} if arguments is None else arguments
        if not isinstance(arguments, dict):
            raise ValueError("tool arguments must be a dict")
        try:
            json.dumps(arguments)
        except (TypeError, ValueError) as e:
            raise ValueError(f"tool arguments must be JSON-serialisable: {e}") from e
        result = _truncate(self.request("tools/call",
                                       {"name": name, "arguments": arguments},
                                       timeout=timeout))
        self._emit("tool_called", {
            "server": self.name, "tool": name,
            "isError": bool(isinstance(result, dict) and result.get("isError"))})
        return result
    def health(self) -> dict:
        proc = self._proc
        running = proc is not None and proc.poll() is None
        with self._lock:
            return {"running": running, "pid": proc.pid if running else None,
                    "uptime_s": round(time.time() - self._started_at, 1) if running else 0.0,
                    "tools_count": len(self.tools), "last_error": self._last_error}


class MCPRegistry:
    """Configured MCP servers, started and stopped together. Thread-safe."""
    def __init__(self, config_path: Optional[Path] = None,
                 on_event: Optional[Callable] = None):
        self.config_path = Path(config_path) if config_path is not None else CONFIG_PATH
        self._on_event = on_event
        self._lock = threading.RLock()
        self._servers: dict = {}
        self.reload()
        _LIVE_REGISTRIES.add(self)
    def _emit(self, kind: str, data: Optional[dict] = None) -> None:
        if not self._on_event:
            return
        with suppress(Exception):
            self._on_event(kind, dict(data or {}))
    def reload(self) -> "MCPRegistry":
        """(Re)read the config file. Removed servers are stopped."""
        specs = load_config(self.config_path)
        removed = []
        with self._lock:
            for name, spec in specs.items():
                server = self._servers.get(name)
                if server is None:
                    self._servers[name] = MCPServer(name, spec, self._on_event)
                elif not server.running:
                    server.spec = dict(spec)
            for name in [n for n in self._servers if n not in specs]:
                removed.append(self._servers.pop(name))
        for server in removed:
            server.stop()
        return self
    def names(self) -> list:
        with self._lock:
            return list(self._servers)
    def get(self, name: str) -> Optional[MCPServer]:
        with self._lock:
            return self._servers.get(str(name))
    def start(self, name: str) -> MCPServer:
        server = self.get(name)
        if server is None:
            raise MCPError(f"unknown MCP server {name!r}")
        if not server.spec.get("enabled", True):
            raise MCPError(f"MCP server {name!r} is disabled")
        server.start()
        with suppress(Exception):
            server.list_tools()  # a server may expose no tools; start still succeeded
        return server
    def start_all(self) -> list:
        started = []
        for name in self.names():
            server = self.get(name)
            if server is None or not server.spec.get("enabled", True):
                continue
            try:
                self.start(name)
                started.append(name)
            except Exception as e:
                self._emit("error", {"server": name, "message": str(e)})
        return started
    def stop_all(self) -> None:
        with self._lock:
            servers = list(self._servers.values())
        for server in servers:
            with suppress(Exception):
                server.stop()
    def call(self, name: str, tool: str, args: Optional[dict] = None) -> dict:
        server = self.get(name)
        if server is None:
            raise MCPError(f"unknown MCP server {name!r}")
        if not server.running:
            raise MCPError(f"MCP server {name!r} is not running")
        return server.call_tool(tool, args)
    def tools(self, refresh: bool = False) -> dict:
        """Flattened {server: [tools]}; every configured server has a row."""
        with self._lock:
            items = list(self._servers.items())
        out = {}
        for name, server in items:
            out[name] = server.tools
            if refresh and server.running:
                with suppress(Exception):
                    out[name] = server.list_tools()
        return out
    def list_servers(self) -> list:
        """Health rows for the UI -- never contains env keys or values."""
        with self._lock:
            items = list(self._servers.items())
        rows = []
        for name, server in items:
            health = server.health()
            rows.append({"name": name,
                         "description": str(server.spec.get("description") or ""),
                         "enabled": bool(server.spec.get("enabled", True)),
                         "running": health["running"], "pid": health["pid"],
                         "uptime_s": health["uptime_s"], "tools": health["tools_count"],
                         "error": health["last_error"]})
        return rows
