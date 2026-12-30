#pragma once

#include <cstdint>
#include <string>

/**
 * Wspólne wysyłanie żądań HTTP do lokalnego API (127.0.0.1:8000). Backend.
 */
namespace LocalApi {

/** Domyślny czas oczekiwania na odpowiedź w milisekundach. */
constexpr unsigned long defaultTimeoutMs = 5000;

/**
 * Wysyła żądanie do lokalnego API i odczytuje odpowiedź.
 * @param method Metoda HTTP (GET, POST, PUT).
 * @param path Ścieżka endpointu.
 * @param body Treść JSON (pusta, gdy jej brak).
 * @param status Otrzymuje kod HTTP odpowiedzi.
 * @param response Otrzymuje treść odpowiedzi.
 * @param error Otrzymuje opis błędu transportu.
 * @param timeoutMs Limit czasu dla każdej fazy żądania.
 * @return true, jeśli odpowiedź została w całości odczytana.
 */
bool sendRequest(
    const wchar_t* method, const std::wstring& path, const std::string& body,
    unsigned long& status, std::string& response, std::string& error,
    unsigned long timeoutMs = defaultTimeoutMs);

} // namespace LocalApi
