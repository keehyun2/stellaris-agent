"""Antigravity CLI(agy, Gemini)를 조회 전용 조언자로 쓰는 연결부.

막는 장치는 셋이다. 조회 전용 중계 서버, PreToolUse 훅(agy_gate.py), 권한 거부 규칙.
"""
import json
import subprocess
import threading
import time

from cli_common import (HERE, NO_WINDOW, RUNTIME, Session, kill_tree, list_tools, proxy_command,
                        python_exe, require, tool_label)

WORK = RUNTIME / "agy"
DENIED = ("read_file", "write_file", "command", "read_url", "execute_url", "download_url")


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _quote(path):
    return f'"{path}"' if " " in str(path) else str(path)


def _prompt(tools):
    """agy는 도구 설명 파일을 읽어야 인자를 알 수 있는데 파일 읽기를 막았으므로 여기 적는다."""
    lines = [(HERE / "prompt.md").read_text(encoding="utf-8"), "",
             '도구는 call_mcp_tool에 ServerName="stellaris"로 부릅니다. 파일이나 다른 도구는 쓸 수 없습니다.',
             "도구 이름(인자, ?는 선택):"]
    for tool in tools:
        schema = tool.get("inputSchema") or {}
        required = set(schema.get("required") or [])
        arguments = ", ".join(k if k in required else k + "?" for k in schema.get("properties") or {})
        lines.append(f"- {tool['name']}({arguments})")
    return "\n".join(lines) + "\n"


class AgySession(Session):
    def __init__(self, model="", resume=None):
        super().__init__()
        self.resume_id = resume
        agy = require("agy", "Antigravity(Gemini)")
        proxy = proxy_command()
        tools = list_tools(proxy)

        _write(WORK / ".agents" / "mcp_config.json", json.dumps(
            {"mcpServers": {"stellaris": {"command": proxy[0], "args": proxy[1:]}}}, indent=1))
        gate = WORK / "gate.cmd"
        _write(gate, f'@"{python_exe()}" -I -B "{HERE / "agy_gate.py"}"\n')
        _write(WORK / ".agents" / "hooks.json", json.dumps({"stellaris-readonly": {"PreToolUse": [
            {"matcher": "*", "hooks": [{"type": "command", "command": _quote(gate), "timeout": 20}]}
        ]}}, indent=1))
        settings = WORK / "settings.json"
        _write(settings, json.dumps({"permissions": {
            "allow": ["mcp(stellaris/*)"], "deny": [f"{a}(*)" for a in DENIED]}}, indent=1))
        _write(WORK / "AGENTS.md", _prompt(tools))

        command = [agy, "--input-format", "stream-json", "--output-format", "stream-json",
                   "--no-server", "--disable-slash-commands", "--settings", str(settings)]
        if model:
            command += ["--model", model]
        if resume:
            command += ["--conversation", resume]
        self._log = open(WORK / "agy-stderr.log", "w", encoding="utf-8")
        self._proc = subprocess.Popen(
            command, cwd=WORK, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
            encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        self._started = time.monotonic()
        self._seen_tools = set()
        threading.Thread(target=self._read, daemon=True).start()
        self.emit("ready", {"model": model or "agy 기본값", "tools": len(tools)})

    def send(self, text):
        self._started = time.monotonic()
        self._proc.stdin.write(json.dumps(
            {"event": "user", "message": {"content": text}}, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def close(self):
        self._closing = True
        kill_tree(self._proc)
        self._log.close()

    def _read(self):
        for line in self._proc.stdout:
            try:
                self._handle(json.loads(line))
            except (ValueError, KeyError, TypeError) as exc:
                self.emit("error", f"응답을 해석하지 못했습니다: {exc}")
        code = self._proc.wait()
        self.emit("closed", f"agy가 종료됐습니다(코드 {code}). 자세한 내용: {WORK / 'agy-stderr.log'}")

    def _handle(self, message):
        if message.get("event") == "init":
            self.resume_id = message.get("conversation_id") or self.resume_id
        elif message.get("event") == "step_update":
            step = message["step_update"]
            # result의 usage는 대화 전체의 누적이라, 컨텍스트 크기는 요청별 값으로 잰다.
            usage = step.get("usage")
            if usage and step.get("step_type") == "agent_response":
                used = sum(usage.get(key) or 0 for key in (
                    "input_tokens", "cache_read_tokens", "output_tokens"))
                self.emit("context", {"used": used, "window": 0})
            if step.get("text_delta") and step.get("step_type") == "agent_response":
                self.emit("text", step["text_delta"])
            if step.get("step_type") != "tool":
                return
            name = step.get("tool_name")
            parameters = (step.get("tool_info") or {}).get("parameters") or {}
            if name == "call_mcp_tool" and parameters.get("ServerName") == "stellaris":
                key = step.get("step_index")
                if key not in self._seen_tools:
                    self._seen_tools.add(key)
                    self.emit("tool", tool_label(parameters.get("ToolName", "")))
                    self.emit("text", "\n")
            elif name != "finish" and step.get("state") == "DONE":
                # 훅이 막지 못한 도구가 실행됐다. 바로 끊는다.
                self.emit("error", f"허용하지 않은 도구({name})가 실행돼 대화를 중단했습니다.")
                kill_tree(self._proc)
        elif message.get("event") == "result":
            result = message["result"]
            if result.get("status") != "SUCCESS":
                self.emit("error", result.get("error") or f"agy 응답 상태: {result.get('status')}")
            self.emit("done", {"seconds": time.monotonic() - self._started,
                               "usage": result.get("usage", {})})
