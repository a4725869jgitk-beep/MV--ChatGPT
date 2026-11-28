#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

#define LONG_PATH 32768

static int show_error(const wchar_t *message)
{
    MessageBoxW(NULL, message, L"WhiteDragon MV Studio", MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
    return 1;
}

static void show_startup_error(const wchar_t *message, DWORD code)
{
    wchar_t detail[768];
    swprintf(detail, sizeof(detail) / sizeof(detail[0]),
             L"%ls\n\n錯誤代碼 0x%08lX\n\n"
             L"可從解壓縮後的資料夾開啟 Start-Diagnostics.cmd，查看簡化介面的診斷訊息。\n"
             L"啟動記錄在 %%LOCALAPPDATA%%\\WhiteDragonMVStudio\\logs",
             message, (unsigned long)code);
    show_error(detail);
}

static BOOL run_studio(PCWSTR root, PCWSTR interpreter, PCWSTR arguments, BOOL safe, DWORD *code)
{
    static wchar_t command[LONG_PATH];
    int size = swprintf(command, LONG_PATH, L"\"%ls\" \"%ls\\app\\launch.py\" %ls%ls",
                        interpreter, root, safe ? L"--safe-startup " : L"", arguments);
    if (size < 0 || size >= LONG_PATH) {
        *code = ERROR_FILENAME_EXCED_RANGE;
        return FALSE;
    }

    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    if (!CreateProcessW(interpreter, command, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                        NULL, root, &startup, &process)) {
        *code = GetLastError();
        return FALSE;
    }

    AllowSetForegroundWindow(process.dwProcessId);
    CloseHandle(process.hThread);
    BOOL finished = WaitForSingleObject(process.hProcess, INFINITE) == WAIT_OBJECT_0 &&
                    GetExitCodeProcess(process.hProcess, code);
    if (!finished)
        *code = GetLastError();
    CloseHandle(process.hProcess);
    return finished;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show)
{
    (void)instance;
    (void)previous;
    (void)show;
    static wchar_t root[LONG_PATH];
    static wchar_t interpreter[LONG_PATH];
    DWORD length = GetModuleFileNameW(NULL, root, LONG_PATH);
    if (length == 0 || length >= LONG_PATH)
        return show_error(L"The Studio path could not be read.");
    wchar_t *slash = wcsrchr(root, L'\\');
    if (slash == NULL)
        return show_error(L"The Studio folder could not be found.");
    *slash = L'\0';

    int interpreter_size = swprintf(interpreter, LONG_PATH, L"%ls\\runtime\\python.exe", root);
    if (interpreter_size < 0 || interpreter_size >= LONG_PATH)
        return show_error(L"The Studio path is too long.");

    // Each launch reports its own first frame even when more than one Studio is open.
    wchar_t event_name[96];
    swprintf(event_name, sizeof(event_name) / sizeof(event_name[0]), L"Local\\WhiteDragon.MVStudio.Startup.%lu.%llu",
             (unsigned long)GetCurrentProcessId(), (unsigned long long)GetTickCount64());
    HANDLE ready = CreateEventW(NULL, TRUE, FALSE, event_name);
    if (!ready) {
        show_startup_error(L"無法建立工作台啟動通知。", GetLastError());
        return 1;
    }
    if (!SetEnvironmentVariableW(L"WDMV_STARTUP_EVENT", event_name)) {
        DWORD error = GetLastError();
        CloseHandle(ready);
        show_startup_error(L"無法設定工作台啟動通知。", error);
        return 1;
    }

    DWORD exit_code = 0;
    BOOL finished = run_studio(root, interpreter, arguments, FALSE, &exit_code);
    BOOL shown = WaitForSingleObject(ready, 0) == WAIT_OBJECT_0;
    if (finished && !shown && !*arguments) {
        // A double-click that exits before showing a window can retry the diagnostic appearance.
        finished = run_studio(root, interpreter, arguments, TRUE, &exit_code);
        shown = WaitForSingleObject(ready, 0) == WAIT_OBJECT_0;
    }
    CloseHandle(ready);

    if (!finished) {
        show_startup_error(L"無法執行或監控工作台。請確認已完整解壓縮 ZIP。", exit_code);
        return 1;
    }
    if (!shown) {
        show_startup_error(L"工作台在視窗顯示前結束。", exit_code ? exit_code : ERROR_APP_INIT_FAILURE);
        return 1;
    }
    if (exit_code != 0)
        show_startup_error(L"工作台因錯誤而關閉。", exit_code);
    return (int)exit_code;
}
