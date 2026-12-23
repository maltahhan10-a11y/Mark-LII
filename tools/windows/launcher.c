/* Jarvis.exe: Python itself under Jarvis's own name and icon.
 *
 * It sits next to python312.dll in the bundled runtime. Started without
 * arguments it runs main.py; with arguments it behaves exactly like
 * pythonw.exe, so sys.executable keeps working for everything Jarvis starts
 * (pip, the lock window, scheduled reminders).
 */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

typedef int (*PyMain)(int, wchar_t **);

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, LPWSTR line, int show)
{
    static wchar_t exe[4096], root[4096], script[4200], dll[4200];
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    wchar_t *mine[5];

    GetModuleFileNameW(NULL, exe, 4096);
    wcscpy_s(root, 4096, exe);
    *wcsrchr(root, L'\\') = 0;                          /* ...\Jarvis\runtime */
    swprintf_s(dll, 4200, L"%s\\python312.dll", root);
    *wcsrchr(root, L'\\') = 0;                          /* ...\Jarvis */

    /* Another Python on this PC must not lend us its libraries. */
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);

    if (argc < 2) {
        /* Already running? Then this click means "show yourself". */
        CreateMutexW(NULL, FALSE, L"Local\\JarvisMarkLII");
        if (GetLastError() == ERROR_ALREADY_EXISTS) {
            HANDLE show_event = OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Local\\JarvisShow");
            if (show_event) {
                AllowSetForegroundWindow(ASFW_ANY);
                SetEvent(show_event);
                return 0;
            }
        }
        swprintf_s(script, 4200, L"%s\\main.py", root);
        SetCurrentDirectoryW(root);
        mine[0] = exe; mine[1] = L"-X"; mine[2] = L"utf8"; mine[3] = script; mine[4] = NULL;
        argv = mine;
        argc = 4;
    }

    HMODULE py = LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    PyMain run = py ? (PyMain)GetProcAddress(py, "Py_Main") : NULL;
    if (!run) {
        MessageBoxW(NULL, L"Jarvis's files are incomplete. Run the installer again.", L"Jarvis", MB_ICONERROR);
        return 1;
    }
    return run(argc, argv);
}
