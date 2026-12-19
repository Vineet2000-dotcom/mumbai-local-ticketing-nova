"""A long-lived stdio connection to the official mcp-grafana server (docker image mcp/grafana).

One container is started lazily and reused for every tool call (starting one costs ~3 s). If it dies,
the next call restarts it. Calls are serialised with a lock: the MCP stdio transport is one pipe.
"""
import json
import subprocess
import threading
from pathlib import Path


class McpError(RuntimeError):
    pass


class McpGrafana:
    def __init__(self, env_file: str | Path, image: str = "mcp/grafana"):
        self.env_file = str(env_file)
        self.image = image
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 1

    # -- transport ---------------------------------------------------------------------------
    def _start(self) -> None:
        if not Path(self.env_file).exists():
            raise McpError(f"{self.env_file} not found: run `python scripts/setup_mcp_token.py` in the repo root")
        self._proc = subprocess.Popen(
            ["docker", "run", "--rm", "-i", "--env-file", self.env_file, self.image, "-t", "stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                 "clientInfo": {"name": "orderpulse-copilot", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _send(self, obj: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write(json.dumps(obj) + "\n")
        self._proc.stdin.flush()

    def _rpc(self, method: str, params: dict) -> dict:
        assert self._proc and self._proc.stdout
        rid = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            line = self._proc.stdout.readline()
            if not line:
                raise McpError("mcp-grafana closed the connection")
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise McpError(str(msg["error"]))
                return msg.get("result", {})

    # -- public ------------------------------------------------------------------------------
    def call(self, tool: str, arguments: dict) -> str:
        """Run one MCP tool and return its text. Raises McpError on transport/tool failure."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    if not self._alive():
                        self._start()
                    result = self._rpc("tools/call", {"name": tool, "arguments": arguments})
                    break
                except (McpError, BrokenPipeError, OSError) as exc:
                    self.close()
                    if attempt == 2:
                        raise McpError(f"{tool} failed: {exc}") from exc
            text = "\n".join(c.get("text", "") for c in result.get("content", []))
            if result.get("isError"):
                raise McpError(text[:500] or f"{tool} returned an error")
            return text

    def close(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
            except OSError:
                pass
            self._proc = None
