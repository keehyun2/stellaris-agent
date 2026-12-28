"""게임 안 오버레이(DLL)의 도우미. DLL이 자식 프로세스로 띄우고 stdin/stdout으로 주고받는다.

한 줄에 한 메시지: 종류<TAB>내용  (내용의 \\ 와 줄바꿈은 \\\\ 와 \\n 으로 바꾼다)
  받는 것: ask, new
  보내는 것: ready, text, tool, done, error
"""
import argparse
import queue
import re
import sys
import threading

from backends import LABELS, create_session

_lock = threading.Lock()


def emit(kind, data=""):
    data = str(data).replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n")
    with _lock:
        sys.stdout.buffer.write(f"{kind}\t{data}\n".encode("utf-8"))
        sys.stdout.buffer.flush()


def unescape(data):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) == "n" else m.group(1), data)


class Conversation:
    def __init__(self, backend, model):
        self.session = create_session(backend, model)
        self.stopped = False
        self.answer_started = False
        threading.Thread(target=self._forward, daemon=True).start()

    def ask(self, text):
        self.answer_started = False
        self.session.send(text)

    def close(self):
        self.stopped = True
        self.session.close()

    def _forward(self):
        while not self.stopped:
            try:
                kind, value = self.session.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.stopped:
                return
            if kind == "text":
                if not self.answer_started:
                    value = value.lstrip("\n")
                    if not value:
                        continue
                    self.answer_started = True
                emit("text", value)
            elif kind == "tool":
                emit("tool", value)
            elif kind == "done":
                emit("done", f"{value['seconds']:.0f}")
            elif kind == "error":
                emit("error", value)
                emit("done", "0")
            elif kind == "closed":
                self.stopped = True
                emit("error", value)
                emit("done", "0")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="claude-opus-5-6")
    parser.add_argument("--backend", default="claude", choices=sorted(LABELS))
    args = parser.parse_args()

    conversation = None
    for line in sys.stdin.buffer:  # DLL이 파이프를 닫으면 끝난다
        kind, _, data = line.decode("utf-8", "replace").rstrip("\r\n").partition("\t")
        try:
            if kind == "new" and conversation:
                conversation.close()
                conversation = None
            if conversation is None or conversation.stopped:
                conversation = Conversation(args.backend, args.model)
                emit("ready")
            if kind == "ask":
                conversation.ask(unescape(data))
        except Exception as exc:  # 게임 안 창에 그대로 보여 준다
            emit("error", exc)
            emit("done", "0")
    if conversation:
        conversation.close()


if __name__ == "__main__":
    main()
