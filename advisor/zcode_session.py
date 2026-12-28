"""ZCode CLI(GLM)를 조회 전용 조언자로 쓰는 연결부.

질문마다 프로세스를 하나 띄우고 --resume으로 대화를 잇는다. 설정 파일을 따로 지정해서
사용자의 ZCode 설정(MCP, 훅, 플러그인)은 쓰지도 바꾸지도 않는다.
막는 장치: 조회 전용 중계 서버, 내장 도구 제거, 도구 개수 검사.
"""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from cli_common import (HERE, NO_WINDOW, RUNTIME, Session, kill_tree, list_tools, proxy_command,
                        require, tool_label)

WORK = RUNTIME / "zcode"
PREFIX = "mcp__stellaris__"
BUILTINS = ("AskUserQuestion Bash Edit EnterPlanMode ExitPlanMode Read TaskStop TodoRead TodoWrite "
            "WebFetch WebSearch Write Glob Grep LS NotebookEdit Agent Skill ListSessions ReadSession "
            "CreateSession ForkSession SendToSession WaitSessions InterruptSession RenameSession "
            "ListModels mcp__web_reader__webReader")


class ZCodeSession(Session):
    def __init__(self, model="", resume=None):
        super().__init__()
        shim = Path(require("zcode", "ZCode"))
        script = shim.parent / "node_modules" / "zcode-app-cli" / "bin" / "zcode.js"
        if not script.exists():
            raise RuntimeError(f"ZCode 실행 스크립트가 없습니다: {script}")
        proxy = proxy_command()
        self._allowed = {PREFIX + t["name"] for t in list_tools(proxy)}

        WORK.mkdir(parents=True, exist_ok=True)
        settings = WORK / "setting.json"
        settings.write_text(json.dumps({
            "features": {"mcp": True, "subagent": False, "skill": False, "rewind": False},
            "plugins": {"enabled": False},
            "skills": {"enabled": False},
            "memory": {"autoConsolidate": False},
            "storage": {"sessionDbPath": str(WORK / "sessions.sqlite")},
            "permission": {"mode": "build", "allowedTools": sorted(self._allowed)},
            "mcp": {"servers": {"stellaris": {"type": "stdio", "command": proxy[0], "args": proxy[1:]}}},
        }, indent=1), encoding="utf-8")
        (WORK / "AGENTS.md").write_text((HERE / "prompt.md").read_text(encoding="utf-8"),
                                        encoding="utf-8")

        # --mode를 주면 설정 파일의 허용 목록이 적용되지 않는다. 모드는 설정 파일로만 정한다.
        self._command = [require("node", "Node.js"), str(script), "--cwd", str(WORK),
                         "--output-format", "stream-json", "--disallowed-tools", BUILTINS]
        if model:
            self._command += ["--model", model]
        self._env = dict(os.environ, ZCODE_CLI_SETTINGS_FILE=str(settings))
        self.resume_id = resume
        self._proc = None
        self.emit("ready", {"model": model or "zcode 기본값", "tools": len(self._allowed)})

    def send(self, text):
        command = self._command + (["--resume", self.resume_id] if self.resume_id else [])
        command.append(f"--prompt={text}")
        log = open(WORK / "zcode-stderr.log", "w", encoding="utf-8")
        self._proc = subprocess.Popen(
            command, cwd=WORK, env=self._env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=log, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        threading.Thread(target=self._read, args=(self._proc, log), daemon=True).start()

    def close(self):
        self._closing = True
        if self._proc:
            kill_tree(self._proc)

    def _read(self, proc, log):
        started, finished = time.monotonic(), False
        try:
            for line in proc.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if message.get("type") == "result":
                    finished = True
                    self.resume_id = message.get("sessionId") or self.resume_id
                    self.emit("done", {"seconds": time.monotonic() - started,
                                       "usage": message.get("usage", {})})
                elif not self._handle(message):
                    kill_tree(proc)
                    break
            proc.wait()
        finally:
            log.close()
        if not finished:
            self.emit("error", f"ZCode가 답을 끝내지 못했습니다. 자세한 내용: {WORK / 'zcode-stderr.log'}")
            self.emit("done", {"seconds": time.monotonic() - started})

    def _handle(self, message):
        """계속해도 되면 True."""
        payload = message.get("payload") or {}
        self.resume_id = message.get("sessionId") or self.resume_id  # 답하는 중에 끊어도 남게
        if "contextWindow" in payload and payload.get("querySource") == "main_turn":
            usage = payload.get("usage") or {}  # 요청 하나의 사용량. 입력에 캐시 읽기가 들어 있다.
            self.emit("context", {"used": (usage.get("inputTokens") or 0) + (usage.get("outputTokens") or 0),
                                  "window": payload["contextWindow"] or 0})
        count = payload.get("toolCount")
        if count is not None and count != len(self._allowed):
            self.emit("error", f"도구 구성이 예상과 달라 중단했습니다(예상 {len(self._allowed)}개, "
                               f"실제 {count}개). ZCode가 업데이트됐을 수 있습니다.")
            return False
        kind = payload.get("kind")
        if kind == "text_delta":
            self.emit("text", payload.get("delta", ""))
        elif kind == "text_start":
            self.emit("text", "\n")
        elif kind == "tool_call":
            name = payload.get("toolName", "")
            if name not in self._allowed:
                self.emit("error", f"허용하지 않은 도구({name})를 불러 중단했습니다.")
                return False
            self.emit("tool", tool_label(name))
        return True
