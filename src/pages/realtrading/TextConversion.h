#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <algorithm>
#include <limits>
#include <string>

/**
 * Konwersje tekstu między UTF-8 (API, baza) a Unicode Windows (kontrolki).
 */
namespace TextConversion {

/**
 * Zamienia tekst UTF-8 na Unicode Windows.
 * @param text Tekst wejściowy UTF-8.
 * @return Tekst szerokoznakowy; pusty, gdy wejście jest puste lub uszkodzone.
 */
inline std::wstring utf8ToWide(const std::string& text) {
    if (text.empty() ||
        text.size() > static_cast<std::size_t>(std::numeric_limits<int>::max())) {
        return {};
    }
    const int length = MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (length <= 0) {
        return {};
    }
    std::wstring wide(static_cast<std::size_t>(length), L'\0');
    MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
        wide.data(), length);
    return wide;
}

/**
 * Zamienia tekst Unicode Windows na UTF-8.
 * @param text Tekst wejściowy.
 * @return Tekst UTF-8; pusty, gdy wejście jest puste lub konwersja się nie uda.
 */
inline std::string wideToUtf8(const std::wstring& text) {
    if (text.empty() ||
        text.size() > static_cast<std::size_t>(std::numeric_limits<int>::max())) {
        return {};
    }
    const int length = WideCharToMultiByte(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
        nullptr, 0, nullptr, nullptr);
    if (length <= 0) {
        return {};
    }
    std::string utf8(static_cast<std::size_t>(length), '\0');
    WideCharToMultiByte(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
        utf8.data(), length, nullptr, nullptr);
    return utf8;
}

/**
 * Odczytuje tekst z kontrolki edycji.
 * @param control Uchwyt kontrolki.
 * @return Tekst w UTF-8.
 */
inline std::string readControlText(HWND control) {
    const int length = GetWindowTextLengthW(control);
    if (length <= 0) {
        return {};
    }
    std::wstring text(static_cast<std::size_t>(length) + 1, L'\0');
    const int copied = GetWindowTextW(control, text.data(), length + 1);
    text.resize(static_cast<std::size_t>(std::max(copied, 0)));
    return wideToUtf8(text);
}

} // namespace TextConversion
