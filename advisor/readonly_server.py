"""stellaris-mcp의 조회 도구만 넘겨주는 중계 MCP 서버.

CLI마다 권한 설정 방식이 달라서, 게임을 조작하는 도구는 여기서 아예 보이지 않고
불러도 전달되지 않게 한다. 규칙 파일 조회 도구(rules_server.py)도 함께 제공한다.

python readonly_server.py <node 실행 파일> <stellaris-mcp의 index.js>
"""
import json
import re
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I로 띄워도 옆 파일을 찾는다
import rules_server  # noqa: E402

READ_ONLY = re.compile(r"^stellaris_(get|list|find)_")
CALL_TIMEOUT = 20
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Game:
    """stellaris-mcp 서버 하나. 처음 쓸 때 띄운다."""

    def __init__(self, node, script):
        self.command, self.proc, self.number = [node, script], None, 0

    def _start(self):
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                    "clientInfo": {"name": "readonly-proxy", "version": "0.1"}})
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _write(self, message):
        self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method, params):
        if self.proc is None or self.proc.poll() is not None:
            self._start()
        self.number += 1
        number, proc = self.number, self.proc
        self._write({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        # 게임 통로가 잡혀 있으면 답이 안 오므로, 시간이 지나면 서버를 끊는다.
        watchdog = threading.Timer(CALL_TIMEOUT, proc.kill)
        watchdog.start()
        try:
            for line in proc.stdout:
                message = json.loads(line)
                if message.get("id") == number:
                    if "error" in message:
                        raise RuntimeError(message["error"].get("message", "알 수 없는 오류"))
                    return message["result"]
            self.proc = None
            raise RuntimeError("게임 조회가 시간 초과됐습니다. 게임이 플러그인과 함께 켜져 있는지, "
                               "다른 조언자 창이 연결돼 있지 않은지 확인해 주세요.")
        finally:
            watchdog.cancel()


def serve(game):
    threading.Thread(target=rules_server._build, daemon=True).start()
    local = {tool["name"] for tool in rules_server.TOOLS}
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params") or {}
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            if method == "initialize":
                reply["result"] = {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                                   "capabilities": {"tools": {}},
                                   "serverInfo": {"name": "stellaris", "version": "0.1"}}
            elif method == "tools/list":
                tools = [t for t in game.request("tools/list", {})["tools"] if READ_ONLY.match(t["name"])]
                # 읽기 전용 표시가 없으면 CLI가 부작용 있는 도구로 보고 막는다.
                reply["result"] = {"tools": [dict(t, annotations={"readOnlyHint": True,
                                                                 "destructiveHint": False,
                                                                 "openWorldHint": False})
                                             for t in tools + rules_server.TOOLS]}
            elif method == "tools/call":
                name = str(params.get("name"))
                if name in local:
                    text = rules_server.call(name, params.get("arguments") or {})
                    reply["result"] = {"content": [{"type": "text", "text": text}]}
                elif READ_ONLY.match(name):
                    reply["result"] = game.request("tools/call", params)
                else:
                    raise RuntimeError(f"조회 전용이라 쓸 수 없는 도구입니다: {name}")
            elif method == "ping":
                reply["result"] = {}
            else:
                reply["error"] = {"code": -32601, "message": f"unknown method: {method}"}
        except Exception as exc:
            reply["result"] = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
    # CLI가 끝났다. 게임 통로를 놓아준다.
    if game.proc and game.proc.poll() is None:
        game.proc.kill()


if __name__ == "__main__":
    serve(Game(sys.argv[1], sys.argv[2]))
