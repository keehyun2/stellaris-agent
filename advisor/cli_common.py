"""세 CLI 연결부가 함께 쓰는 것들.

연결부(세션)의 모양: send(text), close(), events 큐에 (종류, 값).
종류: ready, text, tool, context, done, error, closed
context의 값은 {"used": 지금 대화가 차지한 토큰, "window": 전체 창 크기(모르면 0)}.
resume_id는 CLI에서 이 대화를 다시 이어받을 때 쓰는 ID.
"""
import array
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import wave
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


def chime_file():
    """알림음 파일(두 음). Windows 기본 알림음은 음량이 낮으면 게임 소리에 묻혀서 더 크게 만든다."""
    path = RUNTIME / "notify.wav"
    if not path.exists():
        rate = 44100
        samples = array.array("h")
        for freq, seconds in ((880, 0.18), (1320, 0.45)):
            count = int(rate * seconds)
            for i in range(count):
                fade = min(1, i / 200, (count - i) / 4000)  # 딱 끊기는 잡음 방지
                samples.append(int(20000 * fade * math.sin(2 * math.pi * freq * i / rate)))
        RUNTIME.mkdir(exist_ok=True)
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, rate, 0, "NONE", ""))
            out.writeframes(samples.tobytes())
    return str(path)


def notify_sound():
    """답변이 끝났음을 알림음으로 알린다. 기다리지 않고 바로 돌아온다."""
    if os.name != "nt":
        return
    import winsound
    try:
        winsound.PlaySound(chime_file(), winsound.SND_FILENAME | winsound.SND_ASYNC)
    except (OSError, RuntimeError):  # 소리를 못 내도 답변에는 지장이 없다
        pass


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
