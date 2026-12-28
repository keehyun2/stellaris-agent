"""Antigravity CLI의 PreToolUse 훅. stellaris MCP 조회 말고는 모든 도구를 거부한다.

파일·명령·웹·하위 에이전트처럼 권한 규칙으로 다 막기 어려운 도구까지 여기서 끊는다.
"""
import json
import sys

try:
    call = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace")).get("toolCall") or {}
    name = call.get("name")
    allow = name == "finish" or (name == "call_mcp_tool"
                                 and (call.get("args") or {}).get("ServerName") == "stellaris")
except Exception:
    allow = False
print(json.dumps({"decision": "allow" if allow else "deny",
                  "reason": "" if allow else "Only the read-only stellaris tools may be used."}))
