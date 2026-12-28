#pragma once
#include <string>

namespace overlay::bridge {

struct Event {
    std::string kind;
    std::string data;
};

// config\overlay.ini 의 python, bridge, model 로 도우미 프로세스를 띄운다. backend: claude, gemini, zcode
bool Start(const std::string& backend, std::string* error);
// 고른 CLI를 config\backend.txt 에 기억한다.
std::string LoadBackend();
void SaveBackend(const std::string& backend);
bool Running();
void Send(const char* kind, const std::string& data = {});
bool Poll(Event* event);
void Stop();

}  // namespace overlay::bridge
