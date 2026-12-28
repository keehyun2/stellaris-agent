// Stellaris(Direct3D 11) 화면에 채팅창을 그리고, 창을 쓰는 동안의 입력을 가로챈다.
// 게임 메모리는 읽지도 쓰지도 않으므로 게임 버전에 묶이지 않는다.
#include "common.h"
#include "bridge.h"
#include "chat.h"

#include <d3d11.h>
#include <imm.h>

#include <atomic>
#include <cstdarg>
#include <cstdio>
#include <mutex>

#include "MinHook.h"
#include "imgui.h"
#include "imgui_impl_dx11.h"

namespace overlay {

// ---------------------------------------------------------------- 공통

const std::wstring& PluginDir() {
    static const std::wstring dir = [] {
        HMODULE module = nullptr;
        GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCWSTR>(&PluginDir), &module);
        wchar_t path[MAX_PATH] = L"";
        GetModuleFileNameW(module, path, MAX_PATH);
        std::wstring full = path;
        return full.substr(0, full.find_last_of(L'\\'));
    }();
    return dir;
}

void Log(const char* format, ...) {
    static std::mutex mutex;
    std::lock_guard<std::mutex> lock(mutex);
    FILE* file = nullptr;
    if (_wfopen_s(&file, (PluginDir() + L"\\logs\\overlay.log").c_str(), L"a") != 0 || !file) return;
    SYSTEMTIME now;
    GetLocalTime(&now);
    fprintf(file, "[%02d:%02d:%02d] ", now.wHour, now.wMinute, now.wSecond);
    va_list args;
    va_start(args, format);
    vfprintf(file, format, args);
    va_end(args);
    fputc('\n', file);
    fclose(file);
}

std::string Narrow(const wchar_t* text, int length) {
    if (length < 0) length = static_cast<int>(wcslen(text));
    if (length == 0) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text, length, nullptr, 0, nullptr, nullptr);
    std::string out(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text, length, out.data(), size, nullptr, nullptr);
    return out;
}

std::wstring Widen(const std::string& text) {
    if (text.empty()) return {};
    const int size = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    std::wstring out(size, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size);
    return out;
}

namespace {

constexpr UINT kImeMessage = WM_APP + 0x51A;  // wParam: 1 켜기, 0 되돌리기, 2 조합 취소

std::recursive_mutex g_mutex;  // ImGui 상태 (창 프로시저와 Present)
HWND g_window = nullptr;
WNDPROC g_originalProc = nullptr;
ID3D11Device* g_device = nullptr;
ID3D11DeviceContext* g_context = nullptr;
bool g_ready = false;
std::atomic<bool> g_failed{false};
std::atomic<bool> g_wantMouse{false};
std::atomic<bool> g_typing{false};
float g_scaleX = 1.0f, g_scaleY = 1.0f;  // 창 좌표 -> 백버퍼 좌표

// ---------------------------------------------------------------- IME (창 스레드)

HIMC g_previousContext = nullptr;
bool g_imeOn = false;
std::atomic<bool> g_imeUsed{false};
wchar_t g_highSurrogate = 0;

void SetIme(HWND window, bool on) {
    if (on == g_imeOn) return;
    g_imeOn = on;
    if (on) {
        g_imeUsed = true;
        g_previousContext = ImmGetContext(window);
        if (g_previousContext) ImmReleaseContext(window, g_previousContext);
        else ImmAssociateContextEx(window, nullptr, IACE_DEFAULT);
    } else {
        if (HIMC context = ImmGetContext(window)) {
            ImmNotifyIME(context, NI_COMPOSITIONSTR, CPS_CANCEL, 0);
            ImmReleaseContext(window, context);
        }
        if (!g_previousContext) ImmAssociateContext(window, nullptr);
    }
}

std::string CompositionString(HIMC context, DWORD which) {
    wchar_t text[256];
    const LONG bytes = ImmGetCompositionStringW(context, which, text, sizeof(text));
    return bytes > 0 ? Narrow(text, bytes / sizeof(wchar_t)) : std::string();
}

void OnComposition(HWND window, LPARAM flags) {
    HIMC context = ImmGetContext(window);
    if (!context) return;
    const std::string result = (flags & GCS_RESULTSTR) ? CompositionString(context, GCS_RESULTSTR) : std::string();
    const std::string composing = (flags & GCS_COMPSTR) ? CompositionString(context, GCS_COMPSTR) : std::string();
    ImmReleaseContext(window, context);
    chat::PushText(result, composing);
}

void OnChar(wchar_t c) {
    if (c < 32 || c == 127) return;
    if (c >= 0xD800 && c < 0xDC00) {
        g_highSurrogate = c;
        return;
    }
    wchar_t pair[2] = {g_highSurrogate, c};
    const bool surrogate = c >= 0xDC00 && c < 0xE000 && g_highSurrogate;
    chat::PushText(surrogate ? Narrow(pair, 2) : Narrow(&c, 1), {});
    g_highSurrogate = 0;
}

// ---------------------------------------------------------------- 입력

ImGuiKey ToImGuiKey(WPARAM key) {
    switch (key) {
        case VK_TAB: return ImGuiKey_Tab;
        case VK_LEFT: return ImGuiKey_LeftArrow;
        case VK_RIGHT: return ImGuiKey_RightArrow;
        case VK_UP: return ImGuiKey_UpArrow;
        case VK_DOWN: return ImGuiKey_DownArrow;
        case VK_PRIOR: return ImGuiKey_PageUp;
        case VK_NEXT: return ImGuiKey_PageDown;
        case VK_HOME: return ImGuiKey_Home;
        case VK_END: return ImGuiKey_End;
        case VK_DELETE: return ImGuiKey_Delete;
        case VK_BACK: return ImGuiKey_Backspace;
        case VK_RETURN: return ImGuiKey_Enter;
        case VK_ESCAPE: return ImGuiKey_Escape;
        case 'A': return ImGuiKey_A;
        case 'C': return ImGuiKey_C;
        case 'V': return ImGuiKey_V;
        case 'X': return ImGuiKey_X;
        case 'Y': return ImGuiKey_Y;
        case 'Z': return ImGuiKey_Z;
        default: return ImGuiKey_None;
    }
}

bool IsDown(int key) { return (GetKeyState(key) & 0x8000) != 0; }

void MousePosition(LPARAM lparam) {
    const float x = static_cast<short>(LOWORD(lparam)) * g_scaleX;
    const float y = static_cast<short>(HIWORD(lparam)) * g_scaleY;
    ImGui::GetIO().AddMousePosEvent(x, y);
}

// true 면 게임에 넘기지 않는다.
bool HandleInput(HWND window, UINT message, WPARAM wparam, LPARAM lparam, LRESULT* result) {
    static bool swallowedButton[3] = {};
    ImGuiIO& io = ImGui::GetIO();
    const bool typing = g_typing;
    *result = 0;

    switch (message) {
        case WM_MOUSEMOVE:
            MousePosition(lparam);
            return g_wantMouse;

        case WM_LBUTTONDOWN: case WM_LBUTTONDBLCLK:
        case WM_RBUTTONDOWN: case WM_RBUTTONDBLCLK:
        case WM_MBUTTONDOWN: case WM_MBUTTONDBLCLK: {
            const int button = message <= WM_LBUTTONDBLCLK ? 0 : message <= WM_RBUTTONDBLCLK ? 1 : 2;
            if (typing) {  // 조합 중인 글자는 클릭 전에 확정한다
                if (HIMC context = ImmGetContext(window)) {
                    ImmNotifyIME(context, NI_COMPOSITIONSTR, CPS_COMPLETE, 0);
                    ImmReleaseContext(window, context);
                }
            }
            MousePosition(lparam);
            io.AddMouseButtonEvent(button, true);
            swallowedButton[button] = g_wantMouse;
            return swallowedButton[button];
        }

        case WM_LBUTTONUP: case WM_RBUTTONUP: case WM_MBUTTONUP: {
            const int button = message == WM_LBUTTONUP ? 0 : message == WM_RBUTTONUP ? 1 : 2;
            MousePosition(lparam);
            io.AddMouseButtonEvent(button, false);
            const bool swallow = swallowedButton[button];
            swallowedButton[button] = false;
            return swallow;
        }

        case WM_MOUSEWHEEL:
            if (!g_wantMouse) return false;
            io.AddMouseWheelEvent(0.0f, GET_WHEEL_DELTA_WPARAM(wparam) / static_cast<float>(WHEEL_DELTA));
            return true;

        case WM_KEYDOWN: case WM_SYSKEYDOWN: case WM_KEYUP: case WM_SYSKEYUP: {
            const bool down = message == WM_KEYDOWN || message == WM_SYSKEYDOWN;
            if (down && wparam == 'C' && IsDown(VK_CONTROL) && IsDown(VK_SHIFT)) {
                if (!(lparam & (1 << 30))) chat::Toggle();
                return true;
            }
            if (!typing) return false;
            if (wparam == VK_MENU || wparam == VK_F4) return false;  // Alt+Tab, Alt+F4
            io.AddKeyEvent(ImGuiMod_Ctrl, IsDown(VK_CONTROL));
            io.AddKeyEvent(ImGuiMod_Shift, IsDown(VK_SHIFT));
            const ImGuiKey key = ToImGuiKey(wparam);  // IME가 먹은 키(VK_PROCESSKEY)는 None
            if (key != ImGuiKey_None) io.AddKeyEvent(key, down);
            return true;
        }

        case WM_INPUT: {
            // SDL은 Raw Input으로도 키를 읽는다. 창을 쓰는 동안에는 그쪽도 막는다.
            RAWINPUTHEADER header = {};
            UINT bytes = sizeof(header);
            if (GetRawInputData(reinterpret_cast<HRAWINPUT>(lparam), RID_HEADER, &header, &bytes,
                                sizeof(RAWINPUTHEADER)) == static_cast<UINT>(-1)) {
                return false;
            }
            const bool swallow = (header.dwType == RIM_TYPEKEYBOARD && typing) ||
                                 (header.dwType == RIM_TYPEMOUSE && g_wantMouse);
            if (swallow) *result = DefWindowProcW(window, message, wparam, lparam);  // 시스템 정리
            return swallow;
        }

        case WM_CHAR: case WM_SYSCHAR:
            if (!typing) return false;
            if (message == WM_CHAR) OnChar(static_cast<wchar_t>(wparam));
            return true;

        case WM_IME_SETCONTEXT:
            if (!typing && !g_imeOn) return false;
            // 시스템의 조합 창은 숨기고 입력칸에 직접 그린다.
            *result = DefWindowProcW(window, message, wparam, lparam & ~ISC_SHOWUICOMPOSITIONWINDOW);
            return true;

        case WM_IME_STARTCOMPOSITION: case WM_IME_ENDCOMPOSITION: case WM_IME_CHAR:
            return typing;

        case WM_IME_COMPOSITION:
            if (!typing) return false;
            OnComposition(window, lparam);
            return true;

        case WM_KILLFOCUS:
            io.ClearInputKeys();
            return false;

        default:
            return false;
    }
}

LRESULT CALLBACK WindowProc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    if (message == kImeMessage) {
        if (wparam == 2) {
            if (HIMC context = ImmGetContext(window)) {
                ImmNotifyIME(context, NI_COMPOSITIONSTR, CPS_CANCEL, 0);
                ImmReleaseContext(window, context);
            }
        } else {
            SetIme(window, wparam == 1);
        }
        return 0;
    }
    if (!g_failed) {
        std::lock_guard<std::recursive_mutex> lock(g_mutex);
        LRESULT result;
        if (HandleInput(window, message, wparam, lparam, &result)) return result;
    }
    return CallWindowProcW(g_originalProc, window, message, wparam, lparam);
}

// ---------------------------------------------------------------- 그리기

bool Initialize(IDXGISwapChain* chain) {
    DXGI_SWAP_CHAIN_DESC description = {};
    if (FAILED(chain->GetDesc(&description))) return false;
    const HWND window = description.OutputWindow;
    RECT rect = {};
    if (!window || !IsWindowVisible(window) || !GetClientRect(window, &rect) || rect.right < 640) return false;
    ID3D11Device* device = nullptr;
    if (FAILED(chain->GetDevice(__uuidof(ID3D11Device), reinterpret_cast<void**>(&device)))) return false;
    ID3D11DeviceContext* context = nullptr;
    device->GetImmediateContext(&context);

    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;  // 게임 폴더에 파일을 만들지 않는다
    io.LogFilename = nullptr;
    io.ConfigFlags |= ImGuiConfigFlags_NoMouseCursorChange;
    ImGui::StyleColorsDark();
    ImGuiStyle& style = ImGui::GetStyle();
    style.WindowRounding = 6.0f;
    style.FrameRounding = 4.0f;
    style.FramePadding = ImVec2(8.0f, 5.0f);
    style.Colors[ImGuiCol_WindowBg] = ImVec4(0.04f, 0.09f, 0.09f, 0.94f);
    if (!io.Fonts->AddFontFromFileTTF("C:\\Windows\\Fonts\\malgun.ttf", 18.0f)) Log("Korean font not loaded");
    if (!ImGui_ImplDX11_Init(device, context)) return false;

    g_window = window;
    g_device = device;    // GetDevice, GetImmediateContext 가 올린 참조를 계속 쥔다
    g_context = context;
    g_originalProc = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(window, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(&WindowProc)));
    Log("overlay ready: window %ld x %ld, back buffer %u x %u, format %d, render thread %lu, window thread %lu",
        rect.right, rect.bottom, description.BufferDesc.Width, description.BufferDesc.Height,
        static_cast<int>(description.BufferDesc.Format), GetCurrentThreadId(),
        GetWindowThreadProcessId(window, nullptr));
    RAWINPUTDEVICE devices[8];
    UINT count = 8;
    const UINT got = GetRegisteredRawInputDevices(devices, &count, sizeof(RAWINPUTDEVICE));
    for (UINT i = 0; got != static_cast<UINT>(-1) && i < got; ++i) {
        Log("raw input: page %u usage %u flags 0x%08lX target %p", devices[i].usUsagePage, devices[i].usUsage,
            devices[i].dwFlags, devices[i].hwndTarget);
    }
    return true;
}

// IME를 켜면 Windows가 게임 왼쪽 위에 작은 입력기 표시줄을 띄우는데, 창을 닫아도 남는다.
BOOL CALLBACK HideImeBar(HWND window, LPARAM) {
    DWORD process = 0;
    GetWindowThreadProcessId(window, &process);
    wchar_t name[32] = L"";
    if (process == GetCurrentProcessId() && IsWindowVisible(window) && GetClassNameW(window, name, 32) &&
        wcscmp(name, L"CiceroUIWndFrame") == 0) {
        ShowWindow(window, SW_HIDE);
    }
    return TRUE;
}

void Render(IDXGISwapChain* chain) {
    std::lock_guard<std::recursive_mutex> lock(g_mutex);
    if (!g_ready) {
        g_ready = Initialize(chain);
        if (!g_ready) return;
    }
    DXGI_SWAP_CHAIN_DESC description = {};
    if (FAILED(chain->GetDesc(&description)) || description.OutputWindow != g_window) return;
    RECT client = {};
    GetClientRect(g_window, &client);
    if (client.right <= 0 || client.bottom <= 0) return;

    // 백버퍼 뷰는 매번 만들고 바로 놓는다. 그래야 해상도 변경(ResizeBuffers)을 막지 않는다.
    ID3D11Texture2D* backBuffer = nullptr;
    if (FAILED(chain->GetBuffer(0, __uuidof(ID3D11Texture2D), reinterpret_cast<void**>(&backBuffer)))) return;
    D3D11_TEXTURE2D_DESC surface = {};
    backBuffer->GetDesc(&surface);
    ID3D11RenderTargetView* target = nullptr;
    const HRESULT made = g_device->CreateRenderTargetView(backBuffer, nullptr, &target);
    backBuffer->Release();
    if (FAILED(made)) return;

    g_scaleX = static_cast<float>(surface.Width) / client.right;
    g_scaleY = static_cast<float>(surface.Height) / client.bottom;

    ImGuiIO& io = ImGui::GetIO();
    io.DisplaySize = ImVec2(static_cast<float>(surface.Width), static_cast<float>(surface.Height));
    static ULONGLONG last = GetTickCount64();
    const ULONGLONG now = GetTickCount64();
    io.DeltaTime = now > last ? (now - last) / 1000.0f : 1.0f / 60.0f;
    last = now;

    static ULONGLONG lastSweep = 0;
    if (g_imeUsed && now - lastSweep > 250) {
        lastSweep = now;
        EnumWindows(HideImeBar, 0);
    }

    ImGui_ImplDX11_NewFrame();
    ImGui::NewFrame();
    chat::Draw(io.DisplaySize.x, io.DisplaySize.y);
    ImGui::Render();

    g_wantMouse = io.WantCaptureMouse;
    if (io.WantTextInput != g_typing) {
        g_typing = io.WantTextInput;
        PostMessageW(g_window, kImeMessage, io.WantTextInput ? 1 : 0, 0);
        if (!io.WantTextInput) io.ClearInputKeys();
    }
    if (chat::TakeSubmitted()) PostMessageW(g_window, kImeMessage, 2, 0);

    ID3D11RenderTargetView* oldTargets[D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT] = {};
    ID3D11DepthStencilView* oldDepth = nullptr;
    g_context->OMGetRenderTargets(D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT, oldTargets, &oldDepth);
    g_context->OMSetRenderTargets(1, &target, nullptr);
    ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
    g_context->OMSetRenderTargets(D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT, oldTargets, oldDepth);
    for (ID3D11RenderTargetView* old : oldTargets) {
        if (old) old->Release();
    }
    if (oldDepth) oldDepth->Release();
    target->Release();
}

// 오버레이의 오류로 게임이 죽지 않게 하고, 한 번 실패하면 끈다.
void SafeRender(IDXGISwapChain* chain) {
    if (g_failed) return;
    __try {
        Render(chain);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        g_failed = true;
        Log("overlay disabled: exception 0x%08lX", GetExceptionCode());
    }
}

// ---------------------------------------------------------------- 훅

using PresentFn = HRESULT(__stdcall*)(IDXGISwapChain*, UINT, UINT);
PresentFn g_present = nullptr;

HRESULT __stdcall HookedPresent(IDXGISwapChain* chain, UINT interval, UINT flags) {
    if (!(flags & DXGI_PRESENT_TEST)) SafeRender(chain);
    return g_present(chain, interval, flags);
}

// 임시 장치를 만들어 Present 의 주소를 알아낸 뒤 가로챈다. 먼저 가로챈 플러그인은 그대로 이어 부른다.
bool InstallHooks() {
    const wchar_t* className = L"StellarisAdvisorProbe";
    WNDCLASSEXW windowClass = {sizeof(windowClass)};
    windowClass.lpfnWndProc = DefWindowProcW;
    windowClass.hInstance = GetModuleHandleW(nullptr);
    windowClass.lpszClassName = className;
    RegisterClassExW(&windowClass);
    HWND window = CreateWindowExW(0, className, L"", WS_POPUP, 0, 0, 64, 64, nullptr, nullptr,
                                  windowClass.hInstance, nullptr);

    DXGI_SWAP_CHAIN_DESC description = {};
    description.BufferCount = 1;
    description.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    description.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    description.OutputWindow = window;
    description.SampleDesc.Count = 1;
    description.Windowed = TRUE;

    IDXGISwapChain* chain = nullptr;
    ID3D11Device* device = nullptr;
    ID3D11DeviceContext* context = nullptr;
    const HRESULT made = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                                                       D3D11_SDK_VERSION, &description, &chain, &device, nullptr,
                                                       &context);
    bool hooked = false;
    if (SUCCEEDED(made)) {
        void* target = (*reinterpret_cast<void***>(chain))[8];  // IDXGISwapChain::Present
        MH_STATUS status = MH_CreateHook(target, reinterpret_cast<void*>(&HookedPresent),
                                         reinterpret_cast<void**>(&g_present));
        if (status == MH_OK) status = MH_EnableHook(target);
        hooked = status == MH_OK;
        if (!hooked) Log("Present hook failed: %s", MH_StatusToString(status));
    } else {
        Log("D3D11 probe device failed: 0x%08lX", made);
    }
    if (context) context->Release();
    if (device) device->Release();
    if (chain) chain->Release();
    DestroyWindow(window);
    UnregisterClassW(className, windowClass.hInstance);
    return hooked;
}

DWORD WINAPI Start(LPVOID) {
    CreateDirectoryW((PluginDir() + L"\\logs").c_str(), nullptr);
    Log("loaded");
    const MH_STATUS status = MH_Initialize();
    if (status != MH_OK) {
        Log("MinHook: %s", MH_StatusToString(status));
        return 0;
    }
    Log(InstallHooks() ? "Present hook installed" : "no hook; overlay off");
    return 0;
}

}  // namespace
}  // namespace overlay

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(module);
        if (HANDLE thread = CreateThread(nullptr, 0, overlay::Start, nullptr, 0, nullptr)) CloseHandle(thread);
    }
    return TRUE;
}
