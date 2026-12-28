@echo off
rem Builds dist\stellaris-advisor-overlay\ (Visual Studio 2022 Build Tools, x64).
setlocal
call "%ProgramFiles(x86)%\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
cd /d "%~dp0"
set OUT=dist\stellaris-advisor-overlay
if not exist build mkdir build
if not exist %OUT%\config mkdir %OUT%\config
if not exist %OUT%\logs mkdir %OUT%\logs

cl /nologo /LD /O2 /MT /EHsc /std:c++17 /utf-8 /W3 /D_CRT_SECURE_NO_WARNINGS ^
  /Ideps\imgui /Ideps\imgui\backends /Ideps\minhook\include ^
  src\main.cpp src\chat.cpp src\bridge.cpp ^
  deps\imgui\imgui.cpp deps\imgui\imgui_draw.cpp deps\imgui\imgui_tables.cpp deps\imgui\imgui_widgets.cpp ^
  deps\imgui\backends\imgui_impl_dx11.cpp ^
  deps\minhook\src\buffer.c deps\minhook\src\hook.c deps\minhook\src\trampoline.c deps\minhook\src\hde\hde64.c ^
  /Fobuild\ /Fe%OUT%\stellaris_advisor_overlay.dll ^
  /link /IMPLIB:build\overlay.lib d3d11.lib dxgi.lib d3dcompiler.lib user32.lib imm32.lib || exit /b 1

copy /y stl-plugin.json %OUT%\ >nul
rem First build only: write a config that points at this checkout.
if exist %OUT%\config\overlay.ini goto done
>%OUT%\config\overlay.ini echo python=python.exe
>>%OUT%\config\overlay.ini echo bridge=%~dp0..\advisor\bridge.py
>>%OUT%\config\overlay.ini echo model=claude-opus-5-6
:done
echo built %OUT%
