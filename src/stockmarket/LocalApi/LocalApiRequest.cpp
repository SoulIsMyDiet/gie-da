#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>

#include "LocalApiRequest.h"

namespace LocalApi {
namespace {

constexpr wchar_t apiHost[] = L"127.0.0.1";
constexpr INTERNET_PORT apiPort = 8000;
constexpr std::size_t maximumResponseBytes = 1024 * 1024;

/**
 * Zamyka uchwyt WinHTTP po wyjściu z zakresu (zapobiega wyciekom uchwytów).
 */
struct HttpHandle {
    HINTERNET value;
    explicit HttpHandle(HINTERNET handle) : value(handle) {}
    ~HttpHandle() {
        if (value != nullptr) {
            WinHttpCloseHandle(value);
        }
    }
    HttpHandle(const HttpHandle&) = delete;
    HttpHandle& operator=(const HttpHandle&) = delete;
};

} // namespace

// Backend
bool sendRequest(
    const wchar_t* method, const std::wstring& path, const std::string& body,
    unsigned long& status, std::string& response, std::string& error,
    unsigned long timeoutMs) {
    HttpHandle session{WinHttpOpen(
        L"gie-da/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY,
        WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0)};
    if (session.value == nullptr) {
        error = "Nie udało się rozpocząć żądania do lokalnego API.";
        return false;
    }
    const int timeout = static_cast<int>(timeoutMs);
    WinHttpSetTimeouts(session.value, timeout, timeout, timeout, timeout);
    HttpHandle connection{
        WinHttpConnect(session.value, apiHost, apiPort, 0)};
    if (connection.value == nullptr) {
        error = "Nie można połączyć się z lokalnym API bazy danych.";
        return false;
    }
    HttpHandle request{WinHttpOpenRequest(
        connection.value, method, path.c_str(), nullptr,
        WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, 0)};
    if (request.value == nullptr) {
        error = "Nie udało się utworzyć żądania do lokalnego API.";
        return false;
    }
    constexpr wchar_t headers[] = L"Content-Type: application/json\r\n";
    if (!WinHttpSendRequest(
            request.value, headers, static_cast<DWORD>(-1L),
            body.empty() ? WINHTTP_NO_REQUEST_DATA
                         : const_cast<char*>(body.data()),
            static_cast<DWORD>(body.size()),
            static_cast<DWORD>(body.size()), 0) ||
        !WinHttpReceiveResponse(request.value, nullptr)) {
        error = "Lokalne API nie odpowiedziało na żądanie.";
        return false;
    }
    DWORD statusCode = 0;
    DWORD statusSize = sizeof(statusCode);
    if (!WinHttpQueryHeaders(
            request.value,
            WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            WINHTTP_HEADER_NAME_BY_INDEX, &statusCode, &statusSize,
            WINHTTP_NO_HEADER_INDEX)) {
        error = "Nie udało się odczytać kodu odpowiedzi lokalnego API.";
        return false;
    }
    status = statusCode;
    response.clear();
    while (true) {
        DWORD available = 0;
        if (!WinHttpQueryDataAvailable(request.value, &available)) {
            error = "Nie udało się odczytać odpowiedzi lokalnego API.";
            return false;
        }
        if (available == 0) {
            return true;
        }
        if (response.size() + available > maximumResponseBytes) {
            error = "Odpowiedź lokalnego API przekroczyła dozwolony rozmiar.";
            return false;
        }
        const std::size_t previousSize = response.size();
        response.resize(previousSize + available);
        DWORD read = 0;
        if (!WinHttpReadData(
                request.value, response.data() + previousSize, available,
                &read)) {
            error = "Nie udało się odczytać odpowiedzi lokalnego API.";
            return false;
        }
        response.resize(previousSize + read);
        if (read == 0) {
            return true;
        }
    }
}

} // namespace LocalApi
