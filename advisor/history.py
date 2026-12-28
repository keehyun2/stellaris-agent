"""게임 안 창의 지난 대화. 대화 하나를 runtime/history 아래 JSON 파일 하나에 둔다.

화면에 다시 보여 줄 글과, CLI에서 대화를 이어받을 ID를 함께 저장한다.
"""
import json
import os
import re
import secrets
import threading
import time

from cli_common import RUNTIME

_saving = threading.Lock()  # 질문을 받는 쪽과 답을 넘기는 쪽이 함께 저장한다
FOLDER = RUNTIME / "history"
ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
LIMIT = 30  # 목록에 보여 줄 개수. 파일은 지우지 않는다.


class Record:
    def __init__(self, backend, data=None):
        data = data or {}
        self.id = data.get("id") or time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        self.backend = data.get("backend") or backend
        self.resume_id = data.get("resume_id")
        self.context = data.get("context")
        self.messages = data.get("messages") or []  # [역할, 글]. 역할: you, advisor, error
        self.updated = data.get("updated") or time.time()

    def add(self, role, text):
        self.messages.append([role, text])
        self.updated = time.time()

    def title(self):
        first = next((text for role, text in self.messages if role == "you"), "")
        first = " ".join(first.split()).replace("##", "# #")  # ##은 창에서 ID 표시로 읽힌다
        return first[:40] + ("…" if len(first) > 40 else "")

    def save(self):
        FOLDER.mkdir(parents=True, exist_ok=True)
        path = FOLDER / f"{self.id}.json"
        temporary = path.with_suffix(".tmp")
        with _saving:
            temporary.write_text(json.dumps({
                "id": self.id, "backend": self.backend, "resume_id": self.resume_id,
                "context": self.context, "updated": self.updated, "messages": self.messages,
            }, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, path)  # 쓰는 중에 게임이 꺼져도 이전 내용이 남는다


def load(record_id):
    if not ID.fullmatch(record_id):
        raise RuntimeError("대화 ID가 올바르지 않습니다.")
    data = json.loads((FOLDER / f"{record_id}.json").read_text(encoding="utf-8"))
    return Record(data["backend"], data)


def recent():
    records = []
    for path in FOLDER.glob("*.json"):
        try:
            records.append(load(path.stem))
        except (OSError, ValueError, KeyError, RuntimeError):
            continue  # 손상된 파일은 건너뛴다
    return sorted(records, key=lambda r: r.updated, reverse=True)[:LIMIT]
