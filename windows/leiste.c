// Knopf „Zurück zu TabDesk“ auf dem Windows-Schreibtisch: leiste.exe ZEICHEN BEREIT
// Ein Tipp legt die Datei ZEICHEN an, TabDesk holt dann seine eigene Oberfläche nach vorne.
// BEREIT entsteht, sobald der Knopf zu sehen ist. Solange er da ist, schließt Wine den Schreibtisch nicht.
// ARM64, damit der Knopf auch ohne Übersetzer läuft. Bauen: siehe bauen.sh
#include <windows.h>
#include <shellapi.h>

static WCHAR **args;
static HFONT font;

static void touch(const WCHAR *path) {
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
}

// Zwei Eigenheiten der Leiste von Wine: Schließt sich ein Dialog, zieht sie die Tastatur an sich und gibt sie nicht mehr her.
// Und sie schiebt sich über diesen Knopf. Deshalb darf sie nicht aktiv werden und endet vor dem Knopf.
static void tame(HWND window) {
    HWND tray = FindWindowW(L"Shell_TrayWnd", 0);
    RECT bar, own;
    if (!tray || !GetWindowRect(tray, &bar) || !GetWindowRect(window, &own)) return;
    LONG style = GetWindowLongW(tray, GWL_EXSTYLE);
    if (!(style & WS_EX_NOACTIVATE)) SetWindowLongW(tray, GWL_EXSTYLE, style | WS_EX_NOACTIVATE);
    if (bar.right > own.left)
        SetWindowPos(tray, 0, 0, 0, own.left - bar.left, bar.bottom - bar.top, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
}

static LRESULT CALLBACK handle(HWND window, UINT message, WPARAM w, LPARAM l) {
    static BOOL down;
    switch (message) {
    case WM_PAINT: {
        PAINTSTRUCT paint;
        RECT area;
        HDC dc = BeginPaint(window, &paint);
        HBRUSH brush = CreateSolidBrush(down ? RGB(13, 88, 120) : RGB(20, 122, 160));
        GetClientRect(window, &area);
        FillRect(dc, &area, brush);
        DeleteObject(brush);
        SelectObject(dc, font);
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, RGB(255, 255, 255));
        DrawTextW(dc, L"Zur\u00fcck zu TabDesk", -1, &area, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        EndPaint(window, &paint);
        return 0;
    }
    case WM_LBUTTONDOWN:
    case WM_LBUTTONUP:
        down = message == WM_LBUTTONDOWN;
        InvalidateRect(window, 0, FALSE);
        if (!down) touch(args[1]);
        return 0;
    case WM_MOUSEACTIVATE:
        return MA_NOACTIVATE;
    case WM_CLOSE:  // bleibt, bis TabDesk Windows beendet
        return 0;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    case WM_TIMER:
        tame(window);
        // manche Programme legen sich über alles andere
        SetWindowPos(window, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        return 0;
    }
    return DefWindowProcW(window, message, w, l);
}

int WINAPI WinMain(HINSTANCE instance, HINSTANCE before, LPSTR line, int show) {
    int count;
    MSG message;
    WNDCLASSW kind = {0};
    int width = 190, height = 34;
    args = CommandLineToArgvW(GetCommandLineW(), &count);
    if (count < 3) return 1;
    font = CreateFontW(-16, 0, 0, 0, FW_BOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Tahoma");
    kind.lpfnWndProc = handle;
    kind.hInstance = instance;
    kind.lpszClassName = L"TabDeskLeiste";
    kind.hCursor = LoadCursorW(0, (LPCWSTR)IDC_HAND);
    RegisterClassW(&kind);
    // Fenster mit unsichtbarem Besitzer zeigt Wine nicht in seiner Leiste.
    HWND owner = CreateWindowExW(0, L"STATIC", L"", WS_POPUP, 0, 0, 0, 0, 0, 0, instance, 0);
    HWND window = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, L"TabDeskLeiste", L"", WS_POPUP,
                                  GetSystemMetrics(SM_CXSCREEN) - width, GetSystemMetrics(SM_CYSCREEN) - height, width, height, owner, 0, instance, 0);
    if (!window) return 2;
    ShowWindow(window, SW_SHOWNOACTIVATE);
    UpdateWindow(window);
    tame(window);
    SetTimer(window, 1, 2000, 0);
    touch(args[2]);
    while (GetMessageW(&message, 0, 0, 0) > 0) DispatchMessageW(&message);
    return 0;
}
