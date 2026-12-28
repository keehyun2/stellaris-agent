# Stellaris 게임 안 AI 조언자

Stellaris 화면 안에 한국어 채팅창을 띄우고, 실행 중인 게임 상태를 조회해 답하는 조언자입니다.
게임을 **읽기만** 하고 조작하지 않습니다.

- 게임 안 채팅창 (`Ctrl+Shift+C`, 한글 입력 지원) — `overlay/`
- 같은 기능의 별도 창 — `advisor/run.cmd`
- CLI 선택: **Claude Code**, **Antigravity CLI(Gemini)**, **ZCode**
- 건물·기술 등의 비용과 효과는 설치된 게임의 규칙 파일에서 확인
- 게임 안 창: 지난 대화를 다시 열어 이어서 질문, 지금 대화의 컨텍스트 크기 표시

비공식 개인 프로젝트이며 Paradox Interactive, Anthropic, Google, Z.ai와 관계가 없습니다.

## 주의

- DLL이 게임 프로세스 안에서 **내 권한으로** 실행됩니다. 코드를 확인하고 직접 빌드해서 쓰세요.
- 질문과 조회한 게임 상태는 고른 CLI의 서비스(Anthropic, Google, Z.ai)로 전송됩니다.
- 질문할 때마다 해당 서비스의 사용량이 듭니다.

## 확인한 환경

Windows 11, Stellaris 4.6.2 (Steam, DirectX 11), stellaris-mcp v0.8.3,
stellaris-launcher v0.1.19, Python 3.13, Node.js 26. 다른 버전에서는 확인하지 않았습니다.

## 준비물

1. [Yidhar/stellaris-launcher](https://github.com/Yidhar/stellaris-launcher)의 `stl.exe`
2. [Yidhar/stellaris-mcp](https://github.com/Yidhar/stellaris-mcp) 플러그인. 설치한 뒤
   `문서\Paradox Interactive\Stellaris\plugins\stellaris-mcp\mcp-server`에서 `npm ci --ignore-scripts`
3. 쓸 CLI를 하나 이상 설치하고 로그인: `claude`, `agy`, `zcode`(`zcode-app-cli`)
4. Visual Studio 2022 Build Tools (C++)

## 빌드와 설치

```
git clone https://github.com/ocornut/imgui overlay/deps/imgui
git -C overlay/deps/imgui checkout f1cc2ae15e53a861a874c3034aae6798fde194ab
git clone https://github.com/TsudaKageyu/minhook overlay/deps/minhook
git -C overlay/deps/minhook checkout c3fcafdc10146beb5919319d0683e44e3c30d537

overlay\build.cmd
stl plugin install overlay\dist\stellaris-advisor-overlay --link
stl plugin enable stellaris-advisor-overlay
stl launch --no-notice
```

Steam에서 바로 켜면 플러그인이 올라가지 않습니다.

빌드하면 `overlay\dist\stellaris-advisor-overlay\config\overlay.ini`가 생깁니다.
`python`이 PATH에 없으면 여기에 전체 경로를 적으세요. 경로에 한글이 있으면 UTF-8로 저장해야 합니다.
게임이 다른 곳에 설치돼 있으면 환경 변수 `STELLARIS_DIR`로 알려 줍니다.

## 동작 방식

```
게임 안 채팅창(DLL) → bridge.py → 고른 CLI → AI 서비스
                                      ↓ MCP
                              조회 전용 도구 → stellaris-mcp → 게임
                                            → 게임 규칙 파일
```

조회 도구(`get`, `list`, `find`)만 허용합니다. CLI마다 막는 방식이 다릅니다.

| CLI | 조작 도구 차단 | CLI 내장 도구(파일·명령 등) 차단 |
|---|---|---|
| Claude | 허용 목록 | 내장 도구 없이 실행 |
| Gemini | 조회 전용 중계 서버 | 실행 전 훅 + 권한 거부 규칙 |
| ZCode | 조회 전용 중계 서버 | 내장 도구 제거 + 도구 개수 검사 |

CLI가 업데이트되면 차단 방식이 달라질 수 있습니다.
Claude는 `overlay.ini`의 `model`을 쓰고, Gemini와 ZCode는 각 CLI에 저장된 기본 모델을 씁니다.

## 대화 기록과 컨텍스트 표시

- 게임 안 창의 대화는 `advisor/runtime/history/`에 JSON으로 저장됩니다. 지우려면 파일을 삭제하세요.
  각 CLI도 자기 저장소에 대화를 남깁니다(Claude는 `~/.claude/projects`).
- "지난 대화"에는 최근 30개가 보입니다. 고르면 그때의 CLI로 바뀌어 이어집니다.
- "컨텍스트"는 마지막 요청이 차지한 토큰 수입니다. 전체 창 크기와 비율은 CLI가 알려 줄 때만
  보입니다(Claude, ZCode).
- 별도 창(`advisor/run.cmd`)에는 이 두 기능이 없습니다.

## 알려진 한계

- 게임 조회 통로는 한 번에 한 곳만 연결됩니다. 다른 창이 잡고 있으면 조회가 시간 초과됩니다.
- 입력칸은 한 줄이고 한자 변환은 지원하지 않습니다.
- 해상도를 바꾸는 경우는 시험하지 않았습니다.
- 일부 조회값은 화면과 다를 수 있습니다(함대 전투력 등).
- 게임이 업데이트되면 stellaris-mcp가 동작하지 않을 수 있습니다.
