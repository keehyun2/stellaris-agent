"""게임 위에 띄워 두는 스텔라리스 한국어 조언 창. 실행: run.cmd"""
import ctypes
import queue
import threading
import tkinter as tk
from tkinter import ttk

from backends import LABELS, create_session
from cli_common import notify_sound

MODELS = ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]
QUICK = [
    ("현황 요약", "지금 내 제국 상황 알려줘."),
    ("뭐 하지?", "지금 가장 먼저 해야 할 일 세 가지를 이유와 함께 알려줘."),
    ("경제 점검", "자원 수지를 점검하고 부족하거나 곧 문제가 될 것을 알려줘."),
    ("연구 추천", "지금 고를 수 있는 연구 후보 중에 무엇이 좋은지 이유와 함께 추천해줘."),
]
FONT = ("Malgun Gothic", 11)


class App:
    def __init__(self, root):
        self.root = root
        self.session = None
        self.generation = 0
        self.busy = False
        self.answer_started = False
        self.started = queue.Queue()  # (세대, 세션 또는 예외)

        root.title("Stellaris 조언자")
        width = 560
        height = min(860, root.winfo_screenheight() - 140)
        root.geometry(f"{width}x{height}+{root.winfo_screenwidth() - width - 16}+60")
        root.minsize(420, 420)
        root.protocol("WM_DELETE_WINDOW", self.quit)

        top = ttk.Frame(root, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        self.backend = tk.StringVar(value=LABELS["claude"])
        backend_box = ttk.Combobox(top, textvariable=self.backend, values=list(LABELS.values()),
                                   state="readonly", width=8)
        backend_box.pack(side="left", padx=(0, 6))
        backend_box.bind("<<ComboboxSelected>>", lambda _e: self.change_backend())
        self.model = tk.StringVar(value=MODELS[0])
        self.model_box = ttk.Combobox(top, textvariable=self.model, values=MODELS,
                                      state="readonly", width=18)
        self.model_box.pack(side="left")
        self.model_box.bind("<<ComboboxSelected>>", lambda _e: self.new_chat())
        ttk.Button(top, text="새 대화 / 중지", command=self.new_chat).pack(side="left", padx=6)
        self.topmost = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="항상 위", variable=self.topmost,
                        command=self.apply_topmost).pack(side="right")

        self.status = tk.StringVar()
        ttk.Label(root, textvariable=self.status, padding=(10, 0)).pack(fill="x")

        # 아래쪽 영역을 먼저 붙여야 창을 줄여도 입력칸이 남는다.
        bottom = ttk.Frame(root, padding=8)
        bottom.pack(side="bottom", fill="x")
        quick = ttk.Frame(bottom)
        quick.pack(fill="x", pady=(0, 6))
        for label, question in QUICK:
            ttk.Button(quick, text=label,
                       command=lambda q=question: self.ask(q)).pack(side="left", padx=(0, 4))
        row = ttk.Frame(bottom)
        row.pack(fill="x")
        self.send_button = ttk.Button(row, text="보내기", command=self.send_entry)
        self.send_button.pack(side="right", fill="y", padx=(6, 0))
        self.entry = tk.Text(row, height=3, wrap="word", font=FONT, undo=True)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self.on_return)

        middle = ttk.Frame(root, padding=(8, 4, 8, 0))
        middle.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(middle)
        scroll.pack(side="right", fill="y")
        self.log = tk.Text(middle, wrap="word", font=FONT, state="disabled",
                           padx=8, pady=8, spacing3=3, yscrollcommand=scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.log.yview)
        self.log.tag_config("you", foreground="#0b5394", spacing1=10)
        self.log.tag_config("note", foreground="#777777")
        self.log.tag_config("error", foreground="#b00020")

        self.apply_topmost()
        self.write("게임 상태를 조회해서 답합니다. 게임을 조작하지는 않습니다.\n"
                   "Enter로 보내고, Shift+Enter로 줄을 바꿉니다.\n", "note")
        self.new_chat(first=True)
        self.entry.focus_set()
        self.poll()

    def apply_topmost(self):
        self.root.attributes("-topmost", self.topmost.get())

    def write(self, text, tag=None):
        at_end = self.log.yview()[1] >= 0.98  # 위를 읽는 중이면 끌어내리지 않는다
        self.log.config(state="normal")
        self.log.insert("end", text, tag)
        self.log.config(state="disabled")
        if at_end or tag == "you":
            self.log.see("end")

    def set_busy(self, busy, status):
        self.busy = busy
        self.send_button.state(["disabled"] if busy or not self.session else ["!disabled"])
        self.status.set(status)

    def backend_name(self):
        return next(name for name, label in LABELS.items() if label == self.backend.get())

    def change_backend(self):
        # 모델 목록은 Claude 전용이다. 다른 CLI는 각자 저장된 기본 모델을 쓴다.
        self.model_box.state(["!disabled"] if self.backend_name() == "claude" else ["disabled"])
        self.new_chat()

    def new_chat(self, first=False):
        self.generation += 1
        if self.session:
            self.session.close()
            self.session = None
        if not first:
            self.write("\n— 새 대화 —\n", "note")
        self.set_busy(False, "연결 준비 중…")
        threading.Thread(target=self.start_session,
                         args=(self.generation, self.backend_name(), self.model.get()),
                         daemon=True).start()

    def start_session(self, generation, backend, model):
        try:
            self.started.put((generation, create_session(backend, model)))
        except Exception as exc:  # 창에 그대로 보여 준다
            self.started.put((generation, exc))

    def on_return(self, event):
        if event.state & 0x0001:  # Shift
            return None
        # 한글 조합 중 Enter면 마지막 글자가 들어온 뒤에 읽는다.
        self.root.after(20, self.send_entry)
        return "break"

    def send_entry(self):
        text = self.entry.get("1.0", "end").strip()
        if text and self.ask(text):
            self.entry.delete("1.0", "end")

    def ask(self, text):
        if self.busy or not self.session:
            return False
        try:
            self.session.send(text)
        except OSError as exc:
            self.write(f"\n보내지 못했습니다: {exc}. '새 대화'를 눌러 주세요.\n", "error")
            return False
        self.write(f"\n나: {text}\n", "you")
        self.answer_started = False
        self.set_busy(True, "생각 중…")
        return True

    def poll(self):
        while not self.started.empty():
            generation, result = self.started.get()
            if generation != self.generation:
                if not isinstance(result, Exception):
                    result.close()
            elif isinstance(result, Exception):
                self.write(f"\n시작하지 못했습니다: {result}\n", "error")
                self.set_busy(False, "연결 실패")
            else:
                self.session = result
                self.set_busy(False, "준비됨")

        while self.session and not self.session.events.empty():
            kind, value = self.session.events.get()
            if kind == "text":
                if not self.answer_started:
                    value = value.lstrip("\n")
                    if not value:
                        continue
                    self.answer_started = True
                    self.write("\n")
                self.write(value)
                self.status.set("답하는 중…")
            elif kind == "tool":
                self.status.set(f"게임 조회 중: {value}")
            elif kind == "done":
                self.write("\n")
                self.set_busy(False, f"준비됨 (답변 {value['seconds']:.0f}초)")
                notify_sound()
            elif kind == "error":
                self.write(f"\n{value}\n", "error")
                self.set_busy(False, "오류")
            elif kind == "closed":
                self.write(f"\n{value}\n'새 대화'를 눌러 다시 연결하세요.\n", "error")
                self.session.close()
                self.session = None
                self.set_busy(False, "연결 끊김")
                notify_sound()
        self.root.after(50, self.poll)

    def quit(self):
        if self.session:
            self.session.close()
        self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 125% 배율에서 흐려지지 않게
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
