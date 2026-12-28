"""규칙 조회 도구를 붙였을 때와 뺐을 때의 토큰 사용량을 비교한다.

python measure_tokens.py on|off "질문"
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "advisor"))
sys.dont_write_bytecode = True
import session  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
mode, question = sys.argv[1], sys.argv[2]
if mode == "off":
    session.RULES_PY = Path("없는_파일.py")  # 서버가 뜨지 않아 도구가 빠진다

advisor = session.AdvisorSession(model="claude-opus-5-6")
advisor.send(question)
tools, answer = [], []
try:
    while True:
        kind, value = advisor.events.get(timeout=300)
        if kind == "tool":
            tools.append(value)
        elif kind == "text":
            answer.append(value)
        elif kind == "ready":
            print("도구 수:", value["tools"])
        elif kind == "error":
            print("오류:", value)
        elif kind == "done":
            usage = value["usage"]
            fresh = usage.get("input_tokens", 0)
            written = usage.get("cache_creation_input_tokens", 0)
            cached = usage.get("cache_read_input_tokens", 0)
            print(f"[{mode}] {question}")
            print(f"입력 합계 {fresh + written + cached} (새로 {fresh}, 캐시 쓰기 {written}, 캐시 읽기 {cached})"
                  f" / 출력 {usage.get('output_tokens')} / 요청 {value['turns']} / {value['seconds']:.0f}초"
                  f" / 환산 ${value['cost']:.3f}")
            print("조회:", ", ".join(tools) or "없음")
            break
        elif kind == "closed":
            print(value)
            break
finally:
    advisor.close()
if "--answer" in sys.argv:
    print("".join(answer).strip())
