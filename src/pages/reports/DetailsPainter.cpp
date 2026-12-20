#include "DetailsPainter.h"

#include <algorithm>
#include <numeric>

#include "../WindowScale.h"

namespace {

/**
 * Rysuje tekst jednowierszowo z wielokropkiem w podanym prostokącie.
 */
void drawEllipsized(
    HDC deviceContext, const std::wstring& text, RECT bounds,
    UINT extraFlags = 0) {
    DrawTextW(
        deviceContext, text.c_str(), static_cast<int>(text.size()), &bounds,
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS |
            DT_NOPREFIX | extraFlags);
}

}  // namespace

DetailsPainter::DetailsPainter(
    HDC deviceContext, HWND parent, RECT viewport, int scrollOffset,
    const PaintFonts& fonts, std::vector<TransactionDetailsHitRegion>& hits)
    : deviceContext_(deviceContext),
      parent_(parent),
      viewport_(viewport),
      scrollOffset_(scrollOffset),
      fonts_(fonts),
      hits_(hits) {
    lineHeight_ = WindowScale::size(parent_, 14);
}

int DetailsPainter::scaled(int baseSize) const {
    return WindowScale::size(parent_, baseSize);
}

int DetailsPainter::left() const {
    return viewport_.left + scaled(12) + columnOffset_;
}

int DetailsPainter::width() const {
    if (columnWidth_ > 0) {
        return columnWidth_;
    }
    return std::max(1, static_cast<int>(viewport_.right - viewport_.left) -
                           2 * scaled(12));
}

void DetailsPainter::setContentY(int pixels) {
    contentY_ = std::max(0, pixels);
}

void DetailsPainter::setColumn(int offsetX, int columnWidth) {
    columnOffset_ = std::max(0, offsetX);
    columnWidth_ = std::max(1, columnWidth);
}

void DetailsPainter::resetColumn() {
    columnOffset_ = 0;
    columnWidth_ = 0;
}

int DetailsPainter::lineHeight() const {
    return lineHeight_;
}

int DetailsPainter::contentY() const {
    return contentY_;
}

void DetailsPainter::skip(int pixels) {
    contentY_ += pixels;
}

HDC DetailsPainter::deviceContext() const {
    return deviceContext_;
}

const PaintFonts& DetailsPainter::fonts() const {
    return fonts_;
}

const RECT& DetailsPainter::viewport() const {
    return viewport_;
}

RECT DetailsPainter::reserveBlock(int height) {
    const int top = viewport_.top + contentY_ - scrollOffset_;
    RECT block{left(), top, left() + width(), top + height};
    contentY_ += height;
    return block;
}

void DetailsPainter::sectionTitle(const std::wstring& title) {
    skip(scaled(8));
    const RECT block = reserveBlock(lineHeight_ + scaled(6));
    SelectObject(deviceContext_, fonts_.bold);
    SetTextColor(deviceContext_, RGB(0, 0, 0));
    drawEllipsized(deviceContext_, title, block);
    HPEN pen = CreatePen(PS_SOLID, 1, RGB(160, 160, 160));
    if (pen != nullptr) {
        const HGDIOBJ previous = SelectObject(deviceContext_, pen);
        MoveToEx(deviceContext_, block.left, block.bottom - 1, nullptr);
        LineTo(deviceContext_, block.right, block.bottom - 1);
        SelectObject(deviceContext_, previous);
        DeleteObject(pen);
    }
    skip(scaled(4));
}

void DetailsPainter::textLine(const PaintCell& cell, HFONT font) {
    const RECT block = reserveBlock(lineHeight_);
    SelectObject(
        deviceContext_,
        font != nullptr ? font : (cell.bold ? fonts_.bold : fonts_.regular));
    SetTextColor(deviceContext_, cell.color);
    drawEllipsized(deviceContext_, cell.text, block);
}

void DetailsPainter::wrappedText(
    const std::wstring& text, COLORREF color, int indent,
    std::size_t maxCharacters) {
    std::wstring shown = text;
    if (shown.size() > maxCharacters) {
        shown.resize(maxCharacters);
        shown += L"\n[... tekst skrócony w widoku ...]";
    }
    SelectObject(deviceContext_, fonts_.regular);
    SetTextColor(deviceContext_, color);
    const int textWidth = std::max(1, width() - indent);
    RECT measure{0, 0, textWidth, 0};
    DrawTextW(
        deviceContext_, shown.c_str(), static_cast<int>(shown.size()),
        &measure, DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT);
    const int height = std::max(lineHeight_, static_cast<int>(measure.bottom));
    RECT block = reserveBlock(height);
    block.left += indent;
    DrawTextW(
        deviceContext_, shown.c_str(), static_cast<int>(shown.size()), &block,
        DT_LEFT | DT_TOP | DT_WORDBREAK | DT_NOPREFIX);
}

void DetailsPainter::grid(
    const std::vector<PaintGridItem>& items, int minimumCellWidth) {
    if (items.empty()) {
        return;
    }
    const int cellMinimum = std::max(1, scaled(minimumCellWidth));
    const int columns = std::max(1, width() / cellMinimum);
    const int cellWidth = width() / columns;
    const int cellHeight = 2 * lineHeight_ + scaled(6);
    for (std::size_t index = 0; index < items.size();
         index += static_cast<std::size_t>(columns)) {
        const RECT rowBlock = reserveBlock(cellHeight);
        for (int column = 0; column < columns; ++column) {
            const std::size_t itemIndex =
                index + static_cast<std::size_t>(column);
            if (itemIndex >= items.size()) {
                break;
            }
            const PaintGridItem& item = items[itemIndex];
            RECT labelBounds{
                rowBlock.left + column * cellWidth, rowBlock.top,
                rowBlock.left + (column + 1) * cellWidth - scaled(6),
                rowBlock.top + lineHeight_};
            RECT valueBounds = labelBounds;
            valueBounds.top = labelBounds.bottom;
            valueBounds.bottom = valueBounds.top + lineHeight_;
            SelectObject(deviceContext_, fonts_.small);
            SetTextColor(deviceContext_, RGB(96, 96, 96));
            drawEllipsized(deviceContext_, item.label, labelBounds);
            SelectObject(
                deviceContext_,
                item.value.bold ? fonts_.bold : fonts_.regular);
            SetTextColor(deviceContext_, item.value.color);
            drawEllipsized(deviceContext_, item.value.text, valueBounds);
        }
    }
}

void DetailsPainter::table(
    const std::vector<PaintCell>& headers,
    const std::vector<std::vector<PaintCell>>& rows,
    const std::vector<int>& weights) {
    if (headers.empty() || weights.size() != headers.size()) {
        return;
    }
    const int totalWeight = std::accumulate(weights.begin(), weights.end(), 0);
    if (totalWeight <= 0) {
        return;
    }
    std::vector<int> columnLeft(headers.size() + 1, 0);
    for (std::size_t column = 0; column < headers.size(); ++column) {
        columnLeft[column + 1] =
            columnLeft[column] + width() * weights[column] / totalWeight;
    }
    columnLeft.back() = width();
    const int padding = scaled(3);

    const auto drawRow = [&](const std::vector<PaintCell>& cells,
                             bool header) {
        const RECT block = reserveBlock(lineHeight_ + scaled(2));
        if (header) {
            HBRUSH brush = CreateSolidBrush(RGB(236, 236, 236));
            if (brush != nullptr) {
                FillRect(deviceContext_, &block, brush);
                DeleteObject(brush);
            }
        }
        for (std::size_t column = 0;
             column < headers.size() && column < cells.size(); ++column) {
            RECT cellBounds{
                block.left + columnLeft[column] + padding, block.top,
                block.left + columnLeft[column + 1] - padding, block.bottom};
            SelectObject(
                deviceContext_,
                (header || cells[column].bold) ? fonts_.bold
                                               : fonts_.regular);
            SetTextColor(deviceContext_, cells[column].color);
            drawEllipsized(deviceContext_, cells[column].text, cellBounds);
        }
    };
    drawRow(headers, true);
    for (const std::vector<PaintCell>& row : rows) {
        drawRow(row, false);
    }
}

void DetailsPainter::clickableLine(
    const std::wstring& text, COLORREF color, bool underline,
    const std::string& action, const std::string& payload, int indent) {
    RECT block = reserveBlock(lineHeight_);
    block.left += indent;
    HFONT lineFont = underline ? fonts_.bold : fonts_.regular;
    SelectObject(deviceContext_, lineFont);
    SetTextColor(deviceContext_, color);
    DrawTextW(
        deviceContext_, text.c_str(), static_cast<int>(text.size()), &block,
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS |
            DT_NOPREFIX);
    if (underline) {
        RECT textSize = block;
        DrawTextW(
            deviceContext_, text.c_str(), static_cast<int>(text.size()),
            &textSize,
            DT_LEFT | DT_SINGLELINE | DT_NOPREFIX | DT_CALCRECT);
        HPEN pen = CreatePen(PS_SOLID, 1, color);
        if (pen != nullptr) {
            const HGDIOBJ previous = SelectObject(deviceContext_, pen);
            const int underlineY = block.bottom - 2;
            const int underlineRight = std::min<int>(
                block.right, block.left + (textSize.right - textSize.left));
            MoveToEx(deviceContext_, block.left, underlineY, nullptr);
            LineTo(deviceContext_, underlineRight, underlineY);
            SelectObject(deviceContext_, previous);
            DeleteObject(pen);
        }
    }
    if (block.bottom > viewport_.top && block.top < viewport_.bottom) {
        hits_.push_back({block, action, payload});
    }
}
