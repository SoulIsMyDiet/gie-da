#include "TransactionDetailsPage.h"

#include <algorithm>
#include <utility>

#include "../WindowScale.h"
#include "DetailsPainter.h"
#include "ErrorLogger.h"
#include "TransactionChartModal.h"
#include "TransactionDetailsSections.h"

namespace {

constexpr int backButtonId = 2200;
constexpr int backButtonWidth = 90;
constexpr int backButtonHeight = 24;
constexpr int chartButtonId = 2201;
constexpr int chartButtonWidth = 170;
constexpr int buttonGap = 12;
constexpr int bottomRowHeight = 36;
constexpr int contentMargin = 12;

/**
 * Tworzy czcionkę Segoe UI o danej wysokości (0 przy błędzie).
 * @param height Wysokość w pikselach.
 * @param weight Grubość (FW_NORMAL / FW_BOLD).
 */
HFONT makeFont(int height, int weight) {
    return CreateFontW(
        -height, 0, 0, 0, weight, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
}

}  // namespace

TransactionDetailsPage::~TransactionDetailsPage() {
    if (buttonFont_ != nullptr) {
        DeleteObject(buttonFont_);
        buttonFont_ = nullptr;
    }
}

bool TransactionDetailsPage::create(HINSTANCE instance, HWND parent) {
    instance_ = instance;
    parent_ = parent;
    backButton_ = CreateWindowExW(
        0, L"BUTTON", L"Powrót", WS_CHILD | BS_PUSHBUTTON, 0, 0, 10, 10,
        parent, reinterpret_cast<HMENU>(static_cast<INT_PTR>(backButtonId)),
        instance, nullptr);
    if (backButton_ == nullptr) {
        ErrorLogger::error("Nie udało się utworzyć przycisku Powrót.");
        return false;
    }
    chartButton_ = CreateWindowExW(
        0, L"BUTTON", L"Pokaż wykres transakcji", WS_CHILD | BS_PUSHBUTTON,
        0, 0, 10, 10, parent,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(chartButtonId)),
        instance, nullptr);
    if (chartButton_ == nullptr) {
        ErrorLogger::error("Nie udało się utworzyć przycisku wykresu.");
        return false;
    }
    ShowWindow(backButton_, SW_HIDE);
    ShowWindow(chartButton_, SW_HIDE);
    return true;
}

void TransactionDetailsPage::openTransaction(const std::string& transactionId) {
    transactionId_ = transactionId;
    details_ = TransactionDetails{};
    status_.clear();
    loaded_ = false;
    expanded_.clear();
    scrollOffset_ = 0;
    visible_ = true;

    // Wyjątki z warstwy sieciowej nie mogą zamknąć aplikacji z poziomu
    // kliknięcia, dlatego błąd pokazujemy w widoku i zapisujemy w logu.
    try {
        std::string error;
        if (CandleHistoryClient::fetchTransactionDetails(
                transactionId, details_, error)) {
            loaded_ = true;
        } else {
            status_ = error.empty() ? "Nie udało się pobrać transakcji." : error;
            ErrorLogger::error(status_);
        }
    } catch (const std::exception& exception) {
        status_ = std::string("Błąd pobierania transakcji: ") + exception.what();
        ErrorLogger::error(status_);
    }

    positionControls();
    if (parent_ != nullptr) {
        InvalidateRect(parent_, nullptr, TRUE);
    }
}

void TransactionDetailsPage::close() {
    visible_ = false;
    loaded_ = false;
    details_ = TransactionDetails{};
    status_.clear();
    expanded_.clear();
    hitRegions_.clear();
    scrollOffset_ = 0;
    if (backButton_ != nullptr) {
        ShowWindow(backButton_, SW_HIDE);
    }
    if (chartButton_ != nullptr) {
        ShowWindow(chartButton_, SW_HIDE);
    }
}

bool TransactionDetailsPage::isVisible() const {
    return visible_;
}

std::string TransactionDetailsPage::currentTransactionId() const {
    return visible_ ? transactionId_ : std::string();
}

bool TransactionDetailsPage::handleCommand(int controlId, int notificationCode) {
    if (visible_ && controlId == chartButtonId &&
        notificationCode == BN_CLICKED) {
        // Backend: wykres dotyczy aktualnie wyświetlanej transakcji.
        if (loaded_) {
            TransactionChartModal::show(instance_, parent_, details_);
        }
        return true;
    }
    if (!visible_ || controlId != backButtonId || notificationCode != BN_CLICKED) {
        return false;
    }
    if (backHandler_ && backHandler_()) {
        return true;
    }
    return true;
}

bool TransactionDetailsPage::handleClick(POINT point) {
    if (!visible_) {
        return false;
    }
    for (const TransactionDetailsHitRegion& region : hitRegions_) {
        if (!PtInRect(&region.bounds, point)) {
            continue;
        }
        if (region.action == "toggle") {
            if (!expanded_.erase(region.payload)) {
                expanded_.insert(region.payload);
            }
            InvalidateRect(parent_, nullptr, TRUE);
        } else if (region.action == "open_signal" && openSignalHandler_) {
            const std::string payload = region.payload;
            openSignalHandler_(payload);
        } else if (region.action == "open_transaction" && openTransactionHandler_) {
            const std::string payload = region.payload;
            openTransactionHandler_(payload);
        }
        return true;
    }
    return false;
}

bool TransactionDetailsPage::handleSetCursor() const {
    if (!visible_ || parent_ == nullptr) {
        return false;
    }
    POINT point{};
    GetCursorPos(&point);
    ScreenToClient(parent_, &point);
    for (const TransactionDetailsHitRegion& region : hitRegions_) {
        if (PtInRect(&region.bounds, point)) {
            SetCursor(LoadCursorW(nullptr, MAKEINTRESOURCEW(32649)));
            return true;
        }
    }
    return false;
}

bool TransactionDetailsPage::handleMouseWheel(int wheelDelta) {
    if (!visible_) {
        return false;
    }
    scrollOffset_ -= wheelDelta / WHEEL_DELTA * WindowScale::size(parent_, 40);
    clampScroll();
    InvalidateRect(parent_, nullptr, TRUE);
    return true;
}

void TransactionDetailsPage::positionControls() {
    if (backButton_ == nullptr || chartButton_ == nullptr ||
        parent_ == nullptr) {
        return;
    }
    if (!visible_) {
        ShowWindow(backButton_, SW_HIDE);
        ShowWindow(chartButton_, SW_HIDE);
        return;
    }
    RECT client{};
    GetClientRect(parent_, &client);
    const int width = WindowScale::size(parent_, backButtonWidth);
    const int chartWidth = WindowScale::size(parent_, chartButtonWidth);
    const int gap = WindowScale::size(parent_, buttonGap);
    const int height = WindowScale::size(parent_, backButtonHeight);
    const int bottomRow = WindowScale::size(parent_, bottomRowHeight);
    // Oba przyciski stoją obok siebie, wyśrodkowane w dolnym wierszu.
    const int startX = (client.right - (width + gap + chartWidth)) / 2;
    const int rowY = client.bottom - bottomRow + (bottomRow - height) / 2;
    MoveWindow(backButton_, startX, rowY, width, height, TRUE);
    MoveWindow(chartButton_, startX + width + gap, rowY, chartWidth, height, TRUE);
    std::vector<HWND> controls{backButton_, chartButton_};
    WindowScale::updateFont(
        parent_, buttonFont_, buttonFontHeight_, 9, controls);
    ShowWindow(backButton_, SW_SHOW);
    ShowWindow(chartButton_, loaded_ ? SW_SHOW : SW_HIDE);
}

RECT TransactionDetailsPage::viewportArea(const RECT& clientArea) const {
    const int margin = WindowScale::size(parent_, contentMargin);
    return RECT{
        clientArea.left + margin, clientArea.top + margin,
        clientArea.right - margin,
        clientArea.bottom - WindowScale::size(parent_, bottomRowHeight)};
}

void TransactionDetailsPage::clampScroll() const {
    const int maximum = std::max(0, contentHeight_ - viewportHeight_);
    scrollOffset_ = std::clamp(scrollOffset_, 0, maximum);
}

void TransactionDetailsPage::draw(HDC deviceContext, RECT& clientArea) const {
    if (!visible_ || parent_ == nullptr) {
        return;
    }
    const RECT viewport = viewportArea(clientArea);
    viewportHeight_ = viewport.bottom - viewport.top;
    hitRegions_.clear();

    PaintFonts fonts;
    fonts.regular = makeFont(WindowScale::size(parent_, 8), FW_NORMAL);
    fonts.bold = makeFont(WindowScale::size(parent_, 8), FW_BOLD);
    fonts.title = makeFont(WindowScale::size(parent_, 14), FW_BOLD);
    fonts.small = makeFont(WindowScale::size(parent_, 7), FW_NORMAL);

    const int savedState = SaveDC(deviceContext);
    // Rysowanie nie może wyjść poza przewijany obszar (nad przyciskiem Powrót).
    IntersectClipRect(
        deviceContext, viewport.left, viewport.top, viewport.right,
        viewport.bottom);
    SetBkMode(deviceContext, TRANSPARENT);
    SelectObject(deviceContext, fonts.regular);

    clampScroll();
    DetailsPainter painter(
        deviceContext, parent_, viewport, scrollOffset_, fonts, hitRegions_);

    if (!loaded_) {
        painter.textLine(
            {L"Transakcja #" +
                 std::wstring(transactionId_.begin(), transactionId_.end()),
             RGB(0, 0, 0), true},
            fonts.title);
        const std::string message =
            status_.empty() ? "Brak danych transakcji." : status_;
        const int length = MultiByteToWideChar(
            CP_UTF8, 0, message.data(), static_cast<int>(message.size()),
            nullptr, 0);
        std::wstring wide(static_cast<std::size_t>(std::max(length, 0)), L'\0');
        if (length > 0) {
            MultiByteToWideChar(
                CP_UTF8, 0, message.data(), static_cast<int>(message.size()),
                wide.data(), length);
        }
        painter.wrappedText(wide, RGB(200, 0, 0), 0, 2000);
    } else {
        using namespace TransactionDetailsSections;
        // Mix: na szerokim oknie wykres i statystyki są w lewej kolumnie,
        // a dane transakcji w prawej; na wąskim sekcje układają się pod sobą.
        const int gap = painter.scaled(16);
        const bool twoColumns = painter.width() >= painter.scaled(900);
        if (twoColumns) {
            const int leftWidth = (painter.width() - gap) * 40 / 100;
            const int rightWidth = painter.width() - gap - leftWidth;
            const int startY = painter.contentY();

            painter.setColumn(0, leftWidth);
            drawPotential(painter, details_);
            const int leftEndY = painter.contentY();

            painter.setContentY(startY);
            painter.setColumn(leftWidth + gap, rightWidth);
            drawHeader(painter, details_);
            drawParameters(painter, details_);
            drawSignal(painter, details_, expanded_);
            painter.setContentY(std::max(leftEndY, painter.contentY()));
            painter.resetColumn();
        } else {
            drawHeader(painter, details_);
            drawParameters(painter, details_);
            drawSignal(painter, details_, expanded_);
            drawPotential(painter, details_);
        }
        drawAIVerification(painter, details_, expanded_);
        drawVariants(painter, details_);
        drawTechnical(painter, details_, expanded_);
    }
    contentHeight_ = painter.contentY() + WindowScale::size(parent_, 12);
    clampScroll();

    RestoreDC(deviceContext, savedState);
    for (HFONT font : {fonts.regular, fonts.bold, fonts.title, fonts.small}) {
        if (font != nullptr) {
            DeleteObject(font);
        }
    }
}

void TransactionDetailsPage::setBackHandler(std::function<bool()> handler) {
    backHandler_ = std::move(handler);
}

void TransactionDetailsPage::setOpenSignalHandler(
    std::function<void(const std::string&)> handler) {
    openSignalHandler_ = std::move(handler);
}

void TransactionDetailsPage::setOpenTransactionHandler(
    std::function<void(const std::string&)> handler) {
    openTransactionHandler_ = std::move(handler);
}
