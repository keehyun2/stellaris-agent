#pragma once
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <string>

namespace overlay {

// <플러그인 폴더>\logs\overlay.log 에 한 줄 쓴다.
void Log(const char* format, ...);
const std::wstring& PluginDir();

std::string Narrow(const wchar_t* text, int length = -1);
std::wstring Widen(const std::string& text);

}  // namespace overlay
