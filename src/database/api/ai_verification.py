"""Kieruje sygnały do skonfigurowanych modeli i zapisuje wynik w MySQL."""

# Backend
from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import mysql.connector

from candle_prompt_context import (
    CandlePromptContextBuilder,
)
from strategy_context_registry import (
    StrategyContextError,
    load_strategy_context_registry,
)
from verification_prompt_store import VerificationPromptStore
from signal_potential_calculator import SignalPotentialCalculator
from transaction_start_time import (
    find_insert_minute_utc,
    resolve_signal_close_utc,
    uses_insert_time_anchor,
)
from signal_candle_source import CandleSource
from transaction_tracker import TransactionTracker
from transaction_variant_service import TransactionVariantService

LOGGER = logging.getLogger(__name__)
DIAGNOSTICS_LOGGER = logging.getLogger("ai_verification.diagnostics")
GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "qwen/qwen3.8-27b"
MODEL_DISPLAY_NAME = "Qwen 3.8 27B (Groq)"
GEMINI_GENERATE_CONTENT_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models"
)
OPENROUTER_CHAT_COMPLETIONS_URL = (
    "https://openrouter.ai/api/v1/chat/completions"
)
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_API_VERSION = "2026-10-21"
ANTHROPIC_EFFORT = "medium"
MAX_COMPLETION_TOKENS = 900
DIAGNOSTIC_MAX_TOKENS = 128
MAXIMUM_HISTORY_SIZE = 1000
REQUEST_TIMEOUT_SECONDS = 30
TRANSIENT_HTTP_STATUSES = frozenset({502, 503, 504})
TRANSIENT_RETRY_DELAY_SECONDS = 3
POLL_INTERVAL_SECONDS = 1
STALE_JOB_MINUTES = 10
WARSAW_TIME_ZONE = ZoneInfo("Europe/Warsaw")
MODE_NAMES = ("aggressive", "moderate")
RESPONSE_FIELDS = {
    "transaction",
    "open_price",
    "take_profit",
    "stop_loss",
    "pts",
    "decision",
    "reason_msg",
}


class AIVerificationError(ValueError):
    """Opisuje błąd weryfikacji wraz z bezpieczną kategorią diagnostyczną."""

    def __init__(
        self,
        message: str,
        error_type: str = "processing_error",
        verification_status: str | None = None,
    ) -> None:
        """Zachowuje opis błędu i jego kategorię bez danych uwierzytelniających.

        Args:
            message: Czytelny opis problemu, który można zapisać w logu.
            error_type: Krótka kategoria błędu zapisywana w bazie.
            verification_status: Jawny status próby (np. BLOCKED); gdy brak,
                status wynika z kategorii błędu.
        """
        super().__init__(message)
        self.error_type = error_type
        self.verification_status = verification_status


# Statusy prób weryfikacji zapisywane w ai_verification_attempts.
STATUS_SUCCESS = "SUCCESS"
STATUS_HTTP_ERROR = "HTTP_ERROR"
STATUS_RATE_LIMIT = "RATE_LIMIT"
STATUS_TIMEOUT = "TIMEOUT"
STATUS_CONNECTION_ERROR = "CONNECTION_ERROR"
STATUS_AUTH_ERROR = "AUTH_ERROR"
STATUS_PROVIDER_ERROR = "PROVIDER_ERROR"
STATUS_PARSE_ERROR = "PARSE_ERROR"
STATUS_EMPTY_RESPONSE = "EMPTY_RESPONSE"
STATUS_BLOCKED = "BLOCKED"
STATUS_DB_ERROR = "DB_ERROR"

_STATUS_BY_ERROR_TYPE = {
    "rate_limit": STATUS_RATE_LIMIT,
    "authentication_error": STATUS_AUTH_ERROR,
    "timeout": STATUS_TIMEOUT,
    "connection_error": STATUS_CONNECTION_ERROR,
    "parse_error": STATUS_PARSE_ERROR,
    "invalid_response": STATUS_PARSE_ERROR,
    "database_error": STATUS_DB_ERROR,
}


def resolve_verification_status(error: BaseException) -> str:
    """Zamienia wyjątek na jednoznaczny status próby weryfikacji.

    Args:
        error: Wyjątek zgłoszony podczas żądania, parsowania lub zapisu.

    Returns:
        Jedną ze stałych STATUS_*; nigdy nie zwraca SUCCESS.
    """
    if isinstance(error, mysql.connector.Error):
        return STATUS_DB_ERROR
    if isinstance(error, AIVerificationError):
        if error.verification_status:
            return error.verification_status
        return _STATUS_BY_ERROR_TYPE.get(
            error.error_type, STATUS_PROVIDER_ERROR
        )
    return STATUS_PARSE_ERROR


@dataclass
class ProviderRequestDiagnostics:
    """Przechowuje bezpieczne metadane ostatniego żądania do dostawcy AI."""

    provider_name: str
    model_id: str
    endpoint: str
    started_at_utc: str
    completed_at_utc: str | None = None
    elapsed_ms: float | None = None
    http_status: int | None = None
    response_body: str | None = None
    http_error_body: str | None = None
    response_json: Any = None
    parse_error: str | None = None
    rejection_reason: str | None = None


def _last_http_status(client: Any) -> int | None:
    """Zwraca kod HTTP ostatniego żądania klienta albo None, gdy go brak."""
    diagnostics = getattr(client, "last_request_diagnostics", None)
    status = getattr(diagnostics, "http_status", None)
    return status if isinstance(status, int) else None


def _safe_endpoint(endpoint: str) -> str:
    """Usuwa parametry URL, które mogłyby zawierać klucze lub tokeny."""
    parsed_url = urlsplit(endpoint)
    if not parsed_url.scheme or not parsed_url.netloc:
        return endpoint
    return parsed_url._replace(query="", fragment="").geturl()


def _redact_secret(value: str, secret: str) -> str:
    """Zastępuje wystąpienia klucza API w treści diagnostycznej."""
    return value.replace(secret, "[REDACTED]") if secret else value


def _finish_provider_diagnostics(
    diagnostics: ProviderRequestDiagnostics,
    started_at: float,
) -> None:
    """Uzupełnia czas zakończenia i czas trwania żądania."""
    diagnostics.completed_at_utc = datetime.now(timezone.utc).isoformat()
    diagnostics.elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)


def _record_provider_rejection(
    diagnostics: ProviderRequestDiagnostics,
    reason: str,
    error_type: str = "invalid_response",
    verification_status: str | None = None,
) -> AIVerificationError:
    """Zapisuje przyczynę odrzucenia odpowiedzi i zwraca błąd domenowy."""
    diagnostics.rejection_reason = reason
    DIAGNOSTICS_LOGGER.error(
        "Odpowiedź dostawcy AI uznana za nieprawidłową: "
        "provider=%s model=%s reason=%s.",
        diagnostics.provider_name,
        diagnostics.model_id,
        reason,
    )
    return AIVerificationError(reason, error_type, verification_status)


class _ProviderDiagnosticsMixin:
    """Dodaje wspólną obsługę HTTP i diagnostykę do klientów modeli."""

    display_name: str
    model_id: str
    _api_key: str
    _opener: Callable[..., Any]
    last_request_diagnostics: ProviderRequestDiagnostics | None

    def _send_request(
        self,
        request: urllib.request.Request,
        endpoint: str,
    ) -> tuple[str, ProviderRequestDiagnostics]:
        """Wysyła HTTP i zapisuje czas, status oraz pełną treść odpowiedzi."""
        safe_endpoint = _safe_endpoint(endpoint)
        started = time.perf_counter()
        diagnostics = ProviderRequestDiagnostics(
            provider_name=self.display_name,
            model_id=self.model_id,
            endpoint=safe_endpoint,
            started_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        self.last_request_diagnostics = diagnostics

        try:
            with self._opener(
                request,
                timeout=getattr(
                    self, "request_timeout_seconds", REQUEST_TIMEOUT_SECONDS
                ),
            ) as response:
                status = getattr(response, "status", None)
                if not isinstance(status, int):
                    status = response.getcode()
                diagnostics.http_status = (
                    status if isinstance(status, int) else None
                )
                response_body = response.read().decode(
                    "utf-8", errors="replace"
                )
        except urllib.error.HTTPError as error:
            diagnostics.http_status = error.code
            try:
                try:
                    response_body = (
                        error.fp.read().decode("utf-8", errors="replace")
                        if error.fp is not None
                        else ""
                    )
                except (OSError, ValueError) as body_error:
                    diagnostics.parse_error = (
                        "Nie można odczytać treści błędu HTTP: "
                        f"{body_error}"
                    )
                    response_body = (
                        f"<Nie można odczytać treści błędu HTTP: {body_error}>"
                    )
            finally:
                error.close()
            response_body = _redact_secret(response_body, self._api_key)
            diagnostics.http_error_body = response_body
            diagnostics.response_body = response_body
            diagnostics.rejection_reason = f"HTTP {error.code}"
            try:
                error_response_json = json.loads(response_body)
            except json.JSONDecodeError as parse_error:
                if diagnostics.parse_error is None:
                    diagnostics.parse_error = (
                        "Treść błędu HTTP nie jest dokumentem JSON: "
                        f"{parse_error.msg}"
                    )
            else:
                diagnostics.response_json = error_response_json
                DIAGNOSTICS_LOGGER.debug(
                    "Pełna odpowiedź błędu HTTP w JSON: provider=%s "
                    "model=%s status=%s response_json=%s.",
                    diagnostics.provider_name,
                    diagnostics.model_id,
                    diagnostics.http_status,
                    json.dumps(error_response_json, ensure_ascii=False),
                )
            _finish_provider_diagnostics(diagnostics, started)
            DIAGNOSTICS_LOGGER.error(
                "Błąd HTTP dostawcy AI: provider=%s model=%s endpoint=%s "
                "started_at_utc=%s completed_at_utc=%s elapsed_ms=%s "
                "http_status=%s error_body=%s.",
                diagnostics.provider_name,
                diagnostics.model_id,
                diagnostics.endpoint,
                diagnostics.started_at_utc,
                diagnostics.completed_at_utc,
                diagnostics.elapsed_ms,
                diagnostics.http_status,
                response_body,
            )
            raise _http_api_error(
                getattr(self, "provider_error_name", self.display_name),
                error,
            ) from error
        except urllib.error.URLError as error:
            _finish_provider_diagnostics(diagnostics, started)
            diagnostics.rejection_reason = _redact_secret(
                str(error.reason), self._api_key
            )
            DIAGNOSTICS_LOGGER.error(
                "Błąd połączenia dostawcy AI: provider=%s model=%s "
                "endpoint=%s started_at_utc=%s completed_at_utc=%s "
                "elapsed_ms=%s reason=%s.",
                diagnostics.provider_name,
                diagnostics.model_id,
                diagnostics.endpoint,
                diagnostics.started_at_utc,
                diagnostics.completed_at_utc,
                diagnostics.elapsed_ms,
                diagnostics.rejection_reason,
            )
            if isinstance(error.reason, (TimeoutError, socket.timeout)):
                raise AIVerificationError(
                    f"Przekroczono czas oczekiwania na {self.display_name}.",
                    "timeout",
                ) from error
            safe_error = urllib.error.URLError(
                diagnostics.rejection_reason
            )
            raise _url_api_error(self.display_name, safe_error) from error
        except (TimeoutError, socket.timeout) as error:
            _finish_provider_diagnostics(diagnostics, started)
            diagnostics.rejection_reason = "timeout"
            DIAGNOSTICS_LOGGER.error(
                "Przekroczono czas dostawcy AI: provider=%s model=%s "
                "endpoint=%s started_at_utc=%s completed_at_utc=%s "
                "elapsed_ms=%s.",
                diagnostics.provider_name,
                diagnostics.model_id,
                diagnostics.endpoint,
                diagnostics.started_at_utc,
                diagnostics.completed_at_utc,
                diagnostics.elapsed_ms,
            )
            raise AIVerificationError(
                f"Przekroczono czas oczekiwania na {self.display_name}.",
                "timeout",
            ) from error
        except OSError as error:
            _finish_provider_diagnostics(diagnostics, started)
            diagnostics.rejection_reason = _redact_secret(
                str(error), self._api_key
            )
            DIAGNOSTICS_LOGGER.error(
                "Błąd sieci dostawcy AI: provider=%s model=%s "
                "endpoint=%s started_at_utc=%s completed_at_utc=%s "
                "elapsed_ms=%s reason=%s.",
                diagnostics.provider_name,
                diagnostics.model_id,
                diagnostics.endpoint,
                diagnostics.started_at_utc,
                diagnostics.completed_at_utc,
                diagnostics.elapsed_ms,
                diagnostics.rejection_reason,
            )
            raise AIVerificationError(
                f"Błąd połączenia z {self.display_name}: "
                f"{diagnostics.rejection_reason}",
                "connection_error",
            ) from error

        _finish_provider_diagnostics(diagnostics, started)
        response_body = _redact_secret(response_body, self._api_key)
        diagnostics.response_body = response_body
        DIAGNOSTICS_LOGGER.info(
            "Odpowiedź HTTP dostawcy AI: provider=%s model=%s "
            "endpoint=%s started_at_utc=%s completed_at_utc=%s "
            "elapsed_ms=%s http_status=%s.",
            diagnostics.provider_name,
            diagnostics.model_id,
            diagnostics.endpoint,
            diagnostics.started_at_utc,
            diagnostics.completed_at_utc,
            diagnostics.elapsed_ms,
            diagnostics.http_status,
        )
        return response_body, diagnostics

    def _decode_provider_json(
        self,
        response_body: str,
        diagnostics: ProviderRequestDiagnostics,
    ) -> dict[str, Any]:
        """Dekoduje odpowiedź JSON i zapisuje ją wraz z błędami składni."""
        try:
            provider_response = json.loads(response_body)
        except json.JSONDecodeError as error:
            diagnostics.parse_error = (
                f"{error.msg} (linia {error.lineno}, kolumna {error.colno})"
            )
            diagnostics.rejection_reason = (
                "Odpowiedź HTTP nie zawiera poprawnego dokumentu JSON."
            )
            DIAGNOSTICS_LOGGER.error(
                "Nie można sparsować JSON dostawcy AI: provider=%s model=%s "
                "status=%s parse_error=%s response_body=%s.",
                diagnostics.provider_name,
                diagnostics.model_id,
                diagnostics.http_status,
                diagnostics.parse_error,
                response_body,
            )
            raise AIVerificationError(
                diagnostics.rejection_reason, "invalid_response"
            ) from error
        diagnostics.response_json = provider_response
        DIAGNOSTICS_LOGGER.debug(
            "Pełna odpowiedź JSON dostawcy AI: provider=%s model=%s "
            "status=%s response_json=%s.",
            diagnostics.provider_name,
            diagnostics.model_id,
            diagnostics.http_status,
            json.dumps(provider_response, ensure_ascii=False),
        )
        if not isinstance(provider_response, dict):
            raise _record_provider_rejection(
                diagnostics,
                "Odpowiedź HTTP dostawcy nie jest obiektem JSON.",
            )
        return provider_response


def _http_api_error(
    provider_name: str, error: urllib.error.HTTPError
) -> AIVerificationError:
    """Mapuje status HTTP na kategorię błędu bez ujawniania sekretów."""
    if error.code == 429:
        error_type = "rate_limit"
        description = "przekroczył limit żądań"
    elif error.code in {401, 403}:
        error_type = "authentication_error"
        description = "odrzucił autoryzację"
    else:
        error_type = "provider_error"
        description = "zwrócił błąd"
    return AIVerificationError(
        f"{provider_name} {description} (HTTP {error.code}).",
        error_type,
        STATUS_HTTP_ERROR if error_type == "provider_error" else None,
    )


def _url_api_error(
    provider_name: str, error: urllib.error.URLError
) -> AIVerificationError:
    """Rozpoznaje timeout wśród błędów połączenia urllib."""
    if isinstance(error.reason, (TimeoutError, socket.timeout)):
        return AIVerificationError(
            f"Przekroczono czas oczekiwania na {provider_name}.", "timeout"
        )
    return AIVerificationError(
        f"Nie udało się połączyć z {provider_name}: {error.reason}.",
        "connection_error",
    )


PRODUCTION_SYSTEM_PROMPT = (
    "Zwróć wyłącznie poprawny obiekt JSON z polami aggressive i moderate. "
    "Każdy wariant musi zawierać dokładnie pola wymagane przez prompt."
)
DIAGNOSTIC_SYSTEM_PROMPT = (
    'Zwróć wyłącznie ten poprawny obiekt JSON: {"ok": true}. '
    "Nie dodawaj tekstu ani formatowania Markdown."
)
DIAGNOSTIC_USER_PROMPT = (
    'Zwróć dokładnie obiekt JSON {"ok": true}. To jest test połączenia.'
)


def _extract_openai_compatible_content(
    provider_response: dict[str, Any],
    diagnostics: ProviderRequestDiagnostics,
) -> str:
    """Wyciąga tekst z Chat Completions i rozpoznaje powody jego braku."""
    provider_error = provider_response.get("error")
    if provider_error:
        raise _record_provider_rejection(
            diagnostics,
            f"Dostawca zwrócił błąd w treści HTTP 2xx: {provider_error}.",
            "provider_error",
        )
    choices = provider_response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise _record_provider_rejection(
            diagnostics,
            "Odpowiedź nie zawiera żadnego elementu choices.",
            verification_status=STATUS_EMPTY_RESPONSE,
        )
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        raise _record_provider_rejection(
            diagnostics,
            "Pierwszy element choices ma niezgodny format.",
        )
    finish_reason = first_choice.get("finish_reason")
    message = first_choice.get("message")
    if not isinstance(message, dict):
        raise _record_provider_rejection(
            diagnostics,
            f"Brak obiektu message (finish_reason={finish_reason!r}).",
        )

    if message.get("refusal"):
        diagnostics.rejection_reason = (
            "Odpowiedź zawiera metadane odmowy dostawcy."
        )
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content.strip()
    if content is not None and not isinstance(content, str):
        raise _record_provider_rejection(
            diagnostics,
            "Pole message.content nie jest tekstem; odpowiedź ma "
            "nieobsługiwany format.",
        )

    if message.get("refusal"):
        reason = "Odpowiedź zawiera odmowę i nie zawiera tekstu decyzji."
    elif message.get("reasoning"):
        if finish_reason in {"length", "max_tokens"}:
            reason = (
                "Generowanie zakończono limitem tokenów; odpowiedź zawiera "
                "wyłącznie reasoning i nie zawiera tekstu decyzji "
                "w message.content."
            )
        else:
            reason = (
                "Odpowiedź zawiera wyłącznie reasoning; brak tekstu decyzji "
                "w message.content."
            )
    elif message.get("tool_calls"):
        reason = (
            "Odpowiedź zawiera wyłącznie tool_calls; aplikacja nie wykonuje "
            "wywołań narzędzi."
        )
    elif finish_reason in {"length", "max_tokens"}:
        reason = (
            "Generowanie zakończono limitem tokenów przed uzyskaniem treści."
        )
    elif finish_reason in {"content_filter", "safety"}:
        reason = (
            f"Dostawca zablokował odpowiedź (finish_reason={finish_reason})."
        )
    else:
        reason = (
            "Odpowiedź nie zawiera tekstu w message.content "
            f"(finish_reason={finish_reason!r})."
        )
    is_blocked = bool(message.get("refusal")) or finish_reason in {
        "content_filter",
        "safety",
    }
    raise _record_provider_rejection(
        diagnostics,
        reason,
        verification_status=(
            STATUS_BLOCKED if is_blocked else STATUS_EMPTY_RESPONSE
        ),
    )


def _extract_gemini_content(
    provider_response: dict[str, Any],
    diagnostics: ProviderRequestDiagnostics,
) -> str:
    """Wyciąga tekst kandydata Gemini i opisuje blokadę lub niepełną odpowiedź."""
    provider_error = provider_response.get("error")
    if provider_error:
        raise _record_provider_rejection(
            diagnostics,
            f"Gemini zwróciło błąd w treści HTTP 2xx: {provider_error}.",
            "provider_error",
        )

    prompt_feedback = provider_response.get("promptFeedback")
    block_reason = (
        prompt_feedback.get("blockReason")
        if isinstance(prompt_feedback, dict)
        else None
    )
    candidates = provider_response.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        if block_reason:
            reason = (
                "Gemini zablokowało prompt "
                f"(promptFeedback.blockReason={block_reason})."
            )
        else:
            reason = "Gemini nie zwróciło żadnego kandydata."
        raise _record_provider_rejection(
            diagnostics,
            reason,
            verification_status=(
                STATUS_BLOCKED if block_reason else STATUS_EMPTY_RESPONSE
            ),
        )

    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise _record_provider_rejection(
            diagnostics,
            "Pierwszy element candidates Gemini ma niezgodny format.",
        )
    finish_reason = candidate.get("finishReason")
    if block_reason:
        raise _record_provider_rejection(
            diagnostics,
            "Gemini zablokowało prompt "
            f"(promptFeedback.blockReason={block_reason}).",
            verification_status=STATUS_BLOCKED,
        )
    if finish_reason in {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
    }:
        raise _record_provider_rejection(
            diagnostics,
            f"Gemini zablokowało odpowiedź (finishReason={finish_reason}).",
            verification_status=STATUS_BLOCKED,
        )
    content = candidate.get("content")
    if not isinstance(content, dict):
        raise _record_provider_rejection(
            diagnostics,
            "Kandydat Gemini nie zawiera obiektu content "
            f"(finishReason={finish_reason!r}).",
        )
    parts = content.get("parts")
    if parts is None and finish_reason in {"MAX_TOKENS", "STOP"}:
        # Gemini pomija "parts", gdy limit tokenów zużyło samo myślenie.
        raise _record_provider_rejection(
            diagnostics,
            f"Gemini nie zwróciło tekstu (finishReason={finish_reason}).",
            verification_status=STATUS_EMPTY_RESPONSE,
        )
    if not isinstance(parts, list):
        raise _record_provider_rejection(
            diagnostics,
            "Pole candidates[0].content.parts nie jest listą.",
        )

    text_parts: list[str] = []
    thought_text_parts: list[str] = []
    has_function_call = False
    for part in parts:
        if not isinstance(part, dict):
            continue
        text = part.get("text")
        if isinstance(text, str) and text.strip():
            if part.get("thought") is True:
                thought_text_parts.append(text)
            else:
                text_parts.append(text)
        if part.get("functionCall"):
            has_function_call = True
    text = "".join(text_parts).strip()
    if text:
        return text

    if thought_text_parts:
        reason = "Gemini zwróciło wyłącznie reasoning, bez tekstu odpowiedzi."
    elif has_function_call:
        reason = (
            "Gemini zwróciło wyłącznie functionCall; aplikacja nie wykonuje "
            "wywołań narzędzi."
        )
    elif finish_reason in {"MAX_TOKENS", "MAX_OUTPUT_TOKENS"}:
        reason = (
            "Gemini zakończyło generowanie na limicie tokenów "
            "przed utworzeniem tekstu odpowiedzi."
        )
    else:
        reason = (
            "Kandydat Gemini nie zawiera tekstu odpowiedzi "
            f"(finishReason={finish_reason!r})."
        )
    raise _record_provider_rejection(
        diagnostics, reason, verification_status=STATUS_EMPTY_RESPONSE
    )


class GroqChatClient(_ProviderDiagnosticsMixin):
    """Wysyła pojedyncze żądanie czatu do zgodnego z OpenAI API Groq."""

    display_name = MODEL_DISPLAY_NAME
    provider_error_name = "Groq"
    model_id = GROQ_MODEL
    last_request_diagnostics: ProviderRequestDiagnostics | None = None

    def __init__(
        self,
        api_key: str | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        """Pobiera klucz API albo przyjmuje go jawnie w testach.

        Args:
            api_key: Klucz Groq; domyślnie odczytywany ze zmiennej GROK_API_KEY.
            opener: Funkcja otwierająca żądanie HTTP.
        """
        self._api_key = (
            os.environ.get("GROK_API_KEY", "").strip()
            if api_key is None
            else api_key.strip()
        )
        self._opener = opener
        self._endpoint = GROQ_CHAT_COMPLETIONS_URL

    def complete(self, prompt: str, *, diagnostic: bool = False) -> str:
        """Wysyła prompt i zwraca tekst odpowiedzi modelu.

        Args:
            prompt: Treść wysyłana do modelu.
            diagnostic: Używa krótkich instrukcji testowych zamiast promptu
                produkcyjnego.

        Returns:
            Treść odpowiedzi wygenerowanej przez model.

        Raises:
            AIVerificationError: Gdy brakuje klucza, API odpowie błędem
                albo zwróci nieoczekiwany format.
        """
        if not self._api_key:
            raise AIVerificationError(
                "Brak klucza API Groq w zmiennej GROK_API_KEY.",
                "configuration_error",
            )
        request_payload: dict[str, Any] = {
            "model": GROQ_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        DIAGNOSTIC_SYSTEM_PROMPT
                        if diagnostic
                        else PRODUCTION_SYSTEM_PROMPT
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": (
                DIAGNOSTIC_MAX_TOKENS
                if diagnostic
                else MAX_COMPLETION_TOKENS
            ),
        }
        request_body = json.dumps(
            request_payload,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self._endpoint,
            data=request_body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "User-Agent": "gie-da/1.0",
            },
            method="POST",
        )
        response_body, diagnostics = self._send_request(request, self._endpoint)
        provider_response = self._decode_provider_json(
            response_body, diagnostics
        )
        return _extract_openai_compatible_content(
            provider_response, diagnostics
        )


class GeminiGenerateContentClient(_ProviderDiagnosticsMixin):
    """Wysyła prompt do Gemini przez natywne GenerateContent API."""

    last_request_diagnostics: ProviderRequestDiagnostics | None = None

    def __init__(
        self,
        *,
        model: str,
        display_name: str,
        api_key_env: str,
        api_key: str | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
        max_output_tokens: int = MAX_COMPLETION_TOKENS,
        request_timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        """Przygotowuje klienta Gemini bez wysyłania żądania.

        Args:
            model: Identyfikator modelu Gemini.
            display_name: Czytelna nazwa dostawcy i modelu.
            api_key_env: Nazwa zmiennej środowiskowej z kluczem API.
            api_key: Opcjonalny klucz podawany w testach.
            opener: Funkcja otwierająca żądanie HTTP.
            max_output_tokens: Limit tokenów odpowiedzi; w Gemini obejmuje
                też tokeny "myślenia", więc musi być wyraźnie większy
                niż sama odpowiedź JSON.
            request_timeout_seconds: Maksymalny czas oczekiwania na odpowiedź.
        """
        self.model_id = model
        self.max_output_tokens = max_output_tokens
        self.request_timeout_seconds = request_timeout_seconds
        self.display_name = display_name
        self._api_key_env = api_key_env
        self._api_key = (
            os.environ.get(api_key_env, "").strip()
            if api_key is None
            else api_key.strip()
        )
        self._opener = opener
        self._endpoint = (
            f"{GEMINI_GENERATE_CONTENT_URL}/"
            f"{quote(self.model_id, safe='')}:generateContent"
        )

    def complete(self, prompt: str, *, diagnostic: bool = False) -> str:
        """Wysyła systemowy i użytkownika prompt do Gemini.

        Args:
            prompt: Treść wysyłana do modelu.
            diagnostic: Używa krótkich instrukcji testowych zamiast promptu
                produkcyjnego.

        Returns:
            Tekst wygenerowany przez model.

        Raises:
            AIVerificationError: Gdy klucz, połączenie lub odpowiedź są błędne.
        """
        if not self._api_key:
            raise AIVerificationError(
                f"Brak klucza API w zmiennej {self._api_key_env}.",
                "configuration_error",
            )
        system_prompt = (
            DIAGNOSTIC_SYSTEM_PROMPT
            if diagnostic
            else PRODUCTION_SYSTEM_PROMPT
        )
        generation_config: dict[str, Any] = {
            "maxOutputTokens": (
                DIAGNOSTIC_MAX_TOKENS
                if diagnostic
                else self.max_output_tokens
            ),
            "responseMimeType": "application/json",
        }
        if diagnostic:
            generation_config["thinkingConfig"] = {"thinkingLevel": "low"}

        body = json.dumps(
            {
                "systemInstruction": {
                    "parts": [{"text": system_prompt}]
                },
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": generation_config,
            },
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self._endpoint,
            data=body,
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
                "User-Agent": "gie-da/1.0",
            },
            method="POST",
        )
        response_body, diagnostics = self._send_request(
            request, self._endpoint
        )
        provider_response = self._decode_provider_json(
            response_body, diagnostics
        )
        return _extract_gemini_content(provider_response, diagnostics)


class OpenAICompatibleChatClient(_ProviderDiagnosticsMixin):
    """Wysyła żądanie do wybranego API obsługującego format OpenAI Chat."""

    last_request_diagnostics: ProviderRequestDiagnostics | None = None

    def __init__(
        self,
        *,
        chat_completions_url: str,
        model: str,
        display_name: str,
        api_key_env: str,
        api_key: str | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
        max_output_tokens: int = MAX_COMPLETION_TOKENS,
        request_timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
        request_options: dict[str, Any] | None = None,
    ) -> None:
        """Przygotowuje klienta bez wysyłania żądania do dostawcy.

        Args:
            chat_completions_url: Pełny adres endpointu Chat Completions.
            model: Identyfikator modelu wymagany przez dostawcę.
            display_name: Nazwa zapisywana w odpowiedzi modelu i bazie.
            api_key_env: Nazwa zmiennej środowiskowej z kluczem API.
            api_key: Opcjonalny klucz podany bezpośrednio, głównie w testach.
            opener: Funkcja otwierająca żądanie HTTP.
            max_output_tokens: Limit tokenów; w modelach z reasoningiem
                obejmuje też ukryte rozumowanie.
            request_timeout_seconds: Maksymalny czas oczekiwania na odpowiedź.
            request_options: Dodatkowe pola żądania specyficzne dla dostawcy
                (np. ograniczenie reasoningu).
        """
        self.max_output_tokens = max_output_tokens
        self.request_timeout_seconds = request_timeout_seconds
        self._request_options = dict(request_options or {})
        try:
            parsed_url = urlsplit(chat_completions_url)
        except ValueError as error:
            raise AIVerificationError(
                "Adres dodatkowego dostawcy nie jest prawidłowym URL-em."
            ) from error
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise AIVerificationError(
                "Adres dodatkowego dostawcy musi być adresem HTTP lub HTTPS."
            )
        self._chat_completions_url = chat_completions_url
        self._model = model
        self.model_id = model
        self.display_name = display_name
        self._api_key_env = api_key_env
        self._api_key = (
            os.environ.get(api_key_env, "").strip()
            if api_key is None
            else api_key.strip()
        )
        self._opener = opener
        self._endpoint = self._chat_completions_url

    def complete(self, prompt: str, *, diagnostic: bool = False) -> str:
        """Wysyła prompt do dodatkowego modelu i zwraca jego odpowiedź.

        Args:
            prompt: Treść wysyłana do modelu.
            diagnostic: Używa krótkich instrukcji testowych zamiast promptu
                produkcyjnego.

        Returns:
            Treść odpowiedzi wygenerowanej przez model.

        Raises:
            AIVerificationError: Gdy brakuje klucza, API odpowie błędem
                albo zwróci nieoczekiwany format.
        """
        if not self._api_key:
            raise AIVerificationError(
                f"Brak klucza API w zmiennej {self._api_key_env}.",
                "configuration_error",
            )
        request_payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        DIAGNOSTIC_SYSTEM_PROMPT
                        if diagnostic
                        else PRODUCTION_SYSTEM_PROMPT
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": (
                DIAGNOSTIC_MAX_TOKENS
                if diagnostic
                else self.max_output_tokens
            ),
            **self._request_options,
        }
        request_body = json.dumps(
            request_payload,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self._endpoint,
            data=request_body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "User-Agent": "gie-da/1.0",
            },
            method="POST",
        )
        response_body, diagnostics = self._send_request(request, self._endpoint)
        provider_response = self._decode_provider_json(
            response_body, diagnostics
        )
        return _extract_openai_compatible_content(
            provider_response, diagnostics
        )


class AnthropicMessagesClient(_ProviderDiagnosticsMixin):
    """Wysyła żądanie do natywnego interfejsu Messages API Anthropic."""

    last_request_diagnostics: ProviderRequestDiagnostics | None = None

    def __init__(
        self,
        *,
        model: str,
        display_name: str,
        api_key_env: str,
        api_key: str | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        """Przygotowuje klienta Claude bez wysyłania żądania.

        Args:
            model: Identyfikator modelu Anthropic.
            display_name: Nazwa zapisywana w kolumnie ai_decisions.ai_name.
            api_key_env: Nazwa zmiennej środowiskowej z kluczem Anthropic.
            api_key: Opcjonalny klucz podany bezpośrednio, głównie w testach.
            opener: Funkcja otwierająca żądanie HTTP.
        """
        self._model = model
        self.model_id = model
        self.display_name = display_name
        self._api_key_env = api_key_env
        self._api_key = (
            os.environ.get(api_key_env, "").strip()
            if api_key is None
            else api_key.strip()
        )
        self._opener = opener
        self._endpoint = ANTHROPIC_MESSAGES_URL

    def complete(self, prompt: str, *, diagnostic: bool = False) -> str:
        """Wysyła prompt do Claude i zwraca tekst odpowiedzi.

        Args:
            prompt: Treść wysyłana do modelu.
            diagnostic: Używa krótkich instrukcji testowych zamiast promptu
                produkcyjnego.

        Returns:
            Połączoną treść bloków tekstowych z odpowiedzi Anthropic.

        Raises:
            AIVerificationError: Gdy brakuje klucza, API odpowie błędem
                albo zwróci nieoczekiwany format.
        """
        if not self._api_key:
            raise AIVerificationError(
                f"Brak klucza API w zmiennej {self._api_key_env}.",
                "configuration_error",
            )
        request_body = json.dumps(
            {
                "model": self._model,
                "max_tokens": (
                    DIAGNOSTIC_MAX_TOKENS
                    if diagnostic
                    else MAX_COMPLETION_TOKENS
                ),
                "system": (
                    DIAGNOSTIC_SYSTEM_PROMPT
                    if diagnostic
                    else PRODUCTION_SYSTEM_PROMPT
                ),
                "messages": [{"role": "user", "content": prompt}],
                "output_config": {"effort": ANTHROPIC_EFFORT},
            },
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self._endpoint,
            data=request_body,
            headers={
                "x-api-key": self._api_key,
                "anthropic-version": ANTHROPIC_API_VERSION,
                "Content-Type": "application/json",
                "User-Agent": "gie-da/1.0",
            },
            method="POST",
        )
        response_body, diagnostics = self._send_request(request, self._endpoint)

        provider_response = self._decode_provider_json(
            response_body, diagnostics
        )
        provider_error = provider_response.get("error")
        if provider_error:
            raise _record_provider_rejection(
                diagnostics,
                f"Anthropic zwrócił błąd w treści HTTP 2xx: {provider_error}.",
                "provider_error",
            )
        content_blocks = provider_response.get("content")
        if not isinstance(content_blocks, list):
            raise _record_provider_rejection(
                diagnostics,
                "Anthropic nie zwrócił listy bloków content.",
            )
        content = "".join(
            block["text"]
            for block in content_blocks
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        )
        if not content.strip():
            stop_reason = provider_response.get("stop_reason")
            raise AIVerificationError(
                "Anthropic nie zwrócił bloku tekstowego "
                f"(stop_reason={stop_reason!r}).",
                "invalid_response",
                STATUS_EMPTY_RESPONSE,
            )
        return content.strip()


@dataclass(frozen=True)
class VerifierProviderSettings:
    """Przechowuje bezpieczne, niebędące sekretami ustawienia dostawcy."""

    provider_type: str
    display_name: str
    model: str | None = None
    chat_completions_url: str | None = None
    api_key_env: str | None = None
    account_id: str | None = None
    max_output_tokens: int = MAX_COMPLETION_TOKENS
    request_timeout_seconds: float = REQUEST_TIMEOUT_SECONDS
    request_options: dict[str, Any] | None = None


@dataclass(frozen=True)
class VerifierResult:
    """Przechowuje wynik jednego modelu dla pojedynczego sygnału."""

    provider_id: str
    ai_name: str
    response: dict[str, Any]
    response_text: str
    model_id: str | None = None
    attempt_id: int | None = None
    prompt_id: int | None = None
    prompt_version_id: int | None = None
    full_prompt: str | None = None


class _PromptContextCache:
    """Leniwie pobiera kontekst algorytmu i historię świec dokładnie raz.

    Różni dostawcy mogą mieć różne wersje promptu, ale kontekst sygnału jest
    wspólny, więc nie wykonujemy zbędnych zapytań do bazy.
    """

    def __init__(
        self,
        worker: Any,
        algorithm_name: str,
        product: str,
        signal_close_utc: datetime,
        candle_source: CandleSource = CandleSource.IBKR,
    ) -> None:
        """Zapamiętuje dane potrzebne do wyliczenia kontekstu.

        Args:
            worker: Worker udostępniający repozytorium i rejestr kontekstów.
            algorithm_name: Nazwa algorytmu generującego sygnał.
            product: Symbol instrumentu.
            signal_close_utc: Czas zamknięcia świecy sygnałowej (UTC).
            candle_source: Broker świec, na których powstał sygnał.
        """
        self._candle_source = candle_source
        self._worker = worker
        self._algorithm_name = algorithm_name
        self._product = product
        self._signal_close_utc = signal_close_utc
        self._algorithm_value: str | None = None
        self._candle_value: str | None = None

    def algorithm_context(self, template: str) -> str:
        """Zwraca kontekst algorytmu, jeśli szablon go używa.

        Raises:
            StrategyContextError: Gdy algorytm nie ma kontekstu.
        """
        if "<kontekst_algorytmu>" not in template:
            return ""
        if self._algorithm_value is None:
            worker = self._worker
            if worker._strategy_contexts is None:
                worker._strategy_contexts = load_strategy_context_registry(
                    worker._api_directory
                )
            try:
                self._algorithm_value = worker._strategy_contexts[
                    self._algorithm_name
                ]
            except KeyError as error:
                raise StrategyContextError(
                    f"Brak kontekstu dla algorytmu {self._algorithm_name!r}."
                ) from error
        return self._algorithm_value

    def candle_context(self, template: str) -> str:
        """Zwraca historię świec w JSON, jeśli szablon jej używa."""
        if "<historia_świec>" not in template:
            return ""
        if self._candle_value is None:
            history = self._worker._repository.fetch_prompt_candle_history(
                self._product,
                MAXIMUM_HISTORY_SIZE,
                self._signal_close_utc,
                source=self._candle_source,
            )
            self._candle_value = CandlePromptContextBuilder.build_json(
                self._product, history
            )
        return self._candle_value

def load_verifier_routing_config(
    config_path: Path | None = None,
) -> tuple[
    str,
    dict[str, VerifierProviderSettings],
    dict[str, tuple[str, ...]],
    tuple[str, ...],
]:
    """Wczytuje dostawców i przypisania instrumentów do modeli.

    Args:
        config_path: Opcjonalna ścieżka pliku JSON; domyślnie plik obok modułu.

    Returns:
        Domyślny dostawca, definicje dostawców i przypisania instrumentów.

    Raises:
        AIVerificationError: Gdy plik lub jego konfiguracja są nieprawidłowe.
    """
    path = config_path or Path(__file__).with_name(
        "ai_verification_config.json"
    )
    try:
        configuration = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise AIVerificationError(
            f"Nie można wczytać konfiguracji weryfikatora {path}: {error}"
        ) from error
    if not isinstance(configuration, dict) or set(configuration) != {
        "default_provider",
        "instrument_routes",
        "providers",
        "round_robin_providers",
    }:
        raise AIVerificationError(
            "Konfiguracja weryfikatora musi zawierać dokładnie "
            "default_provider, instrument_routes, providers "
            "i round_robin_providers.",
            "configuration_error",
        )

    raw_providers = configuration["providers"]
    if not isinstance(raw_providers, dict) or not raw_providers:
        raise AIVerificationError(
            "Konfiguracja weryfikatora musi zawierać dostawców."
        )
    providers: dict[str, VerifierProviderSettings] = {}
    for provider_id, provider_value in raw_providers.items():
        if (
            not isinstance(provider_id, str)
            or not provider_id.strip()
            or len(provider_id) > 64
            or not provider_id.isascii()
            or not provider_id.replace("_", "").replace("-", "").isalnum()
            or not isinstance(provider_value, dict)
        ):
            raise AIVerificationError(
                "Każdy dostawca musi mieć unikalny identyfikator ASCII "
                "do 64 znaków i obiekt ustawień."
            )
        provider_type = provider_value.get("type")
        if provider_type == "groq":
            if set(provider_value) != {"type"}:
                raise AIVerificationError(
                    f"Dostawca {provider_id!r} typu groq nie przyjmuje "
                    "dodatkowych pól."
                )
            providers[provider_id] = VerifierProviderSettings(
                provider_type="groq",
                display_name=MODEL_DISPLAY_NAME,
            )
            continue
        if provider_type not in {
            "anthropic",
            "cloudflare",
            "gemini",
            "openai_compatible",
        }:
            raise AIVerificationError(
                f"Dostawca {provider_id!r} ma nieobsługiwany typ.",
                "configuration_error",
            )

        required_fields = {
            "type",
            "model",
            "display_name",
            "api_key_env",
        }
        if provider_type == "openai_compatible":
            required_fields.add("chat_completions_url")
        if provider_type == "cloudflare":
            required_fields.add("account_id")
        optional_fields: set[str] = set()
        if provider_type != "anthropic":
            optional_fields |= {"max_output_tokens", "request_timeout_seconds"}
        if provider_type in {"openai_compatible", "cloudflare"}:
            optional_fields.add("request_options")
        provider_fields = set(provider_value)
        if (
            not required_fields <= provider_fields
            or not provider_fields <= required_fields | optional_fields
        ):
            raise AIVerificationError(
                f"Dostawca {provider_id!r} musi zawierać pola wymagane "
                "przez wybrany typ i tylko dozwolone pola opcjonalne.",
                "configuration_error",
            )
        max_output_tokens = provider_value.get(
            "max_output_tokens", MAX_COMPLETION_TOKENS
        )
        request_timeout_seconds = provider_value.get(
            "request_timeout_seconds", REQUEST_TIMEOUT_SECONDS
        )
        request_options = provider_value.get("request_options", {})
        if (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or not 128 <= max_output_tokens <= 32000
            or isinstance(request_timeout_seconds, bool)
            or not isinstance(request_timeout_seconds, (int, float))
            or not 5 <= request_timeout_seconds <= 300
            or not isinstance(request_options, dict)
            or set(request_options)
            & {"model", "messages", "max_tokens", "stream"}
        ):
            raise AIVerificationError(
                f"Dostawca {provider_id!r} ma nieprawidłowy limit tokenów, "
                "czas oczekiwania lub request_options.",
                "configuration_error",
            )
        model = provider_value["model"]
        display_name = provider_value["display_name"]
        api_key_env = provider_value["api_key_env"]
        endpoint = provider_value.get("chat_completions_url")
        account_id = provider_value.get("account_id")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (model, display_name, api_key_env)
        ) or len(display_name.strip()) > 255 or len(model.strip()) > 255:
            raise AIVerificationError(
                f"Dostawca {provider_id!r} zawiera puste ustawienie "
                "albo nazwę modelu lub dostawcy dłuższą niż 255 znaków.",
                "configuration_error",
            )
        if provider_type == "openai_compatible":
            if not isinstance(endpoint, str) or not endpoint.strip():
                raise AIVerificationError(
                    f"Dostawca {provider_id!r} nie ma adresu API.",
                    "configuration_error",
                )
            try:
                parsed_url = urlsplit(endpoint)
            except ValueError as error:
                raise AIVerificationError(
                    f"Dostawca {provider_id!r} ma nieprawidłowy adres API.",
                    "configuration_error",
                ) from error
            if (
                parsed_url.scheme not in {"http", "https"}
                or not parsed_url.netloc
            ):
                raise AIVerificationError(
                    f"Dostawca {provider_id!r} ma nieprawidłowy adres API.",
                    "configuration_error",
                )
        if provider_type == "cloudflare" and (
            not isinstance(account_id, str)
            or len(account_id) != 32
            or not account_id.isascii()
            or not account_id.isalnum()
        ):
            raise AIVerificationError(
                f"Dostawca {provider_id!r} wymaga 32-znakowego Account ID.",
                "configuration_error",
            )
        if (
            not api_key_env.isascii()
            or not api_key_env.replace("_", "").isalnum()
            or not api_key_env[0].isalpha()
        ):
            raise AIVerificationError(
                f"Dostawca {provider_id!r} ma nieprawidłową nazwę "
                "zmiennej środowiskowej klucza.",
                "configuration_error",
            )
        providers[provider_id] = VerifierProviderSettings(
            provider_type=provider_type,
            display_name=display_name.strip(),
            model=model.strip(),
            chat_completions_url=(
                endpoint.strip() if isinstance(endpoint, str) else None
            ),
            api_key_env=api_key_env,
            account_id=account_id.strip() if isinstance(account_id, str) else None,
            max_output_tokens=max_output_tokens,
            request_timeout_seconds=request_timeout_seconds,
            request_options=request_options,
        )

    default_provider = configuration["default_provider"]
    if not isinstance(default_provider, str) or default_provider not in providers:
        raise AIVerificationError(
            "default_provider musi wskazywać skonfigurowanego dostawcę.",
            "configuration_error",
        )
    raw_round_robin = configuration["round_robin_providers"]
    if (
        not isinstance(raw_round_robin, list)
        or not raw_round_robin
        or any(
            not isinstance(provider_id, str)
            or provider_id not in providers
            for provider_id in raw_round_robin
        )
        or len(set(raw_round_robin)) != len(raw_round_robin)
    ):
        raise AIVerificationError(
            "round_robin_providers musi zawierać różnych, "
            "skonfigurowanych dostawców.",
            "configuration_error",
        )
    raw_routes = configuration["instrument_routes"]
    if not isinstance(raw_routes, dict):
        raise AIVerificationError(
            "instrument_routes musi być obiektem przypisań instrumentów.",
            "configuration_error",
        )
    routes: dict[str, tuple[str, ...]] = {}
    for instrument, raw_provider_ids in raw_routes.items():
        provider_ids = (
            (raw_provider_ids,)
            if isinstance(raw_provider_ids, str)
            else raw_provider_ids
        )
        if (
            not isinstance(instrument, str)
            or not instrument.strip()
            or not isinstance(provider_ids, (list, tuple))
            or not provider_ids
            or any(
                not isinstance(provider_id, str)
                or provider_id not in providers
                for provider_id in provider_ids
            )
            or len(set(provider_ids)) != len(provider_ids)
        ):
            raise AIVerificationError(
                "Każde przypisanie instrumentu musi wskazywać jednego lub "
                "więcej różnych, skonfigurowanych dostawców.",
                "configuration_error",
            )
        routes[instrument] = tuple(provider_ids)
    return default_provider, providers, routes, tuple(raw_round_robin)


class AIVerificationRouter:
    """Tworzy klientów rotacji globalnej i dodatkowych tras instrumentów."""

    def __init__(self, config_path: Path | None = None) -> None:
        """Wczytuje routing raz przy starcie workera.

        Args:
            config_path: Opcjonalna ścieżka pliku konfiguracyjnego.
        """
        (
            self._default_provider,
            self._providers,
            self._instrument_routes,
            self.round_robin_provider_ids,
        ) = load_verifier_routing_config(config_path)
        self._clients: dict[
            str,
            GroqChatClient
            | OpenAICompatibleChatClient
            | AnthropicMessagesClient
            | GeminiGenerateContentClient,
        ] = {}

    @property
    def configured_provider_ids(self) -> tuple[str, ...]:
        """Zwraca identyfikatory dostawców dostępne w pliku konfiguracji."""
        return tuple(self._providers)

    def provider_ids_for(self, instrument: str) -> tuple[str, ...]:
        """Zwraca dostawców przypisanych do instrumentu lub domyślnych."""
        return self._instrument_routes.get(
            instrument, (self._default_provider,)
        )

    def supplemental_clients_for(
        self, instrument: str
    ) -> tuple[
        tuple[
            str,
            GroqChatClient
            | OpenAICompatibleChatClient
            | AnthropicMessagesClient
            | GeminiGenerateContentClient,
        ],
        ...,
    ]:
        """Zwraca modele dodatkowe, z pominięciem dostawców globalnej rotacji."""
        return tuple(
            (provider_id, self._client_for_provider(provider_id))
            for provider_id in self._instrument_routes.get(instrument, ())
            if provider_id not in self.round_robin_provider_ids
        )

    def provider_id_for(self, instrument: str) -> str:
        """Zwraca pierwszego dostawcę dla zgodności ze starszym użyciem."""
        return self.provider_ids_for(instrument)[0]

    def clients_for(
        self, instrument: str
    ) -> tuple[
        tuple[
            str,
            GroqChatClient
            | OpenAICompatibleChatClient
            | AnthropicMessagesClient
            | GeminiGenerateContentClient,
        ],
        ...,
    ]:
        """Zwraca klientów dla wszystkich modeli przypisanych do instrumentu."""
        return tuple(
            (provider_id, self._client_for_provider(provider_id))
            for provider_id in self.provider_ids_for(instrument)
        )

    def client_for(
        self, instrument: str
    ) -> (
        GroqChatClient
        | OpenAICompatibleChatClient
        | AnthropicMessagesClient
        | GeminiGenerateContentClient
    ):
        """Zwraca pierwszego klienta dla zgodności ze starszym użyciem."""
        provider_id = self.provider_id_for(instrument)
        return self._client_for_provider(provider_id)

    def _client_for_provider(
        self, provider_id: str
    ) -> (
        GroqChatClient
        | OpenAICompatibleChatClient
        | AnthropicMessagesClient
        | GeminiGenerateContentClient
    ):
        """Tworzy raz i ponownie wykorzystuje klienta danego dostawcy."""
        if provider_id not in self._clients:
            try:
                settings = self._providers[provider_id]
            except KeyError as error:
                raise AIVerificationError(
                    f"Przydzielony dostawca {provider_id!r} nie jest "
                    "skonfigurowany.",
                    "configuration_error",
                ) from error
            if settings.provider_type == "groq":
                client = GroqChatClient()
            elif settings.provider_type == "gemini":
                client = GeminiGenerateContentClient(
                    model=settings.model or "",
                    display_name=settings.display_name,
                    api_key_env=settings.api_key_env or "",
                    max_output_tokens=settings.max_output_tokens,
                    request_timeout_seconds=settings.request_timeout_seconds,
                )
            elif settings.provider_type == "anthropic":
                client = AnthropicMessagesClient(
                    model=settings.model or "",
                    display_name=settings.display_name,
                    api_key_env=settings.api_key_env or "",
                )
            elif settings.provider_type == "cloudflare":
                account_id = settings.account_id or ""
                endpoint = (
                    "https://api.cloudflare.com/client/v4/accounts/"
                    f"{account_id}/ai/v1/chat/completions"
                )
                client = OpenAICompatibleChatClient(
                    chat_completions_url=endpoint,
                    model=settings.model or "",
                    display_name=settings.display_name,
                    api_key_env=settings.api_key_env or "",
                    max_output_tokens=settings.max_output_tokens,
                    request_timeout_seconds=settings.request_timeout_seconds,
                    request_options=settings.request_options,
                )
            else:
                client = OpenAICompatibleChatClient(
                    chat_completions_url=settings.chat_completions_url or "",
                    model=settings.model or "",
                    display_name=settings.display_name,
                    api_key_env=settings.api_key_env or "",
                    max_output_tokens=settings.max_output_tokens,
                    request_timeout_seconds=settings.request_timeout_seconds,
                    request_options=settings.request_options,
                )
            self._clients[provider_id] = client
        return self._clients[provider_id]

    def client_for_provider(
        self, provider_id: str
    ) -> (
        GroqChatClient
        | OpenAICompatibleChatClient
        | AnthropicMessagesClient
        | GeminiGenerateContentClient
    ):
        """Zwraca lub tworzy klienta wskazanego przez trwały przydział."""
        return self._client_for_provider(provider_id)


def run_provider_diagnostic(
    provider_id: str,
    router: AIVerificationRouter | None = None,
) -> dict[str, Any]:
    """Testuje jednego dostawcę bez uruchamiania workera ani zapisu sygnałów.

    Args:
        provider_id: Identyfikator dostawcy z konfiguracji.
        router: Opcjonalny router, który można podstawić w testach.

    Returns:
        Raport HTTP, czasu odpowiedzi i walidacji testowego JSON-u.

    Raises:
        AIVerificationError: Gdy wskazany dostawca nie jest skonfigurowany.
    """
    selected_router = router or AIVerificationRouter()
    if provider_id not in selected_router.configured_provider_ids:
        raise AIVerificationError(
            f"Dostawca {provider_id!r} nie jest skonfigurowany.",
            "configuration_error",
        )
    client = selected_router.client_for_provider(provider_id)
    endpoint = getattr(client, "_endpoint", None)
    if not isinstance(endpoint, str):
        endpoint = getattr(client, "_chat_completions_url", "")
    report: dict[str, Any] = {
        "provider_id": provider_id,
        "provider": client.display_name,
        "model": client.model_id,
        "endpoint": _safe_endpoint(endpoint),
        "started_at_utc": None,
        "completed_at_utc": None,
        "response_time_ms": None,
        "http_status": None,
        "parse_ok": False,
        "parsed_json": None,
        "model_response_text": None,
        "response_body": None,
        "response_json": None,
        "http_error_body": None,
        "parse_error": None,
        "rejection_reason": None,
        "error": None,
    }

    try:
        response_text = client.complete(
            DIAGNOSTIC_USER_PROMPT,
            diagnostic=True,
        )
    except AIVerificationError as error:
        report["error"] = str(error)
        diagnostic = client.last_request_diagnostics
    else:
        report["model_response_text"] = response_text
        try:
            parsed_response = json.loads(response_text)
        except json.JSONDecodeError as error:
            report["parse_error"] = (
                f"{error.msg} (linia {error.lineno}, kolumna {error.colno})"
            )
            report["rejection_reason"] = (
                "Treść modelu nie jest poprawnym JSON-em."
            )
        else:
            report["parsed_json"] = parsed_response
            report["parse_ok"] = parsed_response == {"ok": True}
            if not report["parse_ok"]:
                report["rejection_reason"] = (
                    'Oczekiwano dokładnie obiektu JSON {"ok": true}.'
                )
        diagnostic = client.last_request_diagnostics

    if diagnostic is not None:
        report.update(
            {
                "provider": diagnostic.provider_name,
                "model": diagnostic.model_id,
                "endpoint": diagnostic.endpoint,
                "started_at_utc": diagnostic.started_at_utc,
                "completed_at_utc": diagnostic.completed_at_utc,
                "response_time_ms": diagnostic.elapsed_ms,
                "http_status": diagnostic.http_status,
                "response_body": diagnostic.response_body,
                "response_json": diagnostic.response_json,
                "http_error_body": diagnostic.http_error_body,
                "parse_error": (
                    report["parse_error"] or diagnostic.parse_error
                ),
                "rejection_reason": (
                    report["rejection_reason"]
                    or diagnostic.rejection_reason
                ),
            }
        )
    if report["error"] is None and not report["parse_ok"]:
        report["error"] = report["rejection_reason"]
    DIAGNOSTICS_LOGGER.info(
        "Test dostawcy AI: provider=%s model=%s endpoint=%s "
        "http_status=%s response_time_ms=%s parse_ok=%s reason=%s.",
        report["provider"],
        report["model"],
        report["endpoint"],
        report["http_status"],
        report["response_time_ms"],
        report["parse_ok"],
        report["rejection_reason"],
    )
    return report


def main(argv: list[str] | None = None) -> int:
    """Uruchamia pojedynczy test dostawcy z wiersza poleceń.

    Args:
        argv: Opcjonalne argumenty; domyślnie pobierane z terminala.

    Returns:
        Kod procesu: zero dla poprawnego testu i jeden dla błędu.
    """
    router = AIVerificationRouter()
    parser = argparse.ArgumentParser(
        description="Wysyła krótkie, niezależne żądanie testowe do dostawcy AI."
    )
    parser.add_argument(
        "--test-provider",
        required=True,
        choices=router.configured_provider_ids,
        help="Identyfikator dostawcy z ai_verification_config.json.",
    )
    arguments = parser.parse_args(argv)
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO)
    report = run_provider_diagnostic(arguments.test_provider, router)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report["parse_ok"] else 1


def validate_verifier_response(
    response_text: str,
) -> dict[str, Any]:
    """Sprawdza strukturę i wartości odpowiedzi weryfikatora.

    Args:
        response_text: Tekst JSON zwrócony przez model.

    Returns:
        Dwa warianty odpowiedzi z cenami zamienionymi na Decimal.

    Raises:
        AIVerificationError: Gdy odpowiedź nie spełnia ścisłego kontraktu.
    """
    try:
        response = json.loads(
            response_text,
            parse_constant=_reject_non_finite_json_number,
        )
    except (json.JSONDecodeError, ValueError) as error:
        raise AIVerificationError(
            "Odpowiedź weryfikatora nie jest poprawnym JSON-em."
        ) from error

    if not isinstance(response, dict) or set(response) != {
        "aggressive",
        "moderate",
    }:
        raise AIVerificationError(
            "Odpowiedź musi zawierać wyłącznie aggressive i moderate."
        )

    normalized: dict[str, Any] = {}
    for mode_name in MODE_NAMES:
        mode_response = response[mode_name]
        if (
            not isinstance(mode_response, dict)
            or set(mode_response) != RESPONSE_FIELDS
        ):
            raise AIVerificationError(
                f"Wariant {mode_name} ma nieprawidłowy zestaw pól."
            )
        normalized[mode_name] = _validate_mode_response(
            mode_name, mode_response
        )
    return normalized


def assemble_verifier_prompt(
    prompt_template: str,
    signal_parameters: Any,
    algorithm_context: str,
    candle_context: str,
) -> str:
    """Podstawia dane sygnału wyłącznie w zmiennych obecnych w szablonie."""
    prompt = prompt_template
    replacements = {
        "<parametry_algorytmu>": json.dumps(
            signal_parameters,
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        ),
        "<kontekst_algorytmu>": algorithm_context,
        "<historia_świec>": candle_context,
    }
    for placeholder, value in replacements.items():
        prompt = prompt.replace(placeholder, value)
    return prompt


class AIVerificationWorker:
    """Przetwarza nowe sygnały asynchronicznie, poza żądaniem zapisu świecy."""

    def __init__(
        self,
        repository: Any,
        *,
        client: Any | None = None,
        router: AIVerificationRouter | None = None,
        transaction_tracker: TransactionTracker | None = None,
    ) -> None:
        """Przygotowuje połączenia i zależności wymagane przez kolejkę.

        Args:
            repository: Repozytorium API udostępniające bazę i historię świec.
            client: Opcjonalny klient zastępujący routing, głównie w testach.
            router: Konfiguracja przypisująca instrumenty do dostawców.
            transaction_tracker: Komponent aktualizujący transakcje po świecach.
        """
        self._repository = repository
        self._database_settings = repository.database_settings
        self._client = client
        self._router = router or AIVerificationRouter()
        self._transaction_tracker = (
            transaction_tracker or TransactionTracker()
        )
        self._api_directory = Path(__file__).resolve().parent
        self._strategy_contexts: dict[str, str] | None = None
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="ai-verification-worker",
            daemon=True,
        )

    def start(self) -> None:
        """Uruchamia pojedynczy wątek pobierający zadania z MySQL."""
        self._thread.start()

    def stop(self) -> None:
        """Zatrzymuje wątek i czeka na zakończenie bieżącego żądania modelu."""
        self._stop_event.set()
        self._thread.join(timeout=REQUEST_TIMEOUT_SECONDS + 5)
        if self._thread.is_alive():
            LOGGER.error(
                "Wątek weryfikacji AI nie zakończył pracy w wyznaczonym czasie."
            )

    def process_next_job(self) -> bool:
        """Pobiera i obsługuje jedno zadanie; zwraca, czy kolejka miała wpis."""
        job = self._claim_next_job()
        if job is None:
            return False
        self._process_job(job)
        return True

    def _run(self) -> None:
        """Odpytuje kolejkę i jawnie loguje błędy infrastruktury bazy."""
        while not self._stop_event.is_set():
            try:
                processed_job = self.process_next_job()
            except mysql.connector.Error:
                LOGGER.exception("Błąd bazy danych w kolejce weryfikacji AI.")
                processed_job = False
            except AIVerificationError as error:
                LOGGER.error(
                    "Błąd konfiguracji kolejki weryfikacji AI [%s]: %s",
                    error.error_type,
                    error,
                )
                processed_job = False
            self._stop_event.wait(
                0 if processed_job else POLL_INTERVAL_SECONDS
            )

    def _claim_next_job(self) -> tuple[Any, ...] | None:
        """Przydziela dostawcę globalnie i atomowo dla najstarszego sygnału."""
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                cursor.execute(
                    """
                    SELECT next_provider_index
                    FROM ai_verification_rotation
                    WHERE rotation_id = %s
                    FOR UPDATE
                    """,
                    ("signal_verification",),
                )
                rotation_state = cursor.fetchone()
                if rotation_state is None:
                    raise AIVerificationError(
                        "Brak wiersza stanu globalnej rotacji weryfikacji AI.",
                        "database_error",
                    )
                provider_ids = self._router.round_robin_provider_ids
                if not provider_ids:
                    raise AIVerificationError(
                        "Nie skonfigurowano dostawców rotacji.",
                        "configuration_error",
                    )
                cursor.execute(
                    """
                    SELECT j.id, j.signal_id, s.product, s.datetime, s.price,
                           s.`signal`, s.algorithm_name, s.signal_parameters,
                           s.source_timestamp, j.assigned_provider_id,
                           s.candle_source
                    FROM ai_verification_jobs AS j
                    JOIN signals AS s ON s.id = j.signal_id
                    WHERE j.status = 'pending'
                    ORDER BY j.created_at_utc, j.signal_id
                    LIMIT 1
                    FOR UPDATE
                    """
                )
                job = cursor.fetchone()
                if job is None:
                    connection.rollback()
                    return None
                assigned_provider_id = job[9]
                if assigned_provider_id is None:
                    next_index = int(rotation_state[0]) % len(provider_ids)
                    assigned_provider_id = provider_ids[next_index]
                    cursor.execute(
                        """
                        UPDATE ai_verification_rotation
                        SET next_provider_index = %s,
                            updated_at_utc = UTC_TIMESTAMP(6)
                        WHERE rotation_id = %s
                        """,
                        (
                            (next_index + 1) % len(provider_ids),
                            "signal_verification",
                        ),
                    )
                    cursor.execute(
                        """
                        UPDATE ai_verification_jobs
                        SET assigned_provider_id = %s, status = 'processing',
                            updated_at_utc = UTC_TIMESTAMP(6)
                        WHERE id = %s AND status = 'pending'
                            AND assigned_provider_id IS NULL
                        """,
                        (assigned_provider_id, job[0]),
                    )
                else:
                    cursor.execute(
                        """
                        UPDATE ai_verification_jobs
                        SET status = 'processing',
                            updated_at_utc = UTC_TIMESTAMP(6)
                        WHERE id = %s AND status = 'pending'
                        """,
                        (job[0],),
                    )
                connection.commit()
                LOGGER.info(
                    "Sygnał %s przydzielono dostawcy %s.",
                    job[1],
                    assigned_provider_id,
                )
                return job[:9] + (assigned_provider_id,) + tuple(job[10:])
            finally:
                cursor.close()
        finally:
            connection.close()

    def _process_job(self, job: tuple[Any, ...]) -> None:
        """Buduje prompt, odpytuje model i zapisuje sukces albo czytelny błąd."""
        (
            job_id,
            signal_id,
            product,
            signal_datetime,
            signal_price,
            signal_direction,
            algorithm_name,
            signal_parameters_value,
            source_timestamp,
        ) = job[:9]
        assigned_provider_id = job[9] if len(job) > 9 else None
        # Sygnał liczony jest wyłącznie na świecach swojego brokera.
        candle_source = CandleSource.from_value(
            job[10] if len(job) > 10 else None
        )
        full_prompt: str | None = None
        response_text: str | None = None
        verifier_results: tuple[VerifierResult, ...] = ()
        try:
            spread_arguments = (
                {} if candle_source is CandleSource.IBKR
                else {"source": candle_source}
            )
            true_spread = self._repository.fetch_ibkr_spread(
                product, source_timestamp, **spread_arguments
            )
            if true_spread is None:
                raise AIVerificationError(
                    f"Brak świecy {candle_source.value} lub kwotowań "
                    "bid/ask dla sygnału."
                )
            signal_parameters = _parse_signal_parameters(
                signal_parameters_value
            )
            signal_close_utc = _signal_datetime_to_utc(
                signal_datetime, signal_parameters, source_timestamp
            )
            configured_clients = self._build_configured_clients(
                product, assigned_provider_id
            )
            # Prompt wybierany jest dla rzeczywistej pary algorytm + dostawca.
            prompts_by_provider = self._get_prompts_for_providers(
                algorithm_name,
                tuple(provider_id for provider_id, _client in configured_clients),
            )
            missing_providers = [
                provider_id
                for provider_id, _client in configured_clients
                if provider_id not in prompts_by_provider
            ]
            for provider_id in missing_providers:
                LOGGER.warning(
                    "Sygnał %s: para algorytm=%s + dostawca=%s nie ma "
                    "przypisanego promptu; pomijam tego dostawcę.",
                    signal_id,
                    algorithm_name,
                    provider_id,
                )
            configured_clients = tuple(
                (provider_id, client)
                for provider_id, client in configured_clients
                if provider_id in prompts_by_provider
            )
            if not configured_clients:
                self._mark_skipped(
                    job_id,
                    "Para algorytm + dostawca AI nie ma przypisanego "
                    "promptu weryfikującego.",
                )
                return

            prompt_context = _PromptContextCache(
                self,
                algorithm_name,
                product,
                signal_close_utc,
                candle_source,
            )
            full_prompts: dict[str, str] = {}
            for provider_id, (_pid, _vid, template) in prompts_by_provider.items():
                full_prompts[provider_id] = assemble_verifier_prompt(
                    template,
                    signal_parameters,
                    prompt_context.algorithm_context(template),
                    prompt_context.candle_context(template),
                )
            full_prompt = next(iter(full_prompts.values()))
            for provider_id, client in configured_clients:
                LOGGER.info(
                    "Przygotowuję weryfikację sygnału %s: dostawca=%s, model=%s.",
                    signal_id,
                    provider_id,
                    getattr(
                        client,
                        "model_id",
                        getattr(client, "display_name", "unknown"),
                    ),
                )
            verifier_results = self._request_verifier_results(
                job_id, signal_id, configured_clients, full_prompts
            )
            # Każdy wynik zapamiętuje prompt i wersję faktycznie wysłane do
            # jego dostawcy; to trafia do historii decyzji.
            verifier_results = tuple(
                replace(
                    result,
                    prompt_id=prompts_by_provider[result.provider_id][0],
                    prompt_version_id=prompts_by_provider[result.provider_id][1],
                    full_prompt=full_prompts[result.provider_id],
                )
                for result in verifier_results
            )
            prompt_id, prompt_version_id, _template = prompts_by_provider[
                verifier_results[0].provider_id
            ]
            full_prompt = full_prompts[verifier_results[0].provider_id]
            response_text = json.dumps(
                {
                    result.ai_name: result.response_text
                    for result in verifier_results
                },
                ensure_ascii=False,
            )
            self._save_success(
                job_id,
                signal_id,
                product,
                signal_close_utc,
                signal_price,
                signal_direction,
                verifier_results,
                prompt_id,
                full_prompt,
                true_spread,
                source_timestamp=source_timestamp,
                prompt_version_id=prompt_version_id,
                candle_source=candle_source,
            )
            LOGGER.info(
                "Zapisano wynik weryfikacji sygnału %s dla dostawców: %s.",
                signal_id,
                ", ".join(result.provider_id for result in verifier_results),
            )
        except (
            AIVerificationError,
            StrategyContextError,
            ValueError,
            mysql.connector.Error,
        ) as error:
            error_type = getattr(
                error,
                "error_type",
                "database_error"
                if isinstance(error, mysql.connector.Error)
                else "processing_error",
            )
            LOGGER.error(
                "Weryfikacja sygnału %s nie powiodła się [%s]: %s",
                signal_id,
                error_type,
                error,
            )
            if verifier_results:
                self._mark_attempts_failed(
                    tuple(
                        result.attempt_id
                        for result in verifier_results
                        if result.attempt_id is not None
                    ),
                    error_type,
                    str(error),
                    resolve_verification_status(error),
                )
            self._mark_failed(
                job_id, str(error), full_prompt, response_text, error_type
            )

    def _request_verifier_results(
        self,
        job_id: int,
        signal_id: int,
        configured_clients: tuple[tuple[str, Any], ...],
        full_prompt: str | Mapping[str, str],
    ) -> tuple[VerifierResult, ...]:
        """Odpytuje przypisane modele i rejestruje każdą próbę API.

        Args:
            job_id: Zadanie weryfikacji.
            signal_id: Weryfikowany sygnał.
            configured_clients: Pary (provider_id, klient).
            full_prompt: Jeden prompt dla wszystkich albo słownik
                provider_id -> prompt dla danej pary algorytm + dostawca.
        """
        prompts_by_provider = {
            provider_id: (
                full_prompt
                if isinstance(full_prompt, str)
                else full_prompt[provider_id]
            )
            for provider_id, _client in configured_clients
        }
        if not configured_clients:
            raise AIVerificationError(
                "Dla sygnału nie skonfigurowano żadnego weryfikatora.",
                "configuration_error",
            )

        attempt_ids = {
            provider_id: self._start_attempt(
                job_id,
                signal_id,
                provider_id,
                str(
                    getattr(
                        client,
                        "model_id",
                        getattr(client, "display_name", "unknown"),
                    )
                ),
            )
            for provider_id, client in configured_clients
        }
        results_by_provider: dict[str, VerifierResult] = {}
        failures: list[AIVerificationError] = []
        with ThreadPoolExecutor(
            max_workers=len(configured_clients),
            thread_name_prefix="ai-verifier",
        ) as executor:
            futures = {}
            for provider_id, client in configured_clients:
                LOGGER.info(
                    "Wysyłam żądanie sygnału %s do dostawcy %s (model=%s).",
                    signal_id,
                    provider_id,
                    getattr(
                        client,
                        "model_id",
                        getattr(client, "display_name", "unknown"),
                    ),
                )
                futures[
                    executor.submit(
                        self._complete_with_transient_retry,
                        signal_id,
                        provider_id,
                        client,
                        prompts_by_provider[provider_id],
                    )
                ] = (
                    provider_id,
                    client,
                )
            for future in as_completed(futures):
                provider_id, client = futures[future]
                try:
                    response_text = future.result()
                    LOGGER.info(
                        "Otrzymano odpowiedź sygnału %s od dostawcy %s.",
                        signal_id,
                        provider_id,
                    )
                    try:
                        normalized_response = validate_verifier_response(
                            response_text
                        )
                    except AIVerificationError as error:
                        diagnostic = getattr(
                            client, "last_request_diagnostics", None
                        )
                        if diagnostic is not None:
                            diagnostic.parse_error = str(error)
                            diagnostic.rejection_reason = (
                                "Tekst modelu nie spełnia kontraktu "
                                f"decyzji: {error}"
                            )
                        DIAGNOSTICS_LOGGER.error(
                            "Odpowiedź modelu odrzucona po HTTP: "
                            "provider=%s model=%s signal_id=%s "
                            "parse_error=%s response_text=%s.",
                            provider_id,
                            getattr(client, "model_id", "unknown"),
                            signal_id,
                            error,
                            response_text,
                        )
                        raise AIVerificationError(
                            str(error), "parse_error"
                        ) from error
                    ai_name = getattr(client, "display_name", None)
                    model_id = getattr(client, "model_id", ai_name)
                    if (
                        not isinstance(ai_name, str)
                        or not ai_name.strip()
                        or len(ai_name) > 255
                        or not isinstance(model_id, str)
                        or not model_id.strip()
                        or len(model_id) > 255
                    ):
                        raise AIVerificationError(
                            f"Dostawca {provider_id!r} nie ma prawidłowej "
                            "identyfikacji modelu.",
                            "configuration_error",
                        )
                    attempt_id = attempt_ids[provider_id]
                    results_by_provider[provider_id] = VerifierResult(
                        provider_id=provider_id,
                        ai_name=ai_name.strip(),
                        response=normalized_response,
                        response_text=response_text,
                        model_id=model_id.strip(),
                        attempt_id=attempt_id,
                    )
                    self._update_attempt_status(
                        attempt_id,
                        "response_received",
                        http_status=_last_http_status(client),
                        response_parsed=True,
                    )
                    LOGGER.info(
                        "Sparsowano odpowiedź sygnału %s od %s.",
                        signal_id,
                        provider_id,
                    )
                except AIVerificationError as error:
                    self._update_attempt_status(
                        attempt_ids[provider_id],
                        "failed",
                        error.error_type,
                        str(error),
                        verification_status=resolve_verification_status(
                            error
                        ),
                        http_status=_last_http_status(client),
                    )
                    failures.append(error)
                    LOGGER.error(
                        "Błąd weryfikacji sygnału %s u %s [%s]: %s",
                        signal_id,
                        provider_id,
                        error.error_type,
                        error,
                    )
                except Exception as error:
                    wrapped_error = AIVerificationError(
                        f"Nieoczekiwany błąd dostawcy {provider_id}: {error}",
                        "provider_error",
                    )
                    self._update_attempt_status(
                        attempt_ids[provider_id],
                        "failed",
                        wrapped_error.error_type,
                        str(wrapped_error),
                        verification_status=STATUS_PROVIDER_ERROR,
                        http_status=_last_http_status(client),
                    )
                    failures.append(wrapped_error)
                    LOGGER.exception(
                        "Nieoczekiwany błąd dostawcy dla sygnału %s (%s).",
                        signal_id,
                        provider_id,
                    )
        if failures and not results_by_provider:
            raise failures[0]
        return tuple(
            results_by_provider[provider_id]
            for provider_id, _client in configured_clients
            if provider_id in results_by_provider
        )

    def _complete_with_transient_retry(
        self,
        signal_id: int,
        provider_id: str,
        client: Any,
        full_prompt: str,
    ) -> str:
        """Wysyła prompt do przydzielonego dostawcy, ponawiając 502/503/504.

        Ponowienie dotyczy wyłącznie tego samego dostawcy i nigdy nie zmienia
        przydziału z rotacji. Przeciążenie (np. 503 Gemini) bywa chwilowe,
        a pojedynczy powtórzony request oszczędza utratę weryfikacji.

        Args:
            signal_id: Sygnał używany tylko w logach.
            provider_id: Identyfikator przydzielonego dostawcy.
            client: Klient dostawcy z metodą complete.
            full_prompt: Kompletny prompt weryfikujący.

        Returns:
            Tekst odpowiedzi modelu.

        Raises:
            AIVerificationError: Gdy dostawca nadal zwraca błąd.
        """
        try:
            return client.complete(full_prompt)
        except AIVerificationError as error:
            if (
                error.error_type != "provider_error"
                or _last_http_status(client) not in TRANSIENT_HTTP_STATUSES
            ):
                raise
            LOGGER.warning(
                "Sygnał %s: dostawca %s zwrócił przejściowy błąd HTTP %s; "
                "ponawiam jedno żądanie u tego samego dostawcy.",
                signal_id,
                provider_id,
                _last_http_status(client),
            )
            time.sleep(TRANSIENT_RETRY_DELAY_SECONDS)
            return client.complete(full_prompt)

    def _start_attempt(
        self,
        job_id: int,
        signal_id: int,
        provider_id: str,
        model_id: str,
    ) -> int:
        """Zapisuje rozpoczęcie żądania dostawcy bez klucza ani promptu."""
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT COALESCE(MAX(attempt_number), 0) + 1
                    FROM ai_verification_attempts
                    WHERE job_id = %s
                    """,
                    (job_id,),
                )
                attempt_number = int(cursor.fetchone()[0])
                cursor.execute(
                    """
                    INSERT INTO ai_verification_attempts
                        (job_id, signal_id, attempt_number, provider_id,
                         model_id, status)
                    VALUES (%s, %s, %s, %s, %s, 'started')
                    """,
                    (job_id, signal_id, attempt_number, provider_id, model_id),
                )
                attempt_id = cursor.lastrowid
                connection.commit()
                if not isinstance(attempt_id, int) or attempt_id <= 0:
                    raise AIVerificationError(
                        "Baza nie zwróciła ID próby weryfikacji.",
                        "database_error",
                    )
                return attempt_id
            except mysql.connector.Error:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def _update_attempt_status(
        self,
        attempt_id: int,
        status: str,
        error_type: str | None = None,
        error_message: str | None = None,
        verification_status: str | None = None,
        http_status: int | None = None,
        response_parsed: bool | None = None,
    ) -> None:
        """Aktualizuje status próby, kod HTTP i ograniczony opis błędu.

        Pola verification_status, http_status i response_parsed są nadpisywane
        tylko wtedy, gdy podano ich wartość.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    UPDATE ai_verification_attempts
                    SET status = %s, error_type = %s, error_message = %s,
                        verification_status = COALESCE(
                            %s, verification_status
                        ),
                        http_status = COALESCE(%s, http_status),
                        response_parsed = COALESCE(%s, response_parsed),
                        completed_at_utc = IF(
                            %s IN ('failed', 'succeeded'),
                            UTC_TIMESTAMP(6), completed_at_utc
                        )
                    WHERE id = %s
                    """,
                    (
                        status,
                        error_type,
                        error_message[:4000] if error_message else None,
                        verification_status,
                        http_status,
                        None if response_parsed is None else int(response_parsed),
                        status,
                        attempt_id,
                    ),
                )
                connection.commit()
            except mysql.connector.Error:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def _mark_attempts_failed(
        self,
        attempt_ids: tuple[int, ...],
        error_type: str,
        error_message: str,
        verification_status: str = STATUS_PROVIDER_ERROR,
    ) -> None:
        """Oznacza odpowiedzi, których decyzji nie udało się trwale zapisać."""
        for attempt_id in attempt_ids:
            self._update_attempt_status(
                attempt_id,
                "failed",
                error_type,
                error_message,
                verification_status=verification_status,
            )

    def _get_active_prompt(self) -> tuple[int, str] | None:
        """Pobiera ID i treść aktywnego promptu albo zgłasza niejednoznaczność.

        Returns:
            Parę z ID i treścią promptu albo None, jeśli żaden nie jest aktywny.

        Raises:
            AIVerificationError: Gdy aktywnych promptów jest więcej niż jeden.
            mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT id, prompt
                    FROM prompts
                    WHERE prompt_in_use = TRUE
                    ORDER BY id
                    LIMIT 2
                    """
                )
                prompts = cursor.fetchall()
            finally:
                cursor.close()
        finally:
            connection.close()
        if not prompts:
            return None
        if len(prompts) != 1:
            raise AIVerificationError(
                "Aktywny może być tylko jeden prompt w tabeli prompts."
            )
        return prompts[0][0], prompts[0][1]

    def _build_configured_clients(
        self, product: str, assigned_provider_id: str | None
    ) -> tuple[tuple[str, Any], ...]:
        """Zwraca klientów AI dla sygnału bez zmiany rotacji dostawców.

        Args:
            product: Symbol instrumentu sygnału.
            assigned_provider_id: Dostawca przydzielony w rotacji albo None.

        Returns:
            Pary (provider_id, klient).
        """
        if self._client is not None:
            return (("injected", self._client),)
        if assigned_provider_id is None:
            return self._router.clients_for(product)
        primary_client = self._router.client_for_provider(assigned_provider_id)
        return (
            (assigned_provider_id, primary_client),
        ) + self._router.supplemental_clients_for(product)

    def _get_prompts_for_providers(
        self, algorithm_name: str, provider_ids: tuple[str, ...]
    ) -> dict[str, tuple[int, int, str]]:
        """Pobiera prompty przypisane parom algorytm + dostawca sygnału.

        Returns:
            Słownik provider_id -> (prompt_id, version_id, treść); dostawcy
            bez przypisania nie występują w wyniku.

        Raises:
            mysql.connector.Error: Gdy odczyt z MySQL się nie powiedzie.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                return VerificationPromptStore.fetch_for_providers(
                    cursor, algorithm_name, provider_ids
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    def _save_success(
        self,
        job_id: int,
        signal_id: int,
        product: str,
        signal_close_utc: datetime,
        signal_price_value: Any,
        signal_direction: str,
        verifier_results: tuple[VerifierResult, ...],
        prompt_id: int,
        full_prompt: str,
        true_spread: Decimal,
        source_timestamp: int | None = None,
        prompt_version_id: int | None = None,
        candle_source: CandleSource = CandleSource.IBKR,
    ) -> None:
        """Zapisuje wyniki wszystkich modeli i oba profile atomowo.

        Args:
            job_id: Identyfikator przetwarzanego zadania.
            signal_id: Identyfikator sygnału, który uruchomił weryfikację.
            product: Symbol instrumentu używany do pobrania świec.
            signal_close_utc: Czas zamknięcia świecy sygnałowej w UTC.
            signal_price_value: Cena zamknięcia świecy sygnałowej.
            signal_direction: Kierunek sygnału zapisany w tabeli signals.
            verifier_results: Odpowiedzi modeli wraz z nazwami i identyfikatorami.
            prompt_id: Identyfikator rekordu promptu użytego przy generowaniu.
            full_prompt: Pełny prompt wysłany do dostawcy.
            true_spread: Spread obliczony z kwotowań świecy brokera sygnału.
            source_timestamp: Epoka UTC otwarcia świecy źródłowej.
            prompt_version_id: Konkretna wersja promptu weryfikującego.
            candle_source: Broker świec używany do liczenia transakcji.

        Raises:
            mysql.connector.Error: Gdy transakcja zapisu w MySQL nie powiedzie się.
            ValueError: Gdy wartości odpowiedzi nie mogą zostać zapisane.
        """
        if not verifier_results:
            raise ValueError("Brak wyników weryfikatora do zapisania.")
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                signal_close_db = signal_close_utc.replace(tzinfo=None)
                has_insert_time_anchor = uses_insert_time_anchor(
                    signal_id, product
                )
                calculation_start_utc = None
                if has_insert_time_anchor:
                    calculation_start_utc = find_insert_minute_utc(
                        cursor, product, source_timestamp, candle_source
                    )
                    if calculation_start_utc is None:
                        raise AIVerificationError(
                            "Brak insert_date świecy źródłowej; "
                            "nie można wyznaczyć początku transakcji."
                        )
                signal_price = Decimal(str(signal_price_value))
                # Identyfikatory nowych transakcji; posłużą do utworzenia wariantów TP/SL.
                created_transaction_ids: list[int] = []
                for verifier_result in verifier_results:
                    if (
                        not verifier_result.provider_id
                        or not verifier_result.ai_name.strip()
                        or len(verifier_result.ai_name) > 255
                        or not (
                            verifier_result.model_id or verifier_result.ai_name
                        ).strip()
                        or len(
                            verifier_result.model_id or verifier_result.ai_name
                        ) > 255
                    ):
                        raise ValueError(
                            "Wynik weryfikatora ma nieprawidłową "
                            "identyfikację dostawcy."
                        )
                    for mode_name in MODE_NAMES:
                        mode_response = verifier_result.response[mode_name]
                        open_price = mode_response["open_price"]
                        opened_immediately = open_price == signal_price
                        cursor.execute(
                            """
                            INSERT INTO `transactions`
                                (signal_id, verifier_id, `mode`,
                                 signal_status, ai_decision_status, open_price,
                                 stop_loss_price, take_profit_price,
                                 true_spread, time_to_open,
                                 transaction_status, transaction_saldo,
                                 transaction_100zl_deal, signal_close_utc,
                                 calculation_start_utc, opened_at_utc)
                            VALUES
                                (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                 %s, NULL, NULL, %s, %s, %s)
                            """,
                            (
                                signal_id,
                                verifier_result.provider_id,
                                mode_name,
                                signal_direction,
                                mode_response["transaction"].lower(),
                                open_price,
                                mode_response["stop_loss"],
                                mode_response["take_profit"],
                                true_spread,
                                (
                                    None
                                    if has_insert_time_anchor
                                    else 0 if opened_immediately else None
                                ),
                                (
                                    "awaiting"
                                    if has_insert_time_anchor
                                    else (
                                        "in progress"
                                        if opened_immediately
                                        else "awaiting"
                                    )
                                ),
                                signal_close_db,
                                calculation_start_utc,
                                (
                                    None
                                    if has_insert_time_anchor
                                    else (
                                        signal_close_db
                                        if opened_immediately
                                        else None
                                    )
                                ),
                            ),
                        )
                        transaction_id = cursor.lastrowid
                        created_transaction_ids.append(transaction_id)
                        cursor.execute(
                            """
                            INSERT INTO ai_decisions
                                (transaction_id, prompt_id, prompt_version_id,
                                 provider_id,
                                 model_id, verified_at_utc, ai_name, ai_pts,
                                 ai_decision, ai_decision_reason_msg,
                                 ai_after_tramsaction_msg, `mode`)
                            VALUES
                                (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6),
                                 %s, %s, %s, %s, NULL, %s)
                            """,
                            (
                                transaction_id,
                                verifier_result.prompt_id or prompt_id,
                                verifier_result.prompt_version_id
                                or prompt_version_id,
                                verifier_result.provider_id,
                                verifier_result.model_id or verifier_result.ai_name,
                                verifier_result.ai_name,
                                mode_response["pts"],
                                (
                                    "accept"
                                    if mode_response["decision"] == "YES"
                                    else "decline"
                                ),
                                mode_response["reason_msg"],
                                mode_name,
                            ),
                        )
                        cursor.execute(
                            """
                            INSERT INTO prompts_revision
                                (full_prompt, ai_decision_id, ai_response)
                            VALUES (%s, %s, %s)
                            """,
                            (
                                verifier_result.full_prompt or full_prompt,
                                cursor.lastrowid,
                                verifier_result.response_text,
                            ),
                        )
                    if verifier_result.attempt_id is not None:
                        cursor.execute(
                            """
                            UPDATE ai_verification_attempts
                            SET status = 'succeeded',
                                verification_status = 'SUCCESS',
                                response_parsed = 1, decision_saved = 1,
                                completed_at_utc = UTC_TIMESTAMP(6),
                                error_type = NULL, error_message = NULL
                            WHERE id = %s
                            """,
                            (verifier_result.attempt_id,),
                        )
                transaction_tracker = (
                    self._transaction_tracker
                    if candle_source is CandleSource.IBKR
                    else TransactionTracker(candle_source)
                )
                if has_insert_time_anchor:
                    transaction_tracker.process_historical_candles(
                        cursor,
                        product,
                        calculation_start_utc.replace(tzinfo=timezone.utc),
                        require_start_candle=True,
                    )
                else:
                    transaction_tracker.process_historical_candles(
                        cursor, product, signal_close_utc
                    )
                # Backend: warianty nie mogą zablokować zapisu oryginalnej transakcji.
                TransactionVariantService().sync_new_transactions_safely(
                    cursor, created_transaction_ids
                )
                cursor.execute(
                    """
                    UPDATE ai_verification_jobs
                    SET status = 'completed', last_error = NULL,
                        last_error_type = NULL,
                        updated_at_utc = UTC_TIMESTAMP(6)
                    WHERE id = %s AND status = 'processing'
                    """,
                    (job_id,),
                )
                connection.commit()
            except (mysql.connector.Error, ValueError):
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def _mark_skipped(self, job_id: int, reason: str) -> None:
        """Kończy zadanie bez zapytania do modelu, gdy prompt nie jest aktywny."""
        self._update_job_status(job_id, "skipped", reason, None)

    def _mark_failed(
        self,
        job_id: int,
        reason: str,
        full_prompt: str | None,
        response_text: str | None,
        error_type: str,
    ) -> None:
        """Zapisuje błąd, a otrzymaną błędną odpowiedź zachowuje do diagnozy."""
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                if full_prompt is not None and response_text is not None:
                    cursor.execute(
                        """
                        INSERT INTO prompts_revision
                            (full_prompt, ai_decision_id, ai_response)
                        VALUES (%s, NULL, %s)
                        """,
                        (full_prompt, response_text),
                    )
                cursor.execute(
                    """
                    UPDATE ai_verification_jobs
                    SET status = 'failed', last_error = %s,
                        last_error_type = %s,
                        updated_at_utc = UTC_TIMESTAMP(6)
                    WHERE id = %s
                    """,
                    (reason[:4000], error_type, job_id),
                )
                connection.commit()
            except mysql.connector.Error:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def _update_job_status(
        self,
        job_id: int,
        status: str,
        reason: str,
        error_type: str | None,
    ) -> None:
        """Zapisuje końcowy status zadania i wyjaśnienie jego pominięcia."""
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    UPDATE ai_verification_jobs
                    SET status = %s, last_error = %s, last_error_type = %s,
                        updated_at_utc = UTC_TIMESTAMP(6)
                    WHERE id = %s
                    """,
                    (status, reason, error_type, job_id),
                )
                connection.commit()
            finally:
                cursor.close()
        finally:
            connection.close()


def _validate_mode_response(
    mode_name: str, response: dict[str, Any]
) -> dict[str, Any]:
    """Sprawdza kierunek, ceny, punktację i opis jednego trybu."""
    direction = response["transaction"]
    if not isinstance(direction, str) or direction not in {"LONG", "SHORT"}:
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieprawidłowy transaction."
        )
    open_price = _parse_decimal(response["open_price"], "open_price", mode_name)
    take_profit = _parse_decimal(
        response["take_profit"], "take_profit", mode_name
    )
    stop_loss = _parse_decimal(response["stop_loss"], "stop_loss", mode_name)
    if min(open_price, take_profit, stop_loss) <= 0:
        raise AIVerificationError(
            f"Wariant {mode_name} zawiera niedodatnią cenę."
        )
    if direction == "LONG" and not stop_loss < open_price < take_profit:
        raise AIVerificationError(
            f"Wariant {mode_name} ma niespójne ceny dla LONG."
        )
    if direction == "SHORT" and not take_profit < open_price < stop_loss:
        raise AIVerificationError(
            f"Wariant {mode_name} ma niespójne ceny dla SHORT."
        )

    points = response["pts"]
    if (
        isinstance(points, bool)
        or not isinstance(points, int)
        or not 1 <= points <= 100
    ):
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieprawidłowe pts; wymagany zakres to 1-100."
        )
    decision = response["decision"]
    if not isinstance(decision, str) or decision not in {"YES", "NO"}:
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieprawidłowe decision."
        )
    reason = response["reason_msg"]
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 250:
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieprawidłowy reason_msg."
        )
    return {
        "transaction": direction,
        "open_price": open_price,
        "take_profit": take_profit,
        "stop_loss": stop_loss,
        "pts": points,
        "decision": decision,
        "reason_msg": reason,
    }


def _parse_decimal(value: Any, field_name: str, mode_name: str) -> Decimal:
    """Odczytuje skończoną liczbę dziesiętną z odpowiedzi modelu."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieprawidłowe pole {field_name}."
        )
    try:
        parsed_value = Decimal(str(value))
    except InvalidOperation as error:
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieprawidłowe pole {field_name}."
        ) from error
    if not parsed_value.is_finite():
        raise AIVerificationError(
            f"Wariant {mode_name} ma nieskończone pole {field_name}."
        )
    normalized_value = parsed_value.normalize()
    decimal_exponent = normalized_value.as_tuple().exponent
    decimal_places = max(0, -decimal_exponent)
    integer_places = max(
        0, len(normalized_value.as_tuple().digits) + decimal_exponent
    )
    if decimal_places > 10 or integer_places > 10:
        raise AIVerificationError(
            f"Wariant {mode_name} przekracza precyzję pola {field_name}."
        )
    return parsed_value


def _parse_signal_parameters(value: Any) -> Any:
    """Dekoduje zapisany JSON sygnału i odrzuca błędne lub niedozwolone liczby."""
    if isinstance(value, dict):
        parameters = value
    elif isinstance(value, (str, bytes, bytearray)):
        try:
            parameters = json.loads(
                value,
                parse_constant=_reject_non_finite_json_number,
            )
        except (json.JSONDecodeError, ValueError) as error:
            raise AIVerificationError(
                "Parametry sygnału nie zawierają poprawnego JSON-u."
            ) from error
    else:
        raise AIVerificationError(
            "Parametry sygnału mają nieobsługiwany format."
        )
    if not isinstance(parameters, dict):
        raise AIVerificationError(
            "Parametry sygnału muszą być obiektem JSON."
        )
    return parameters


def _signal_datetime_to_utc(
    signal_datetime: datetime,
    signal_parameters: dict[str, Any] | None = None,
    source_timestamp: int | None = None,
) -> datetime:
    """Zwraca czas zamknięcia świecy sygnałowej w UTC.

    Args:
        signal_datetime: Czas sygnału zapisany w MySQL (czas polski).
        signal_parameters: Parametry sygnału; używane tylko bez
            ``source_timestamp``.
        source_timestamp: Epoka UTC otwarcia świecy źródłowej.

    Returns:
        Czas w UTC ze strefą.

    Raises:
        ValueError: Gdy znacznik czasu ma nieprawidłowy format.
    """
    signal_close = resolve_signal_close_utc(source_timestamp)
    if signal_close is not None:
        return signal_close
    if signal_parameters is not None and "timestamp" in signal_parameters:
        signal_timestamp = SignalPotentialCalculator._signal_timestamp(
            signal_parameters
        )
        return signal_timestamp.replace(tzinfo=timezone.utc)
    if signal_datetime.tzinfo is not None:
        return signal_datetime.astimezone(timezone.utc)
    return signal_datetime.replace(
        tzinfo=WARSAW_TIME_ZONE
    ).astimezone(timezone.utc)


def _reject_non_finite_json_number(value: str) -> None:
    """Uniemożliwia dekoderowi zaakceptowanie NaN i nieskończoności."""
    raise ValueError(f"Niedozwolona liczba JSON: {value}.")


if __name__ == "__main__":
    raise SystemExit(main())
