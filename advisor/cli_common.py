"""세 CLI 연결부가 함께 쓰는 것들.

연결부(세션)의 모양: send(text), close(), events 큐에 (종류, 값).
종류: ready, text, tool, context, done, error, closed
context의 값은 {"used": 지금 대화가 차지한 토큰, "window": 전체 창 크기(모르면 0)}.
resume_id는 CLI에서 이 대화를 다시 이어받을 때 쓰는 ID.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / "runtime"  # CLI의 작업 폴더(생성되는 설정 파일, 오류 로그)
SERVER_JS = (Path.home() / "Documents" / "Paradox Interactive" / "Stellaris" / "plugins"
             / "stellaris-mcp" / "mcp-server" / "dist" / "index.js")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def python_exe():
    return str(Path(sys.executable).with_name("python.exe"))  # pythonw여도 콘솔판을 쓴다


def require(program, label):
    path = shutil.which(program)
    if not path:
        raise RuntimeError(f"{label} CLI를 찾지 못했습니다({program}). 설치와 로그인을 확인해 주세요.")
    return path


def proxy_command():
    """조회 전용 중계 서버를 띄우는 명령."""
    if not SERVER_JS.exists():
        raise RuntimeError(f"stellaris-mcp 서버가 없습니다: {SERVER_JS}")
    return [python_exe(), "-I", "-B", "-X", "utf8", str(HERE / "readonly_server.py"),
            require("node", "Node.js"), str(SERVER_JS)]


def list_tools(command):
    """MCP 서버에 도구 정의를 직접 묻는다."""
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "advisor", "version": "0.1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, encoding="utf-8", creationflags=NO_WINDOW)
    watchdog = threading.Timer(30, kill_tree, (proc,))
    watchdog.start()
    try:
        proc.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        proc.stdin.flush()
        for line in proc.stdout:
            message = json.loads(line)
            if message.get("id") == 2:
                return message["result"]["tools"]
        raise RuntimeError("MCP 서버가 도구 목록을 주지 않았습니다.")
    finally:
        watchdog.cancel()
        try:
            proc.stdin.close()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            kill_tree(proc)


def kill_tree(proc):
    """CLI가 띄운 MCP 서버까지 끝낸다. 남으면 게임 통로를 계속 잡고 있다."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    else:
        proc.kill()


def tool_label(name):
    return str(name).split("__")[-1].removeprefix("stellaris_")


class Session:
    def __init__(self):
        self.events = queue.Queue()
        self.resume_id = None
        self._closing = False

    def emit(self, kind, value=None):
        if not self._closing:
            self.events.put((kind, value))
