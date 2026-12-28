"""게임 안 창이 쓰는 것과 같은 방식으로 bridge.py에 질문 하나를 보낸다.

python bridge_test.py claude|gemini|zcode "질문"
"""
import subprocess
import sys
import threading
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
backend, question = sys.argv[1], sys.argv[2]
bridge = Path(__file__).resolve().parent.parent / "advisor" / "bridge.py"
proc = subprocess.Popen([sys.executable, "-B", "-X", "utf8", "-u", str(bridge), "--backend", backend],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
watchdog = threading.Timer(240, proc.kill)
watchdog.start()
proc.stdin.write(f"ask\t{question}\n".encode("utf-8"))
proc.stdin.flush()
answer, tools = [], []
for raw in proc.stdout:
    kind, _, data = raw.decode("utf-8").rstrip("\n").partition("\t")
    data = data.replace("\\n", "\n")
    if kind == "text":
        answer.append(data)
    elif kind == "tool":
        tools.append(data)
    elif kind == "error":
        print("오류:", data)
    elif kind == "done":
        print(f"[{backend}] {data}초 / 조회: {', '.join(tools) or '없음'}")
        break
print("".join(answer).strip()[:700])
proc.stdin.close()
try:
    proc.wait(20)
except subprocess.TimeoutExpired:
    proc.kill()
watchdog.cancel()
