#include "TransactionChartModal.h"

#include <algorithm>
#include <string>
#include <vector>

#include "../WindowScale.h"
#include "DetailsPainter.h"
#include "TransactionDetailsSections.h"

namespace {

constexpr wchar_t windowClassName[] = L"GieDaTransactionChartModal";
constexpr int defaultWidth = 1000;
constexpr int defaultHeight = 620;
constexpr int minimumWidth = 520;
constexpr int minimumHeight = 360;
// Miejsce na tytuł sekcji, opis źródła danych i marginesy (jednostki bazowe).
constexpr int chartOverhead = 120;
constexpr int minimumChartHeight = 150;

/** Tworzy czcionkę Segoe UI o danej wysokości (0 przy błędzie). */
HFONT makeFont(int height, int weight) {
    return CreateFontW(
        -height, 0, 0, 0, weight, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
}

}  // namespace

bool TransactionChartModal::registerWindowClass(HINSTANCE instance) {
    WNDCLASSW windowClass{};
    windowClass.lpfnWndProc = windowProcedure;
    windowClass.hInstance = instance;
    windowClass.lpszClassName = windowClassName;
    windowClass.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
    windowClass.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
    return RegisterClassW(&windowClass) != 0 ||
           GetLastError() == ERROR_CLASS_ALREADY_EXISTS;
}

void TransactionChartModal::show(
    HINSTANCE instance, HWND parent, const TransactionDetails& details) {
    if (!registerWindowClass(instance)) {
        MessageBoxW(
            parent, L"Nie udało się przygotować okna wykresu.",
            L"Wykres transakcji", MB_ICONERROR);
        return;
    }
    // Kopia danych żyje w tej funkcji, więc okno nie wskazuje na zwolnioną
    // pamięć, nawet gdyby strona szczegółów została zamknięta w trakcie.
    const TransactionDetails localDetails = details;
    const std::string transactionId = localDetails.value("transaction_id");
    const std::wstring title = L"Wykres przebiegu transakcji #" +
        std::wstring(transactionId.begin(), transactionId.end());

    RECT parentBounds{};
    GetWindowRect(parent, &parentBounds);
    const int width = std::min<int>(
        WindowScale::size(parent, defaultWidth),
        std::max<int>(
            WindowScale::size(parent, minimumWidth),
            parentBounds.right - parentBounds.left - 40));
    const int height = std::min<int>(
        WindowScale::size(parent, defaultHeight),
        std::max<int>(
            WindowScale::size(parent, minimumHeight),
            parentBounds.bottom - parentBounds.top - 40));
    const int left = parentBounds.left +
        std::max<int>(0, (parentBounds.right - parentBounds.left - width) / 2);
    const int top = parentBounds.top +
        std::max<int>(0, (parentBounds.bottom - parentBounds.top - height) / 2);

    EnableWindow(parent, FALSE);
    HWND window = CreateWindowExW(
        WS_EX_DLGMODALFRAME, windowClassName, title.c_str(),
        WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_MAXIMIZEBOX,
        left, top, width, height, parent, nullptr, instance,
        const_cast<TransactionDetails*>(&localDetails));
    if (window == nullptr) {
        EnableWindow(parent, TRUE);
        SetActiveWindow(parent);
        MessageBoxW(
            parent, L"Nie udało się otworzyć okna wykresu.",
            L"Wykres transakcji", MB_ICONERROR);
        return;
    }
    ShowWindow(window, SW_SHOW);
    UpdateWindow(window);

    MSG message{};
    while (IsWindow(window)) {
        const BOOL received = GetMessageW(&message, nullptr, 0, 0);
        if (received <= 0) {
            if (received == 0) {
                PostQuitMessage(static_cast<int>(message.wParam));
            }
            if (IsWindow(window)) {
                DestroyWindow(window);
            }
            break;
        }
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    EnableWindow(parent, TRUE);
    SetActiveWindow(parent);
}

void TransactionChartModal::paint(
    HWND window, const TransactionDetails& details) {
    PAINTSTRUCT paintStruct{};
    HDC deviceContext = BeginPaint(window, &paintStruct);
    RECT client{};
    GetClientRect(window, &client);

    PaintFonts fonts;
    fonts.regular = makeFont(WindowScale::size(window, 8), FW_NORMAL);
    fonts.bold = makeFont(WindowScale::size(window, 8), FW_BOLD);
    fonts.title = makeFont(WindowScale::size(window, 14), FW_BOLD);
    fonts.small = makeFont(WindowScale::size(window, 7), FW_NORMAL);

    SetBkMode(deviceContext, TRANSPARENT);
    SelectObject(deviceContext, fonts.regular);
    std::vector<TransactionDetailsHitRegion> unusedHits;
    DetailsPainter painter(deviceContext, window, client, 0, fonts, unusedHits);

    // Wysokość wykresu rośnie razem z oknem; przeliczamy ją na jednostki bazowe.
    const int unit = std::max(1, WindowScale::size(window, 100));
    const int availableBase =
        (client.bottom - client.top) * 100 / unit - chartOverhead;
    TransactionDetailsSections::drawChart(
        painter, details, std::max(minimumChartHeight, availableBase));

    for (HFONT font : {fonts.regular, fonts.bold, fonts.title, fonts.small}) {
        if (font != nullptr) {
            DeleteObject(font);
        }
    }
    EndPaint(window, &paintStruct);
}

LRESULT CALLBACK TransactionChartModal::windowProcedure(
    HWND window, UINT message, WPARAM wParam, LPARAM lParam) {
    switch (message) {
        case WM_NCCREATE: {
            const auto* create = reinterpret_cast<CREATESTRUCTW*>(lParam);
            SetWindowLongPtrW(
                window, GWLP_USERDATA,
                reinterpret_cast<LONG_PTR>(create->lpCreateParams));
            break;
        }
        case WM_GETMINMAXINFO: {
            auto* info = reinterpret_cast<MINMAXINFO*>(lParam);
            info->ptMinTrackSize.x = WindowScale::size(window, minimumWidth);
            info->ptMinTrackSize.y = WindowScale::size(window, minimumHeight);
            return 0;
        }
        case WM_SIZE:
            InvalidateRect(window, nullptr, TRUE);
            return 0;
        case WM_PAINT: {
            const auto* details = reinterpret_cast<const TransactionDetails*>(
                GetWindowLongPtrW(window, GWLP_USERDATA));
            if (details != nullptr) {
                paint(window, *details);
                return 0;
            }
            break;
        }
        case WM_KEYDOWN:
            if (wParam == VK_ESCAPE) {
                DestroyWindow(window);
                return 0;
            }
            break;
        case WM_CLOSE:
            DestroyWindow(window);
            return 0;
        default:
            break;
    }
    return DefWindowProcW(window, message, wParam, lParam);
}
