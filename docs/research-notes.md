# 스텔라리스 AI 에이전트 — 검토 정리

작성일: 2026-12-28

## 결론

- 모드 형태로 붙일 수 있다. 단, **모드만으로는 안 되고 외부 프로그램이 필요**하다.
- DLL 연결은 공개된 프로젝트가 있어서 처음부터 분석하지 않아도 된다.
- 직접 만들 부분은 **에이전트의 판단 로직**이다.

## 모드에서 CLI 호출

직접 호출은 못 한다. 모드 스크립트에는 프로그램 실행이나 네트워크 기능이 없다.

간접 호출은 가능하다.

```
게임에서 "참모에게 묻기" 선택
  → 모드가 game.log 에 신호 기록   (log = "AI_REQUEST|advice")
  → 감시 프로그램이 발견
  → claude -p "..." 같은 CLI 실행
  → 별도 창에 답변 표시
```

- 로그 위치: `문서\Paradox Interactive\Stellaris\logs\game.log`
- 모드가 답을 스스로 읽어 올 방법은 없다.
- **확인 필요:** 게임 중에 로그가 바로 파일에 써지는지

## 연결 방식

| 방식 | 상태 읽기 | 명령 넣기 | 특징 |
|---|---|---|---|
| A. 조언만 | 자동 저장 파일 | 사람이 직접 | 가장 쉽고 모드가 없어도 됨 |
| B. 콘솔 활용 | 자동 저장 파일 | 명령 파일 생성 후 콘솔에서 `run` | DLL 불필요. 도전 과제·철인 모드 포기 |
| C. DLL 연결 | 실행 중인 게임 | 게임 내부 명령 호출 | 실시간. 게임 빌드가 바뀌면 안 돌아갈 수 있음 |

B는 설계안이며 직접 검증하지 않았다. 어떤 행동이 콘솔로 가능한지 실험해야 하고, 비용·조건을 건너뛰지 않게 모드 쪽에서 검사해야 한다.

## DLL과 게임 패치

- DLL이 그대로여도 `stellaris.exe`의 함수 위치와 데이터 배치가 바뀌면 동작하지 않을 수 있다.
- 대응: 스팀 베타 탭에서 게임 버전 고정, 패턴 검색 사용, DLL은 상태 읽기·명령 전달만 담당
- 분석 자료는 창작마당이 아니라 GitHub에 있다.

## 참고 프로젝트

| 저장소 | 내용 |
|---|---|
| [Yidhar/stellaris-mcp](https://github.com/Yidhar/stellaris-mcp) (MIT) | DLL 연결 + MCP 서버. `docs/REVERSE_ENGINEERING_CHEATSHEET.md` 포함. v0.8.3은 4.6.2 특정 빌드 전용 |
| [Yidhar/stellaris-launcher](https://github.com/Yidhar/stellaris-launcher) (MIT) | DLL 플러그인을 로드하는 런처 |
| [WDRSJ/stellaris-ai-player](https://github.com/WDRSJ/stellaris-ai-player) (MIT) | AI가 제국을 플레이. 4.6.2 |
| [zerger324/stellar-ai-helm](https://github.com/zerger324/stellar-ai-helm) | MCP 서버. 4.5.2 |
| [kissginaa/SLLM-Stellaris-Missive-](https://github.com/kissginaa/SLLM-Stellaris-Missive-) | AI 지도자와 대화. 4.5.2, 4.5.3 |
| [Dfintz/Stellaris_Overmind](https://github.com/Dfintz/Stellaris_Overmind) | 자동 저장을 읽는 조언 모드 제공. 4.4.6 |

버전 정보는 2026-12-28에 README·릴리스를 본 기준이다. 코드를 실행해 확인하지는 않았다.

## 첫 실험

1. 스팀의 게임 버전이 `stellaris-mcp` 릴리스와 맞는지 확인
2. 저장 파일 백업
3. 런처와 플러그인 설치
4. Claude를 연결해 "지금 내 제국 상황 알려줘" 시켜 보기

주의: 남이 만든 DLL은 게임 프로세스 안에서 내 권한으로 실행된다. 공식 릴리스만 받거나 소스에서 직접 빌드한다.

## 차별점 아이디어

- 한국어로 이유까지 설명해 주는 참모
- 성향(호전적, 상인형 등)이 뚜렷한 AI 제국
- 장기 전략을 기억하는 구조
