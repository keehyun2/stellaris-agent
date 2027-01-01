"""게임 안 오버레이(DLL)의 도우미. DLL이 자식 프로세스로 띄우고 stdin/stdout으로 주고받는다.

한 줄에 한 메시지: 종류<TAB>내용  (내용의 \\ 와 줄바꿈은 \\\\ 와 \\n 으로 바꾼다)
  받는 것: ask 질문, new, list, open ID
  보내는 것: ready, text, tool, done, error
            context 사용<TAB>전체(모르면 0)
            list의 답: item ID<TAB>표시이름 (여러 줄), listed
            open의 답: opened, backend 이름, past 역할<TAB>글 (여러 줄), context, loaded
            note 안내문
"""
import argparse
import queue
import re
import sys
import threading
import time

import history
from backends import LABELS, create_session
from cli_common import notify_sound

_lock = threading.Lock()

# 이어받은 대화에는 예전에 조회한 수치가 남아 있다.
RESUMED = ("(지난 대화를 이어갑니다. 그 사이 게임 상태가 바뀌었을 수 있으니 "
           "수치는 다시 조회해서 답하세요.)\n")


def emit(kind, data=""):
    data = str(data).replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n")
    with _lock:
        sys.stdout.buffer.write(f"{kind}\t{data}\n".encode("utf-8"))
        sys.stdout.buffer.flush()


def unescape(data):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) == "n" else m.group(1), data)


def emit_context(context):
    if context:
        emit("context", f"{context['used']}\t{context['window']}")


class Conversation:
    """대화 기록 하나에 CLI 세션 하나."""

    def __init__(self, record, model):
        self.record = record
        self.stopped = False
        self.answer = ""
        self.resumed = record.resume_id is not None
        self.forgotten = bool(record.messages) and not self.resumed
        self.session = create_session(record.backend, model, resume=record.resume_id, persist=True)
        threading.Thread(target=self._forward, daemon=True).start()

    def ask(self, text):
        self.answer = ""
        if self.forgotten:
            emit("note", "이전 대화 내용은 AI에게 전달되지 않습니다.")
            self.forgotten = False
        self.record.add("you", text)
        self.session.send(RESUMED + text if self.resumed else text)
        self.resumed = False
        self.record.save()

    def close(self):
        self.stopped = True
        self.session.close()

    def _keep_resume_id(self):
        resume_id = self.session.resume_id
        if resume_id and resume_id != self.record.resume_id:
            self.record.resume_id = resume_id
            self.record.save()

    def _finish(self):
        if self.answer:
            self.record.add("advisor", self.answer)
            self.answer = ""
        self.record.save()

    def _fail(self, message):
        emit("error", message)
        if self.answer:
            self.record.add("advisor", self.answer)
            self.answer = ""
        self.record.add("error", str(message))

    def _forward(self):
        while not self.stopped:
            try:
                kind, value = self.session.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.stopped:
                return
            try:
                self._keep_resume_id()
                if kind == "text":
                    if not self.answer:
                        value = value.lstrip("\n")
                        if not value:
                            continue
                    self.answer += value
                    emit("text", value)
                elif kind == "tool":
                    emit("tool", value)
                elif kind == "context":
                    self.record.context = value
                    emit_context(value)
                elif kind == "done":
                    emit("done", f"{value['seconds']:.0f}")
                    notify_sound()
                    self._finish()
                elif kind == "error":
                    self._fail(value)
                    emit("done", "0")
                    self._finish()
                elif kind == "closed":
                    self.stopped = True
                    self._fail(value)
                    emit("done", "0")
                    notify_sound()
                    self._finish()
            except OSError as exc:  # 기록을 못 써도 대화는 계속한다
                emit("note", f"대화 기록을 저장하지 못했습니다: {exc}")


class Bridge:
    def __init__(self, backend, model):
        self.backend, self.model = backend, model
        self.record = None
        self.conversation = None

    def close(self):
        if self.conversation:
            self.conversation.close()
            self.conversation = None

    def new(self):
        self.close()
        self.record = None

    def ask(self, text):
        if self.conversation is None or self.conversation.stopped:
            self.close()
            if self.record is None:
                self.record = history.Record(self.backend)
            self.conversation = Conversation(self.record, self.model)
            emit("ready")
        self.conversation.ask(text)

    def list(self):
        for record in history.recent():
            when = time.strftime("%m-%d %H:%M", time.localtime(record.updated))
            label = LABELS.get(record.backend, record.backend)
            emit("item", f"{record.id}\t{when} · {label} · {record.title()}")
        emit("listed")

    def open(self, record_id):
        record = history.load(record_id)
        if record.backend not in LABELS:
            raise RuntimeError(f"모르는 CLI의 대화입니다: {record.backend}")
        self.new()
        self.record = record
        emit("opened")
        emit("backend", record.backend)
        for role, text in record.messages:
            emit("past", f"{role}\t{text}")
        emit_context(record.context)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="claude-opus-5-6")
    parser.add_argument("--backend", default="claude", choices=sorted(LABELS))
    args = parser.parse_args()

    bridge = Bridge(args.backend, args.model)
    for line in sys.stdin.buffer:  # DLL이 파이프를 닫으면 끝난다
        kind, _, data = line.decode("utf-8", "replace").rstrip("\r\n").partition("\t")
        try:
            if kind == "ask":
                bridge.ask(unescape(data))
            elif kind == "new":
                bridge.new()
            elif kind == "list":
                bridge.list()
            elif kind == "open":
                try:
                    bridge.open(unescape(data))
                finally:
                    emit("loaded")
        except Exception as exc:  # 게임 안 창에 그대로 보여 준다
            emit("error", exc)
            if kind == "ask":
                emit("done", "0")
    bridge.close()


if __name__ == "__main__":
    main()
