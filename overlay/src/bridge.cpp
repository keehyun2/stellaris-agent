// 도우미(bridge.py) 프로세스. 익명 파이프로만 통신하므로 밖에서 접속할 곳이 없다.
#include "common.h"
#include "bridge.h"

#include <deque>
#include <fstream>
#include <mutex>
#include <thread>
#include <vector>

namespace overlay::bridge {
namespace {

std::mutex g_mutex;
std::deque<Event> g_events;
HANDLE g_job = nullptr;
HANDLE g_write = nullptr;  // 도우미의 stdin
bool g_running = false;
unsigned g_generation = 0;

std::wstring ReadSetting(const char* key, const char* fallback) {
    std::ifstream file(PluginDir() + L"\\config\\overlay.ini");
    std::string line;
    const std::string prefix = std::string(key) + "=";
    while (std::getline(file, line)) {
        if (line.rfind("\xEF\xBB\xBF", 0) == 0) line.erase(0, 3);
        while (!line.empty() && (line.back() == '\r' || line.back() == ' ')) line.pop_back();
        if (line.rfind(prefix, 0) == 0 && line.size() > prefix.size()) return Widen(line.substr(prefix.size()));
    }
    return Widen(fallback);
}

std::string Unescape(const std::string& text) {
    std::string out;
    out.reserve(text.size());
    for (size_t i = 0; i < text.size(); ++i) {
        if (text[i] == '\\' && i + 1 < text.size()) {
            ++i;
            out += text[i] == 'n' ? '\n' : text[i];
        } else {
            out += text[i];
        }
    }
    return out;
}

std::string Escape(const std::string& text) {
    std::string out;
    out.reserve(text.size());
    for (char c : text) {
        if (c == '\\') out += "\\\\";
        else if (c == '\n') out += "\\n";
        else if (c != '\r') out += c;
    }
    return out;
}

void Push(unsigned generation, Event event) {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (generation == g_generation) g_events.push_back(std::move(event));
}

void ReadLoop(HANDLE read, unsigned generation) {
    std::string pending;
    char buffer[4096];
    DWORD got = 0;
    while (ReadFile(read, buffer, sizeof(buffer), &got, nullptr) && got > 0) {
        pending.append(buffer, got);
        size_t end;
        while ((end = pending.find('\n')) != std::string::npos) {
            std::string line = pending.substr(0, end);
            pending.erase(0, end + 1);
            if (!line.empty() && line.back() == '\r') line.pop_back();
            const size_t tab = line.find('\t');
            if (tab == std::string::npos) continue;
            Push(generation, {line.substr(0, tab), Unescape(line.substr(tab + 1))});
        }
    }
    CloseHandle(read);
    Push(generation, {"closed", ""});
}

}  // namespace

std::string LoadBackend() {
    std::ifstream file(PluginDir() + L"\\config\\backend.txt");
    std::string name;
    std::getline(file, name);
    return name;
}

void SaveBackend(const std::string& backend) {
    std::ofstream file(PluginDir() + L"\\config\\backend.txt", std::ios::trunc);
    file << backend;
}

bool Start(const std::string& backend, std::string* error) {
    Stop();
    const std::wstring python = ReadSetting("python", "python.exe");
    const std::wstring script = ReadSetting("bridge", "");
    const std::wstring model = ReadSetting("model", "claude-opus-5-6");
    if (script.empty()) {
        *error = "config\\overlay.ini 에 bridge 경로가 없습니다.";
        return false;
    }

    SECURITY_ATTRIBUTES inherit = {sizeof(inherit), nullptr, TRUE};
    HANDLE childIn = nullptr, parentOut = nullptr, parentIn = nullptr, childOut = nullptr;
    if (!CreatePipe(&childIn, &parentOut, &inherit, 0) || !CreatePipe(&parentIn, &childOut, &inherit, 0)) {
        *error = "파이프를 만들지 못했습니다.";
        return false;
    }
    SetHandleInformation(parentOut, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(parentIn, HANDLE_FLAG_INHERIT, 0);
    HANDLE childErr = CreateFileW((PluginDir() + L"\\logs\\bridge-stderr.log").c_str(), GENERIC_WRITE,
                                  FILE_SHARE_READ, &inherit, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);

    // 게임의 다른 핸들은 넘기지 않고 이 셋만 물려준다.
    HANDLE handles[] = {childIn, childOut, childErr};
    const DWORD handleCount = childErr == INVALID_HANDLE_VALUE ? 2 : 3;
    SIZE_T size = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
    std::vector<char> attributes(size);
    auto* list = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attributes.data());
    InitializeProcThreadAttributeList(list, 1, 0, &size);
    UpdateProcThreadAttribute(list, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles,
                              handleCount * sizeof(HANDLE), nullptr, nullptr);

    STARTUPINFOEXW startup = {};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = childIn;
    startup.StartupInfo.hStdOutput = childOut;
    startup.StartupInfo.hStdError = handleCount == 3 ? childErr : childOut;
    startup.lpAttributeList = list;

    std::wstring command = L"\"" + python + L"\" -X utf8 -u \"" + script + L"\" --model \"" + model + L"\" --backend " + Widen(backend);
    PROCESS_INFORMATION process = {};
    const BOOL created = CreateProcessW(nullptr, command.data(), nullptr, nullptr, TRUE,
                                        CREATE_NO_WINDOW | CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT,
                                        nullptr, nullptr, &startup.StartupInfo, &process);
    const DWORD code = GetLastError();
    DeleteProcThreadAttributeList(list);
    CloseHandle(childIn);
    CloseHandle(childOut);
    if (childErr != INVALID_HANDLE_VALUE) CloseHandle(childErr);
    if (!created) {
        CloseHandle(parentOut);
        CloseHandle(parentIn);
        *error = "도우미를 띄우지 못했습니다 (오류 " + std::to_string(code) + "). config\\overlay.ini 를 확인하세요.";
        return false;
    }

    // 게임이 끝나면 도우미와 그 자식(claude, node)도 함께 끝난다.
    g_job = CreateJobObjectW(nullptr, nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    SetInformationJobObject(g_job, JobObjectExtendedLimitInformation, &limits, sizeof(limits));
    AssignProcessToJobObject(g_job, process.hProcess);
    ResumeThread(process.hThread);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);

    unsigned generation;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        generation = ++g_generation;
        g_events.clear();
    }
    g_write = parentOut;
    g_running = true;
    std::thread(ReadLoop, parentIn, generation).detach();
    Log("helper started (pid %lu)", process.dwProcessId);
    return true;
}

bool Running() { return g_running; }

void Send(const char* kind, const std::string& data) {
    if (!g_running) return;
    const std::string line = std::string(kind) + "\t" + Escape(data) + "\n";
    DWORD written = 0;
    if (!WriteFile(g_write, line.data(), static_cast<DWORD>(line.size()), &written, nullptr)) {
        Log("helper write failed: %lu", GetLastError());
    }
}

bool Poll(Event* event) {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (g_events.empty()) return false;
    *event = std::move(g_events.front());
    g_events.pop_front();
    return true;
}

void Stop() {
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        ++g_generation;  // 이전 도우미의 남은 말은 버린다
        g_events.clear();
    }
    if (g_write) CloseHandle(g_write);
    if (g_job) CloseHandle(g_job);  // 트리를 종료한다
    g_write = nullptr;
    g_job = nullptr;
    g_running = false;
}

}  // namespace overlay::bridge
