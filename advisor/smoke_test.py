"""창을 띄워 버튼 질문 -> 입력칸 후속 질문을 자동으로 확인한다. Claude를 두 번 호출한다."""
import sys
import time
import tkinter as tk
from tkinter import ttk

from app import App

FOLLOW_UP = "방금 말한 것 중 첫 번째만 게임에서 어떻게 하는지 두 줄로 알려줘."


def wait(root, condition, seconds, what):
    end = time.time() + seconds
    while not condition():
        if time.time() > end:
            raise SystemExit(f"시간 초과: {what}")
        root.update()
        time.sleep(0.02)


def find_button(widget, label):
    if isinstance(widget, ttk.Button) and widget.cget("text") == label:
        return widget
    for child in widget.winfo_children():
        found = find_button(child, label)
        if found:
            return found
    return None


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    root = tk.Tk()
    app = App(root)
    wait(root, lambda: app.session is not None, 60, "연결")

    find_button(root, "경제 점검").invoke()
    assert app.busy, "버튼을 눌렀는데 질문이 전달되지 않음"
    wait(root, lambda: not app.busy, 300, "첫 답변")
    print("상태:", app.status.get())

    app.entry.insert("1.0", FOLLOW_UP)
    app.send_entry()
    assert app.busy and not app.entry.get("1.0", "end").strip(), "입력칸 전송 실패"
    wait(root, lambda: not app.busy, 300, "후속 답변")
    print("상태:", app.status.get())

    print(app.log.get("1.0", "end"))
    app.quit()


if __name__ == "__main__":
    main()
