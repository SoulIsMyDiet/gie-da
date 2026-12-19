#include "TransactionChartRenderer.h"

#include <algorithm>
#include <ctime>
#include <iomanip>
#include <sstream>

#include "TransactionChartLayout.h"
#include "TransactionDetailsFormatter.h"

namespace {

constexpr COLORREF bullishColor = RGB(0, 150, 0);
constexpr COLORREF bearishColor = RGB(200, 0, 0);
constexpr COLORREF entryColor = RGB(0, 70, 200);
constexpr COLORREF takeProfitColor = RGB(0, 150, 0);
constexpr COLORREF stopLossColor = RGB(200, 0, 0);
constexpr COLORREF gridColor = RGB(225, 225, 225);

/**
 * Wybiera liczbę miejsc po przecinku dla etykiet osi cen.
 * @param range Rozpiętość osi cen.
 */
int decimalsForRange(double range) {
    if (range < 0.05) {
        return 5;
    }
    if (range < 5.0) {
        return 3;
    }
    return range < 500.0 ? 2 : 1;
}

/**
 * Formatuje liczbę ze stałą liczbą miejsc po przecinku.
 */
std::wstring formatPrice(double value, int decimals) {
    std::wostringstream stream;
    stream << std::fixed << std::setprecision(decimals) << value;
    return stream.str();
}

/**
 * Formatuje czas UTC jako "RRRR-MM-DD GG:MM".
 * @param epochUtc Sekundy od 1970-01-01 UTC.
 */
std::wstring formatUtc(std::int64_t epochUtc) {
    const std::time_t timeValue = static_cast<std::time_t>(epochUtc);
    const std::tm* parts = std::gmtime(&timeValue);
    if (parts == nullptr) {
        return L"?";
    }
    wchar_t buffer[32]{};
    std::wcsftime(buffer, 32, L"%Y-%m-%d %H:%M", parts);
    return buffer;
}

/**
 * Rysuje poziomą linię przerywaną z etykietą po prawej stronie.
 */
void drawLevel(
    HDC deviceContext, const RECT& plot, int y, COLORREF color,
    const std::wstring& label, const PaintFonts& fonts) {
    HPEN pen = CreatePen(PS_DASH, 1, color);
    if (pen == nullptr) {
        return;
    }
    const HGDIOBJ previous = SelectObject(deviceContext, pen);
    MoveToEx(deviceContext, plot.left, y, nullptr);
    LineTo(deviceContext, plot.right, y);
    SelectObject(deviceContext, previous);
    DeleteObject(pen);

    SelectObject(deviceContext, fonts.small);
    SetTextColor(deviceContext, color);
    RECT labelBounds{plot.left + 4, y - 16, plot.right - 4, y - 1};
    DrawTextW(
        deviceContext, label.c_str(), static_cast<int>(label.size()),
        &labelBounds, DT_RIGHT | DT_BOTTOM | DT_SINGLELINE | DT_NOPREFIX);
}

/**
 * Rysuje pionowy znacznik zdarzenia (wejście/zamknięcie) z podpisem u góry.
 */
void drawMarker(
    HDC deviceContext, const RECT& plot, int x, COLORREF color,
    const std::wstring& label, const PaintFonts& fonts, bool labelOnLeft) {
    HPEN pen = CreatePen(PS_DOT, 1, color);
    if (pen == nullptr) {
        return;
    }
    const HGDIOBJ previous = SelectObject(deviceContext, pen);
    MoveToEx(deviceContext, plot.left + x, plot.top, nullptr);
    LineTo(deviceContext, plot.left + x, plot.bottom);
    SelectObject(deviceContext, previous);
    DeleteObject(pen);

    SelectObject(deviceContext, fonts.small);
    SetTextColor(deviceContext, color);
    RECT labelBounds = labelOnLeft
        ? RECT{plot.left + x - 220, plot.top + 2, plot.left + x - 3,
               plot.top + 18}
        : RECT{plot.left + x + 3, plot.top + 2, plot.left + x + 220,
               plot.top + 18};
    DrawTextW(
        deviceContext, label.c_str(), static_cast<int>(label.size()),
        &labelBounds,
        (labelOnLeft ? DT_RIGHT : DT_LEFT) | DT_TOP | DT_SINGLELINE |
            DT_NOPREFIX);
}

/**
 * Konwertuje tekst UTF-8 na UTF-16 (do etykiet).
 */
std::wstring widen(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    const int length = MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (length <= 0) {
        return L"?";
    }
    std::wstring result(static_cast<std::size_t>(length), L'\0');
    MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), result.data(),
        length);
    return result;
}

}  // namespace

void TransactionChartRenderer::draw(
    DetailsPainter& painter, const TransactionDetails& details,
    int chartHeight) {
    HDC dc = painter.deviceContext();
    const PaintFonts& fonts = painter.fonts();
    const RECT block = painter.reserveBlock(chartHeight);

    HBRUSH background = CreateSolidBrush(RGB(252, 252, 252));
    if (background != nullptr) {
        FillRect(dc, &block, background);
        DeleteObject(background);
    }
    FrameRect(dc, &block, static_cast<HBRUSH>(GetStockObject(GRAY_BRUSH)));

    if (details.candles.empty()) {
        SelectObject(dc, fonts.regular);
        SetTextColor(dc, RGB(96, 96, 96));
        RECT message = block;
        const std::wstring text =
            L"Brak świec M1 w bazie dla okresu tej transakcji "
            L"(tabela candles_IBKR) – wykres nie może zostać narysowany.";
        DrawTextW(
            dc, text.c_str(), static_cast<int>(text.size()), &message,
            DT_CENTER | DT_VCENTER | DT_WORDBREAK | DT_NOPREFIX);
        return;
    }

    const int leftMargin = painter.scaled(56);
    const int bottomMargin = painter.scaled(18);
    RECT plot{
        block.left + leftMargin, block.top + painter.scaled(4),
        block.right - painter.scaled(8), block.bottom - bottomMargin};
    const int plotWidth = plot.right - plot.left;
    const int plotHeight = plot.bottom - plot.top;
    const ChartLevels levels =
        TransactionDetailsFormatter::buildChartLevels(details);
    const TransactionChartLayout layout(
        details.candles, levels, plotWidth, plotHeight);
    if (!layout.isDrawable()) {
        return;
    }

    // Siatka cen z etykietami na osi pionowej.
    const double range = layout.priceMax() - layout.priceMin();
    const int decimals = decimalsForRange(range);
    SelectObject(dc, fonts.small);
    for (int tick = 0; tick <= 4; ++tick) {
        const double price = layout.priceMax() - range * tick / 4.0;
        const int y = plot.top + layout.yForPrice(price);
        HPEN pen = CreatePen(PS_SOLID, 1, gridColor);
        if (pen != nullptr) {
            const HGDIOBJ previous = SelectObject(dc, pen);
            MoveToEx(dc, plot.left, y, nullptr);
            LineTo(dc, plot.right, y);
            SelectObject(dc, previous);
            DeleteObject(pen);
        }
        SetTextColor(dc, RGB(80, 80, 80));
        RECT labelBounds{block.left + 2, y - 8, plot.left - 4, y + 8};
        const std::wstring label = formatPrice(price, decimals);
        DrawTextW(
            dc, label.c_str(), static_cast<int>(label.size()), &labelBounds,
            DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
    }

    // Świece OHLC (nie Bid/Ask).
    const int bodyWidth = layout.bodyWidth();
    for (const TransactionCandle& candle : details.candles) {
        const int x = plot.left + layout.xForEpoch(candle.openEpochUtc);
        const COLORREF color =
            candle.close >= candle.open ? bullishColor : bearishColor;
        HPEN pen = CreatePen(PS_SOLID, 1, color);
        HBRUSH brush = CreateSolidBrush(color);
        if (pen == nullptr || brush == nullptr) {
            if (pen != nullptr) {
                DeleteObject(pen);
            }
            if (brush != nullptr) {
                DeleteObject(brush);
            }
            continue;
        }
        const HGDIOBJ previousPen = SelectObject(dc, pen);
        const HGDIOBJ previousBrush = SelectObject(dc, brush);
        MoveToEx(dc, x, plot.top + layout.yForPrice(candle.high), nullptr);
        LineTo(dc, x, plot.top + layout.yForPrice(candle.low) + 1);
        const int bodyTop =
            plot.top + layout.yForPrice(std::max(candle.open, candle.close));
        const int bodyBottom =
            plot.top + layout.yForPrice(std::min(candle.open, candle.close));
        Rectangle(
            dc, x - bodyWidth / 2, bodyTop, x - bodyWidth / 2 + bodyWidth + 1,
            std::max(bodyBottom, bodyTop + 1) + 1);
        SelectObject(dc, previousBrush);
        SelectObject(dc, previousPen);
        DeleteObject(brush);
        DeleteObject(pen);
    }

    // Poziomy wejścia, TP i SL.
    if (levels.hasEntry) {
        drawLevel(
            dc, plot, plot.top + layout.yForPrice(levels.entry), entryColor,
            L"Wejście " + formatPrice(levels.entry, decimals), fonts);
    }
    if (levels.hasTakeProfit) {
        drawLevel(
            dc, plot, plot.top + layout.yForPrice(levels.takeProfit),
            takeProfitColor,
            L"TP " + formatPrice(levels.takeProfit, decimals), fonts);
    }
    if (levels.hasStopLoss) {
        drawLevel(
            dc, plot, plot.top + layout.yForPrice(levels.stopLoss),
            stopLossColor, L"SL " + formatPrice(levels.stopLoss, decimals),
            fonts);
    }

    // Znaczniki wejścia i zamknięcia (w bazie zapisany jest koniec świecy).
    const auto entryOpen = TransactionDetailsFormatter::candleOpenFromEndEpoch(
        details.value("opened_epoch"));
    const auto exitOpen = TransactionDetailsFormatter::candleOpenFromEndEpoch(
        details.value("closed_epoch"));
    if (entryOpen.has_value()) {
        drawMarker(
            dc, plot, layout.xForEpoch(*entryOpen), entryColor, L"Wejście",
            fonts, true);
    }
    if (exitOpen.has_value()) {
        const std::string reason = details.value("derived_exit_reason");
        const std::wstring label = L"Zamknięcie – " +
            widen(TransactionDetailsFormatter::exitReasonLabel(reason));
        drawMarker(
            dc, plot, layout.xForEpoch(*exitOpen),
            reason == "take_profit" ? takeProfitColor
            : reason == "stop_loss" ? stopLossColor
                                    : RGB(90, 90, 90),
            label, fonts, false);
    }

    // Oś czasu (UTC): początek i koniec okna.
    SelectObject(dc, fonts.small);
    SetTextColor(dc, RGB(80, 80, 80));
    RECT startBounds{plot.left, plot.bottom + 1, plot.left + 200, block.bottom};
    const std::wstring startLabel =
        formatUtc(details.candles.front().openEpochUtc) + L" UTC";
    DrawTextW(
        dc, startLabel.c_str(), static_cast<int>(startLabel.size()),
        &startBounds, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
    RECT endBounds{plot.right - 200, plot.bottom + 1, plot.right, block.bottom};
    const std::wstring endLabel =
        formatUtc(details.candles.back().openEpochUtc) + L" UTC";
    DrawTextW(
        dc, endLabel.c_str(), static_cast<int>(endLabel.size()), &endBounds,
        DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
}
