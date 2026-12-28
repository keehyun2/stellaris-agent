"""Claude Code CLI를 헤드리스로 띄워 조회 전용 스텔라리스 조언자로 쓰는 연결부.

창 없이 시험:  python session.py "지금 내 제국 상황 알려줘"
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from cli_common import kill_tree

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / "runtime"  # claude의 작업 폴더(설정 파일, 오류 로그)
SERVER_JS = (Path.home() / "Documents" / "Paradox Interactive" / "Stellaris" / "plugins"
             / "stellaris-mcp" / "mcp-server" / "dist" / "index.js")
READ_ONLY = re.compile(r"^stellaris_(get|list|find)_")
RULES_PY = HERE / "rules_server.py"  # 설치된 게임의 규칙 파일 조회
RULES_TOOLS = ("stellaris_find_rules", "stellaris_get_rule")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def list_server_tools(node):
    """MCP 서버에 도구 이름 목록을 직접 묻는다. 플러그인이 갱신돼도 목록이 따라간다."""
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "advisor", "version": "0.1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    proc = subprocess.Popen(
        [node, str(SERVER_JS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, encoding="utf-8", creationflags=NO_WINDOW)
    watchdog = threading.Timer(20, proc.kill)
    watchdog.start()
    try:
        proc.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        proc.stdin.flush()
        for line in proc.stdout:
            msg = json.loads(line)
            if msg.get("id") == 2:
                return [t["name"] for t in msg["result"]["tools"]]
        raise RuntimeError("MCP 서버가 도구 목록을 주지 않았습니다.")
    finally:
        watchdog.cancel()
        proc.kill()


class AdvisorSession:
    """claude 프로세스 하나 = 대화 하나. 결과는 events 큐에 (종류, 값)으로 쌓인다.

    종류: ready, text, tool, context, done, error, closed
    persist를 켜야 CLI가 대화를 저장해서 resume_id로 이어받을 수 있다.
    """

    def __init__(self, model, effort="medium", resume=None, persist=False):
        claude, node = shutil.which("claude"), shutil.which("node")
        if not claude or not node:
            raise RuntimeError("claude 또는 node 실행 파일을 찾지 못했습니다.")
        if not SERVER_JS.exists():
            raise RuntimeError(f"stellaris-mcp 서버가 없습니다: {SERVER_JS}")

        names = list_server_tools(node)
        self.allowed = {f"mcp__stellaris__{n}" for n in names if READ_ONLY.match(n)}
        blocked = [f"mcp__stellaris__{n}" for n in names if not READ_ONLY.match(n)]
        self.allowed |= {f"mcp__rules__{n}" for n in RULES_TOOLS}
        python = Path(sys.executable).with_name("python.exe")  # 창 모드(pythonw)에서도 콘솔판을 쓴다

        RUNTIME.mkdir(exist_ok=True)
        mcp_config = RUNTIME / "mcp.json"
        mcp_config.write_text(json.dumps({"mcpServers": {
            "stellaris": {"command": node, "args": [str(SERVER_JS)]},
            "rules": {"command": str(python), "args": ["-I", "-B", "-X", "utf8", str(RULES_PY)]},
        }}), encoding="utf-8")

        command = [
            claude, "-p",
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--include-partial-messages",
            "--model", model, "--effort", effort,
            "--system-prompt", (HERE / "prompt.md").read_text(encoding="utf-8"),
            # 안전장치: 내장 도구 없음, 사용자 설정 무시, 조회 도구만 허용.
            "--tools", "",
            "--restricted",
            "--strict-mcp-config", "--mcp-config", str(mcp_config),
            "--permission-mode", "dontAsk",
            "--allowedTools", ",".join(sorted(self.allowed)),
            "--disallowedTools", ",".join(blocked),
            "--disable-slash-commands",
        ]
        if not persist:
            command.append("--no-session-persistence")
        if resume:
            command += ["--resume", resume]
        self.resume_id = resume
        self._persist = persist
        self._model, self._window, self._usage = model, 0, {}
        env = dict(os.environ,
                   ENABLE_TOOL_SEARCH="false",  # 조회 도구를 처음부터 모두 싣는다
                   CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
                   # 게임 쪽 통로는 한 번에 한 연결만 받는다. 다른 창이 잡고 있으면 끝없이
                   # 기다리지 말고 오류로 돌려받는다.
                   MCP_TOOL_TIMEOUT="20000")

        self.events = queue.Queue()
        self._closing = False
        self._log = open(RUNTIME / "claude-stderr.log", "w", encoding="utf-8")
        self._proc = subprocess.Popen(
            command, cwd=RUNTIME, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._log, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, text):
        message = {"type": "user", "message": {
            "role": "user", "content": [{"type": "text", "text": text}]}}
        self._proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def close(self):
        self._closing = True
        try:
            self._proc.stdin.close()
            self._proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            kill_tree(self._proc)  # 남은 MCP 서버가 게임 통로를 잡지 않게
        self._log.close()

    def _read(self):
        for line in self._proc.stdout:
            try:
                self._handle(json.loads(line))
            except (ValueError, KeyError, TypeError) as exc:
                self.events.put(("error", f"응답을 해석하지 못했습니다: {exc}"))
        if not self._closing:
            code = self._proc.wait()
            self.events.put(("closed", f"claude가 종료됐습니다(코드 {code}). "
                                       f"자세한 내용: {RUNTIME / 'claude-stderr.log'}"))

    def _handle(self, msg):
        kind = msg.get("type")
        if kind == "system" and msg.get("subtype") == "init":
            # 허용 목록 밖의 도구가 보이면 대화를 시작하지 않는다.
            extra = sorted(set(msg.get("tools", [])) - self.allowed)
            if extra:
                self._proc.kill()
                self.events.put(("error", "허용하지 않은 도구가 있어 중단했습니다: " + ", ".join(extra)))
                return
            self._model = msg.get("model") or self._model
            if self._persist:
                self.resume_id = msg.get("session_id") or self.resume_id
            self.events.put(("ready", {"model": msg.get("model"),
                                       "tools": len(msg.get("tools", [])),
                                       "servers": msg.get("mcp_servers", [])}))
        elif kind == "stream_event":
            event = msg.get("event", {})
            # 컨텍스트 크기는 마지막 요청 하나의 사용량이다. result의 합계는 요청마다 더해져서 쓸 수 없다.
            if event.get("type") == "message_start":
                self._usage = dict(event.get("message", {}).get("usage") or {})
            elif event.get("type") == "message_delta":
                self._usage.update(event.get("usage") or {})
                self._put_context()
            elif event.get("type") == "content_block_start":
                block = event.get("content_block", {})
                if block.get("type") == "tool_use":
                    self.events.put(("tool", block["name"].split("__")[-1].removeprefix("stellaris_")))
                elif block.get("type") == "text":
                    self.events.put(("text", "\n"))
            elif event.get("type") == "content_block_delta":
                delta = event.get("delta", {})
                if delta.get("type") == "text_delta":
                    self.events.put(("text", delta["text"]))
        elif kind == "result":
            if msg.get("is_error"):
                detail = msg.get("result") or msg.get("subtype")
                self.events.put(("error", str(detail)))
            models = msg.get("modelUsage") or {}
            used_model = models.get(self._model)
            window = (used_model or {}).get("contextWindow") or max(
                (m.get("contextWindow", 0) for m in models.values()), default=0)
            if window:
                self._window = window
                self._put_context()
            self.events.put(("done", {"seconds": msg.get("duration_ms", 0) / 1000,
                                      "usage": msg.get("usage", {}),
                                      "turns": msg.get("num_turns"),
                                      "cost": msg.get("total_cost_usd")}))

    def _put_context(self):
        used = sum(self._usage.get(key) or 0 for key in (
            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
        if used:
            self.events.put(("context", {"used": used, "window": self._window}))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    question = " ".join(sys.argv[1:]) or "지금 내 제국 상황 알려줘"
    session = AdvisorSession(model="claude-opus-5-6")
    session.send(question)
    try:
        while True:
            kind, value = session.events.get(timeout=300)
            if kind == "text":
                print(value, end="", flush=True)
            else:
                print(f"\n[{kind}] {value}", flush=True)
            if kind in ("done", "closed"):
                break
    finally:
        session.close()


if __name__ == "__main__":
    main()
