"""선택할 수 있는 CLI 목록.

창 없이 시험:  python backends.py gemini "지금 내 제국 상황 알려줘" ["이어지는 질문"]
"""
import sys

from agy_session import AgySession
from session import AdvisorSession
from zcode_session import ZCodeSession

LABELS = {"claude": "Claude", "gemini": "Gemini", "zcode": "ZCode"}


def create_session(backend, claude_model="claude-opus-5-6", resume=None, persist=False):
    """Gemini와 ZCode는 각 CLI에 저장된 기본 모델을 쓴다.

    resume는 이어받을 대화의 ID. persist는 Claude의 대화 저장 여부(나머지는 항상 저장한다).
    """
    if backend == "claude":
        return AdvisorSession(claude_model, resume=resume, persist=persist)
    if backend == "gemini":
        return AgySession(resume=resume)
    if backend == "zcode":
        return ZCodeSession(resume=resume)
    raise RuntimeError(f"모르는 CLI입니다: {backend}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    session = create_session(sys.argv[1])
    try:
        for question in sys.argv[2:]:
            print(f"\n=== {question}")
            session.send(question)
            while True:
                kind, value = session.events.get(timeout=300)
                if kind == "text":
                    print(value, end="", flush=True)
                else:
                    print(f"\n[{kind}] {value}", flush=True)
                if kind in ("done", "closed"):
                    break
    finally:
        session.close()


if __name__ == "__main__":
    main()
