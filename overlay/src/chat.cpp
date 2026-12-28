// 채팅창 화면.
#include "common.h"
#include "chat.h"
#include "bridge.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <utility>
#include <vector>

#include "imgui.h"

namespace overlay::chat {
namespace {

enum class Role { You, Advisor, Note, Error };

struct Message {
    Role role;
    std::string text;
};

struct TextOp {
    std::string result;
    std::string composing;
};

std::vector<Message> g_messages = {
    {Role::Note, "게임 상태를 조회해서 답합니다. 게임을 조작하지는 않습니다.\nEnter로 보냅니다. Ctrl+Shift+C로 열고 닫습니다."}};
std::deque<TextOp> g_ops;
char g_input[2048] = "";
int g_composeStart = 0;
int g_composeLength = 0;
bool g_open = false;
bool g_focusInput = false;
bool g_stickToEnd = true;
float g_lastScrollY = 0.0f;
bool g_busy = false;
bool g_answering = false;
bool g_submitted = false;
std::string g_status = "대기";
std::string g_context;  // "컨텍스트 18.3k / 1000k (2%)". 아직 모르면 비어 있다.

struct Past {
    std::string id;
    std::string label;
};
std::vector<Past> g_history;
bool g_historyLoading = false;

struct Backend {
    const char* name;   // bridge.py --backend
    const char* label;
};
const Backend kBackends[] = {{"claude", "Claude"}, {"gemini", "Gemini"}, {"zcode", "ZCode"}};
int g_backend = -1;  // 처음 그릴 때 저장된 값을 읽는다

struct Quick {
    const char* label;
    const char* question;
};
const Quick kQuick[] = {
    {"현황 요약", "지금 내 제국 상황 알려줘."},
    {"뭐 하지?", "지금 가장 먼저 해야 할 일 세 가지를 이유와 함께 알려줘."},
    {"경제 점검", "자원 수지를 점검하고 부족하거나 곧 문제가 될 것을 알려줘."},
    {"연구 추천", "지금 고를 수 있는 연구 후보 중에 무엇이 좋은지 이유와 함께 추천해줘."},
};

void Add(Role role, std::string text) {
    g_messages.push_back({role, std::move(text)});
    if (g_messages.size() > 200) g_messages.erase(g_messages.begin());
}

bool EnsureBridge() {
    if (bridge::Running()) return true;
    std::string error;
    if (bridge::Start(kBackends[g_backend].name, &error)) return true;
    Add(Role::Error, error);
    return false;
}

bool Ask(const std::string& question) {
    if (g_busy) return false;
    if (!EnsureBridge()) return false;
    Add(Role::You, "나: " + question);
    g_stickToEnd = true;
    bridge::Send("ask", question);
    g_busy = true;
    g_answering = false;
    g_status = "생각 중...";
    return true;
}

void NewChat() {
    bridge::Stop();
    g_busy = false;
    g_status = "대기";
    g_context.clear();
    g_historyLoading = false;
    Add(Role::Note, "— 새 대화 —");
}

void RequestHistory() {
    g_history.clear();
    g_historyLoading = EnsureBridge();
    if (g_historyLoading) bridge::Send("list");
}

void OpenPast(const std::string& id) {
    if (g_busy || !EnsureBridge()) return;
    bridge::Send("open", id);
    g_busy = true;  // 다 불러오기 전에 질문이 섞이지 않게
    g_status = "불러오는 중...";
}

void LoadBackendChoice() {
    if (g_backend >= 0) return;
    const std::string saved = bridge::LoadBackend();
    g_backend = 0;
    for (int i = 0; i < IM_ARRAYSIZE(kBackends); ++i) {
        if (saved == kBackends[i].name) g_backend = i;
    }
}

// CLI를 바꾸면 이전 대화는 이어지지 않는다.
void BackendCombo() {
    ImGui::SetNextItemWidth(110.0f);
    if (!ImGui::BeginCombo("##backend", kBackends[g_backend].label)) return;
    for (int i = 0; i < IM_ARRAYSIZE(kBackends); ++i) {
        if (ImGui::Selectable(kBackends[i].label, i == g_backend) && i != g_backend) {
            g_backend = i;
            bridge::SaveBackend(kBackends[i].name);
            bridge::Stop();
            g_busy = false;
            g_status = "대기";
            g_context.clear();
            g_historyLoading = false;
            g_stickToEnd = true;
            Add(Role::Note, std::string("— ") + kBackends[i].label + " 로 바꿨습니다. 새 대화 —");
        }
    }
    ImGui::EndCombo();
}

// 목록은 펼칠 때마다 다시 받는다. 답하는 중에는 바꿀 수 없다.
void HistoryCombo() {
    ImGui::BeginDisabled(g_busy);
    ImGui::SetNextItemWidth(130.0f);
    if (ImGui::BeginCombo("##history", "지난 대화", ImGuiComboFlags_HeightLarge)) {
        if (ImGui::IsWindowAppearing()) RequestHistory();
        if (g_history.empty()) {
            ImGui::TextDisabled("%s", g_historyLoading ? "불러오는 중..." : "저장된 대화가 없습니다.");
        }
        for (const Past& past : g_history) {
            ImGui::PushID(past.id.c_str());
            if (ImGui::Selectable(past.label.c_str())) OpenPast(past.id);
            ImGui::PopID();
        }
        ImGui::EndCombo();
    }
    ImGui::EndDisabled();
}

// "앞<TAB>뒤"를 나눈다.
std::pair<std::string, std::string> SplitTab(const std::string& data) {
    const size_t tab = data.find('\t');
    if (tab == std::string::npos) return {data, ""};
    return {data.substr(0, tab), data.substr(tab + 1)};
}

std::string Thousands(double tokens) {
    char text[32];
    std::snprintf(text, sizeof(text), tokens < 100000.0 ? "%.1fk" : "%.0fk", tokens / 1000.0);
    return text;
}

void SetContext(const std::string& data) {
    const auto parts = SplitTab(data);
    const double used = std::atof(parts.first.c_str());
    const double window = std::atof(parts.second.c_str());
    g_context = "컨텍스트 " + Thousands(used);
    if (window > 0) {
        g_context += " / " + Thousands(window) + " (" + std::to_string(static_cast<int>(used * 100.0 / window + 0.5)) + "%)";
    }
}

void UseBackend(const std::string& name) {
    for (int i = 0; i < IM_ARRAYSIZE(kBackends); ++i) {
        if (name == kBackends[i].name && i != g_backend) {
            g_backend = i;
            bridge::SaveBackend(name);
        }
    }
}

void AddPast(const std::string& data) {
    const auto parts = SplitTab(data);
    if (parts.first == "you") Add(Role::You, "나: " + parts.second);
    else if (parts.first == "error") Add(Role::Error, parts.second);
    else Add(Role::Advisor, parts.second);
}

void Pump() {
    bridge::Event event;
    while (bridge::Poll(&event)) {
        if (event.kind == "text") {
            if (!g_answering) {
                Add(Role::Advisor, "");
                g_answering = true;
            }
            g_messages.back().text += event.data;
            g_status = "답하는 중...";
        } else if (event.kind == "tool") {
            g_status = "게임 조회 중: " + event.data;
        } else if (event.kind == "done") {
            g_busy = false;
            g_status = "준비됨 (답변 " + event.data + "초)";
        } else if (event.kind == "error") {
            Add(Role::Error, event.data);
            g_answering = false;
        } else if (event.kind == "context") {
            SetContext(event.data);
        } else if (event.kind == "note") {
            Add(Role::Note, event.data);
        } else if (event.kind == "item") {
            const auto parts = SplitTab(event.data);
            g_history.push_back({parts.first, parts.second});
        } else if (event.kind == "listed") {
            g_historyLoading = false;
        } else if (event.kind == "opened") {
            g_messages.clear();
            g_context.clear();
            g_answering = false;
            g_stickToEnd = true;
            Add(Role::Note, "— 지난 대화를 불러왔습니다. 이어서 질문할 수 있습니다. —");
        } else if (event.kind == "backend") {
            UseBackend(event.data);
        } else if (event.kind == "past") {
            AddPast(event.data);
        } else if (event.kind == "loaded") {
            g_busy = false;
            g_status = "준비됨";
        } else if (event.kind == "closed") {
            bridge::Stop();
            g_historyLoading = false;
            g_busy = false;
            g_status = "연결 끊김";
            Add(Role::Error, "도우미가 종료됐습니다. 다시 질문하면 새로 연결합니다.");
        }
    }
}

// 확정 글자와 조합 중 글자를 입력칸의 커서 위치에 순서대로 반영한다.
int InputCallback(ImGuiInputTextCallbackData* data) {
    while (!g_ops.empty()) {
        const TextOp op = std::move(g_ops.front());
        g_ops.pop_front();
        if (g_composeLength > 0 && g_composeStart + g_composeLength <= data->BufTextLen) {
            data->DeleteChars(g_composeStart, g_composeLength);
            data->CursorPos = g_composeStart;
            data->ClearSelection();
        } else if (data->HasSelection()) {
            const int from = std::min(data->SelectionStart, data->SelectionEnd);
            const int to = std::max(data->SelectionStart, data->SelectionEnd);
            data->DeleteChars(from, to - from);
            data->CursorPos = from;
            data->ClearSelection();
        }
        g_composeLength = 0;
        // 버퍼가 차면 넣지 않는다.
        if (!op.result.empty() && data->BufTextLen + static_cast<int>(op.result.size()) < data->BufSize) {
            data->InsertChars(data->CursorPos, op.result.c_str());
        }
        if (!op.composing.empty() && data->BufTextLen + static_cast<int>(op.composing.size()) < data->BufSize) {
            g_composeStart = data->CursorPos;
            g_composeLength = static_cast<int>(op.composing.size());
            data->InsertChars(data->CursorPos, op.composing.c_str());
        }
    }
    return 0;
}

void ResetComposition() {
    g_ops.clear();
    g_composeLength = 0;
}

void Submit() {
    std::string text = g_input;
    const size_t first = text.find_first_not_of(" \t\n");
    if (first == std::string::npos) return;
    text = text.substr(first, text.find_last_not_of(" \t\n") - first + 1);
    if (Ask(text)) {
        g_input[0] = '\0';
        g_submitted = true;
        ResetComposition();
    }
}

void DrawMessages(float footer) {
    ImGui::BeginChild("messages", ImVec2(0, -footer), ImGuiChildFlags_Borders);
    // 끝을 따라간다. 사용자가 위로 올리면 멈추고, 다시 끝까지 내리면 따라간다.
    // 거리로 판정하면 스크롤바가 생겨 줄바꿈이 바뀌는 순간 끊긴다.
    const float scrollY = ImGui::GetScrollY();
    if (scrollY >= ImGui::GetScrollMaxY() - 4.0f) g_stickToEnd = true;
    else if (scrollY < g_lastScrollY - 1.0f) g_stickToEnd = false;
    g_lastScrollY = scrollY;
    for (const Message& message : g_messages) {
        ImVec4 color(0.90f, 0.92f, 0.92f, 1.0f);
        if (message.role == Role::You) color = ImVec4(0.55f, 0.80f, 1.0f, 1.0f);
        if (message.role == Role::Note) color = ImVec4(0.60f, 0.65f, 0.65f, 1.0f);
        if (message.role == Role::Error) color = ImVec4(1.0f, 0.55f, 0.50f, 1.0f);
        ImGui::PushStyleColor(ImGuiCol_Text, color);
        ImGui::PushTextWrapPos(0.0f);
        ImGui::TextUnformatted(message.text.c_str(), message.text.c_str() + message.text.size());
        ImGui::PopTextWrapPos();
        ImGui::PopStyleColor();
        ImGui::Spacing();
    }
    if (g_stickToEnd) ImGui::SetScrollHereY(1.0f);
    ImGui::EndChild();
}

}  // namespace

void Toggle() {
    g_open = !g_open;
    g_focusInput = g_open;
    if (!g_open) ResetComposition();
}

void PushText(const std::string& result, const std::string& composing) {
    if (g_open) g_ops.push_back({result, composing});
}

bool TakeSubmitted() {
    const bool submitted = g_submitted;
    g_submitted = false;
    return submitted;
}

void Draw(float width, float height) {
    LoadBackendChoice();
    Pump();

    if (!g_open) {
        ImGui::SetNextWindowPos(ImVec2(60.0f, 62.0f), ImGuiCond_Always);
        ImGui::Begin("##opener", nullptr,
                     ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize | ImGuiWindowFlags_NoMove |
                         ImGuiWindowFlags_NoFocusOnAppearing);
        if (ImGui::Button(g_busy ? "조언자 (답변 중)" : "조언자  Ctrl+Shift+C")) Toggle();
        ImGui::End();
        return;
    }

    const ImVec2 size(std::min(560.0f, width - 32.0f), std::min(820.0f, height - 120.0f));
    ImGui::SetNextWindowSize(size, ImGuiCond_FirstUseEver);
    ImGui::SetNextWindowPos(ImVec2(width - size.x - 16.0f, 60.0f), ImGuiCond_FirstUseEver);
    bool open = true;
    ImGui::Begin("Stellaris 조언자", &open, ImGuiWindowFlags_NoCollapse);

    BackendCombo();
    ImGui::SameLine();
    if (ImGui::Button("새 대화 / 중지")) NewChat();
    ImGui::SameLine();
    HistoryCombo();
    const std::string status = g_context.empty() ? g_status : g_status + "  ·  " + g_context;
    ImGui::TextUnformatted(status.c_str());

    const float line = ImGui::GetFrameHeightWithSpacing();
    DrawMessages(line * 2.0f + 4.0f);

    for (const Quick& quick : kQuick) {
        if (ImGui::Button(quick.label)) Ask(quick.question);
        ImGui::SameLine();
    }
    ImGui::NewLine();

    ImGui::SetNextItemWidth(ImGui::GetContentRegionAvail().x - 80.0f);
    if (g_focusInput) {
        ImGui::SetKeyboardFocusHere();
        g_focusInput = false;
    }
    const bool entered = ImGui::InputTextWithHint(
        "##input", "질문을 입력하세요", g_input, sizeof(g_input),
        ImGuiInputTextFlags_EnterReturnsTrue | ImGuiInputTextFlags_CallbackAlways, InputCallback);
    if (ImGui::IsItemDeactivated()) ResetComposition();
    ImGui::SameLine();
    const bool clicked = ImGui::Button("보내기", ImVec2(-1.0f, 0));
    if (entered || clicked) {
        Submit();
        g_focusInput = true;
    }

    ImGui::End();
    if (!open) Toggle();
}

}  // namespace overlay::chat
