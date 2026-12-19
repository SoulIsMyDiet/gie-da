"""Testy jednostkowe odpowiedzi dostawców AI (bez rzeczywistych wywołań API).

Przykładowe odpowiedzi odtwarzają strukturę zaobserwowaną w prawdziwych
wywołaniach OpenRouter, Cloudflare Workers AI i Gemini.
"""

from __future__ import annotations

import json
import os
import socket
import sys
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError

import mysql.connector
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")

import app as market_data_api  # noqa: E402
from ai_verification import (  # noqa: E402
    AIVerificationError,
    AIVerificationRouter,
    AIVerificationWorker,
    GeminiGenerateContentClient,
    OpenAICompatibleChatClient,
    VerifierResult,
    resolve_verification_status,
    validate_verifier_response,
)

CONFIG_PATH = Path(__file__).resolve().parents[1] / "ai_verification_config.json"
DECISION_JSON = json.dumps(
    {
        mode: {
            "transaction": "LONG",
            "open_price": 24000,
            "take_profit": 24040,
            "stop_loss": 23980,
            "pts": 70,
            "decision": "YES",
            "reason_msg": "Momentum potwierdza kierunek.",
        }
        for mode in ("aggressive", "moderate")
    }
)


def _http_response(body: dict[str, Any] | str, status: int = 200) -> MagicMock:
    """Buduje odpowiedź HTTP zwracaną przez atrapę urlopen."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = status
    raw = body if isinstance(body, str) else json.dumps(body)
    response.read.return_value = raw.encode("utf-8")
    return response


def _openai_client(opener: Mock, **options: Any) -> OpenAICompatibleChatClient:
    """Tworzy klienta zgodnego z OpenAI (OpenRouter albo Cloudflare)."""
    return OpenAICompatibleChatClient(
        chat_completions_url="https://provider.test/v1/chat/completions",
        model="test-model",
        display_name="Model testowy",
        api_key_env="TEST_KEY",
        api_key="secret-key",
        opener=opener,
        **options,
    )


def _gemini_client(opener: Mock, **options: Any) -> GeminiGenerateContentClient:
    """Tworzy klienta Gemini z atrapą połączenia HTTP."""
    return GeminiGenerateContentClient(
        model="gemini-test",
        display_name="Gemini testowy",
        api_key_env="TEST_KEY",
        api_key="secret-key",
        opener=opener,
        **options,
    )


def _status_of(client: Any) -> str:
    """Wywołuje klienta i zwraca status, który zostałby zapisany w próbie."""
    with pytest.raises(AIVerificationError) as raised:
        client.complete("prompt")
    return resolve_verification_status(raised.value)


# --- OpenRouter / Cloudflare (format Chat Completions) ---------------------


def test_openrouter_response_with_reasoning_returns_only_the_content() -> None:
    """Pole reasoning nie może zastąpić ani zepsuć message.content."""
    opener = Mock(
        return_value=_http_response(
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": DECISION_JSON,
                            "reasoning": "długie rozumowanie",
                            "reasoning_details": [],
                        },
                    }
                ]
            }
        )
    )

    assert _openai_client(opener).complete("prompt") == DECISION_JSON


def test_cloudflare_response_with_reasoning_content_is_parsed() -> None:
    """Odpowiedź gpt-oss ma dodatkowe pola reasoning_content i annotations."""
    opener = Mock(
        return_value=_http_response(
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": DECISION_JSON,
                            "reasoning": "rozumowanie",
                            "reasoning_content": "rozumowanie",
                            "annotations": [],
                            "refusal": None,
                            "function_call": None,
                        },
                    }
                ],
                "usage": {"neurons": 20.5},
            }
        )
    )

    result = _openai_client(opener).complete("prompt")

    assert validate_verifier_response(result)["aggressive"]["decision"] == "YES"


@pytest.mark.parametrize(
    ("body", "expected_status"),
    [
        (
            {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": "", "reasoning": "myślę"},
                    }
                ]
            },
            "EMPTY_RESPONSE",
        ),
        (
            {"choices": [{"message": {"content": None}}]},
            "EMPTY_RESPONSE",
        ),
        ({"choices": []}, "EMPTY_RESPONSE"),
        ({"id": "x"}, "EMPTY_RESPONSE"),
        (
            {"choices": ["tekst zamiast obiektu"]},
            "PARSE_ERROR",
        ),
        (
            {"choices": [{"message": {"content": ["lista"]}}]},
            "PARSE_ERROR",
        ),
        (
            {"error": {"message": "model niedostępny"}},
            "PROVIDER_ERROR",
        ),
        (
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "", "refusal": "odmowa"},
                    }
                ]
            },
            "BLOCKED",
        ),
        (
            {
                "choices": [
                    {
                        "finish_reason": "content_filter",
                        "message": {"content": ""},
                    }
                ]
            },
            "BLOCKED",
        ),
        ("to nie jest JSON", "PARSE_ERROR"),
    ],
)
def test_openai_compatible_failures_get_distinct_statuses(
    body: dict[str, Any] | str, expected_status: str
) -> None:
    """Puste, wadliwe, błędne i zablokowane odpowiedzi nie są mieszane."""
    client = _openai_client(Mock(return_value=_http_response(body)))

    assert _status_of(client) == expected_status


def test_openai_compatible_request_carries_provider_specific_options() -> None:
    """Opcje reasoningu i limit tokenów trafiają do żądania."""
    opener = Mock(
        return_value=_http_response(
            {"choices": [{"message": {"content": "ok"}}]}
        )
    )
    client = _openai_client(
        opener,
        max_output_tokens=3000,
        request_timeout_seconds=60,
        request_options={"reasoning_effort": "low"},
    )

    client.complete("prompt")

    request = opener.call_args.args[0]
    payload = json.loads(request.data.decode("utf-8"))
    assert payload["max_tokens"] == 3000
    assert payload["reasoning_effort"] == "low"
    assert payload["model"] == "test-model"
    assert opener.call_args.kwargs["timeout"] == 60
    assert request.get_header("Authorization") == "Bearer secret-key"


# --- Gemini ----------------------------------------------------------------


def test_gemini_ignores_thought_parts_and_returns_answer_text() -> None:
    """Tekst "myślenia" nie może zostać potraktowany jako decyzja."""
    opener = Mock(
        return_value=_http_response(
            {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"text": "rozumowanie", "thought": True},
                                {"text": DECISION_JSON},
                            ]
                        },
                    }
                ],
                "usageMetadata": {"thoughtsTokenCount": 696},
            }
        )
    )

    assert _gemini_client(opener).complete("prompt") == DECISION_JSON


@pytest.mark.parametrize(
    ("body", "expected_status"),
    [
        (
            {"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []},
            "BLOCKED",
        ),
        (
            {
                "candidates": [
                    {"finishReason": "SAFETY", "content": {"parts": []}}
                ]
            },
            "BLOCKED",
        ),
        ({"candidates": []}, "EMPTY_RESPONSE"),
        (
            {
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"thought": True, "text": "x"}]},
                    }
                ]
            },
            "EMPTY_RESPONSE",
        ),
        (
            {"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}]},
            "EMPTY_RESPONSE",
        ),
        (
            {"candidates": [{"finishReason": "STOP"}]},
            "PARSE_ERROR",
        ),
        (
            {"error": {"code": 400, "message": "zły argument"}},
            "PROVIDER_ERROR",
        ),
    ],
)
def test_gemini_failures_get_distinct_statuses(
    body: dict[str, Any], expected_status: str
) -> None:
    """Rozróżnia blokadę, pustą odpowiedź, błąd formatu i błąd dostawcy."""
    client = _gemini_client(Mock(return_value=_http_response(body)))

    assert _status_of(client) == expected_status


def test_gemini_uses_configured_token_budget_and_timeout() -> None:
    """Limit tokenów obejmuje myślenie, a timeout jest per dostawca."""
    opener = Mock(
        return_value=_http_response(
            {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
        )
    )
    client = _gemini_client(
        opener, max_output_tokens=3000, request_timeout_seconds=90
    )

    client.complete("prompt")

    payload = json.loads(opener.call_args.args[0].data.decode("utf-8"))
    assert payload["generationConfig"]["maxOutputTokens"] == 3000
    assert opener.call_args.kwargs["timeout"] == 90


# --- Błędy transportu wspólne dla dostawców --------------------------------


def _http_error(code: int) -> HTTPError:
    """Tworzy HTTPError z treścią zawierającą klucz, który trzeba ukryć."""
    return HTTPError(
        "https://provider.test",
        code,
        "błąd",
        {},
        BytesIO(b'{"error":{"message":"secret-key odrzucony"}}'),
    )


@pytest.mark.parametrize("factory", [_openai_client, _gemini_client])
@pytest.mark.parametrize(
    ("failure", "expected_status", "expected_type"),
    [
        (_http_error(429), "RATE_LIMIT", "rate_limit"),
        (_http_error(401), "AUTH_ERROR", "authentication_error"),
        (_http_error(403), "AUTH_ERROR", "authentication_error"),
        (_http_error(503), "HTTP_ERROR", "provider_error"),
        (_http_error(500), "HTTP_ERROR", "provider_error"),
        (socket.timeout("timed out"), "TIMEOUT", "timeout"),
        (URLError(socket.timeout("timed out")), "TIMEOUT", "timeout"),
        (URLError("nie ma sieci"), "CONNECTION_ERROR", "connection_error"),
        (ConnectionResetError("reset"), "CONNECTION_ERROR", "connection_error"),
    ],
)
def test_transport_failures_are_classified_and_hide_the_api_key(
    factory: Any,
    failure: BaseException,
    expected_status: str,
    expected_type: str,
) -> None:
    """Każdy błąd transportu ma jeden status i nie ujawnia klucza API."""
    client = factory(Mock(side_effect=failure))

    with pytest.raises(AIVerificationError) as raised:
        client.complete("prompt")

    assert resolve_verification_status(raised.value) == expected_status
    assert raised.value.error_type == expected_type
    diagnostics = client.last_request_diagnostics
    assert "secret-key" not in str(raised.value)
    assert "secret-key" not in (diagnostics.response_body or "")
    if isinstance(failure, HTTPError):
        assert diagnostics.http_status == failure.code


def test_missing_api_key_is_reported_without_sending_a_request() -> None:
    """Brak klucza nie wykonuje żądania i nie jest mylony z odmową decyzji."""
    opener = Mock()
    client = OpenAICompatibleChatClient(
        chat_completions_url="https://provider.test/v1/chat/completions",
        model="m",
        display_name="Model",
        api_key_env="NIEISTNIEJACA_ZMIENNA",
        api_key="",
        opener=opener,
    )

    with pytest.raises(AIVerificationError) as raised:
        client.complete("prompt")

    assert raised.value.error_type == "configuration_error"
    opener.assert_not_called()


# --- Konfiguracja i rotacja ------------------------------------------------


def test_production_config_limits_reasoning_for_openrouter_and_cloudflare() -> None:
    """Regresja: reasoning nie może zużyć całego limitu tokenów odpowiedzi."""
    router = AIVerificationRouter(CONFIG_PATH)
    openrouter = router.client_for_provider("openrouter")
    cloudflare = router.client_for_provider("cloudflare")
    gemini = router.client_for_provider("gemini")

    assert openrouter._request_options == {"reasoning": {"enabled": False}}
    assert cloudflare._request_options == {"reasoning_effort": "low"}
    assert cloudflare.max_output_tokens >= 2000
    assert gemini.max_output_tokens >= 2000
    assert gemini.request_timeout_seconds >= 60


def test_claude_stays_outside_global_rotation_and_usdmxn_route_is_kept() -> None:
    """Claude pozostaje niezależnym weryfikatorem USD/MXN."""
    router = AIVerificationRouter(CONFIG_PATH)

    assert router.round_robin_provider_ids == (
        "groq",
        "gemini",
        "openrouter",
        "cloudflare",
    )
    assert router.provider_ids_for("USD/MXN") == ("claude_sonnet55",)
    assert [
        provider_id
        for provider_id, _client in router.supplemental_clients_for("USD/MXN")
    ] == ["claude_sonnet55"]
    assert router.supplemental_clients_for("DAX") == ()


def test_config_rejects_request_options_overriding_the_model(
    tmp_path: Path,
) -> None:
    """request_options nie może podmienić modelu ani treści promptu."""
    configuration = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    configuration["providers"]["openrouter"]["request_options"] = {
        "model": "inny"
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(configuration), encoding="utf-8")

    with pytest.raises(AIVerificationError):
        AIVerificationRouter(path)


# --- Worker: statusy, brak failover, brak fałszywych decyzji ---------------


def _worker() -> AIVerificationWorker:
    """Tworzy workera z atrapami zapisu prób w bazie."""
    worker = AIVerificationWorker(
        SimpleNamespace(database_settings={}), transaction_tracker=Mock()
    )
    worker._start_attempt = Mock(return_value=5)
    worker._update_attempt_status = Mock()
    return worker


def test_transient_503_is_retried_once_with_the_same_provider() -> None:
    """Przejściowe 503 jest powtarzane u tego samego dostawcy, bez failover."""
    opener = Mock(
        side_effect=[
            _http_error(503),
            _http_response({"candidates": [{"content": {"parts": [{"text": DECISION_JSON}]}}]}),
        ]
    )
    client = _gemini_client(opener)
    worker = _worker()

    with patch("ai_verification.time.sleep") as sleep:
        results = worker._request_verifier_results(
            1, 2, (("gemini", client),), "prompt"
        )

    assert [result.provider_id for result in results] == ["gemini"]
    assert opener.call_count == 2
    sleep.assert_called_once()


@pytest.mark.parametrize("code", [429, 401, 500])
def test_other_http_errors_are_not_retried(code: int) -> None:
    """Limit, autoryzacja i błąd 500 nie powtarzają żądania."""
    opener = Mock(side_effect=_http_error(code))
    worker = _worker()

    with pytest.raises(AIVerificationError):
        worker._request_verifier_results(
            1, 2, (("openrouter", _openai_client(opener)),), "prompt"
        )

    assert opener.call_count == 1


def test_failed_provider_call_never_becomes_a_decline_decision() -> None:
    """Błąd API zapisuje status próby, a nie decyzję w transakcjach."""
    client = _openai_client(
        Mock(
            return_value=_http_response(
                {"choices": [{"finish_reason": "length", "message": {"content": ""}}]}
            )
        )
    )
    router = Mock()
    router.client_for_provider.return_value = client
    router.supplemental_clients_for.return_value = ()
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=router, transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = Mock(
        side_effect=lambda _algorithm, ids: {i: (7, 12, "Prompt.") for i in ids}
    )
    worker._start_attempt = Mock(return_value=22)
    worker._update_attempt_status = Mock()
    worker._save_success = Mock()
    worker._mark_failed = Mock()

    worker._process_job(
        (
            1,
            2,
            "DAX",
            datetime(2026, 11, 17, 13, 0),
            Decimal("24000"),
            "long",
            "strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
            "openrouter",
        )
    )

    worker._save_success.assert_not_called()
    router.client_for_provider.assert_called_once_with("openrouter")
    router.clients_for.assert_not_called()
    assert worker._update_attempt_status.call_args.kwargs[
        "verification_status"
    ] == "EMPTY_RESPONSE"
    assert worker._mark_failed.call_args.args[-1] == "invalid_response"


def test_successful_response_records_http_status_and_parse_flag() -> None:
    """Poprawna odpowiedź zapisuje kod HTTP i flagę sparsowania."""
    client = _openai_client(
        Mock(
            return_value=_http_response(
                {"choices": [{"message": {"content": DECISION_JSON}}]}
            )
        )
    )
    worker = _worker()

    results = worker._request_verifier_results(
        1, 2, (("cloudflare", client),), "prompt"
    )

    assert results[0].provider_id == "cloudflare"
    worker._update_attempt_status.assert_called_once_with(
        5, "response_received", http_status=200, response_parsed=True
    )


def test_database_error_after_response_is_marked_as_db_error() -> None:
    """Błąd zapisu decyzji dostaje DB_ERROR, a nie status błędu dostawcy."""
    response = validate_verifier_response(DECISION_JSON)
    result = VerifierResult(
        provider_id="gemini",
        ai_name="Gemini testowy",
        response=response,
        response_text=DECISION_JSON,
        model_id="gemini-test",
        attempt_id=41,
    )
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=Mock(), transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = Mock(
        side_effect=lambda _algorithm, ids: {i: (7, 12, "Prompt.") for i in ids}
    )
    worker._request_verifier_results = Mock(return_value=(result,))
    worker._save_success = Mock(side_effect=mysql.connector.Error("awaria"))
    worker._mark_attempts_failed = Mock()
    worker._mark_failed = Mock()
    worker._router.client_for_provider.return_value = Mock(model_id="m")
    worker._router.supplemental_clients_for.return_value = ()

    worker._process_job(
        (
            1,
            2,
            "DAX",
            datetime(2026, 11, 17, 13, 0),
            Decimal("24000"),
            "long",
            "strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
            "gemini",
        )
    )

    args = worker._mark_attempts_failed.call_args.args
    assert args[0] == (41,)
    assert args[1] == "database_error"
    assert args[3] == "DB_ERROR"


def test_status_resolution_covers_every_required_category() -> None:
    """Mapowanie błędów na statusy jest jednoznaczne i kompletne."""
    cases = {
        AIVerificationError("x", "rate_limit"): "RATE_LIMIT",
        AIVerificationError("x", "authentication_error"): "AUTH_ERROR",
        AIVerificationError("x", "timeout"): "TIMEOUT",
        AIVerificationError("x", "connection_error"): "CONNECTION_ERROR",
        AIVerificationError("x", "parse_error"): "PARSE_ERROR",
        AIVerificationError("x", "provider_error"): "PROVIDER_ERROR",
        AIVerificationError("x", "database_error"): "DB_ERROR",
        AIVerificationError("x", "invalid_response", "BLOCKED"): "BLOCKED",
        AIVerificationError("x", "invalid_response", "EMPTY_RESPONSE"): (
            "EMPTY_RESPONSE"
        ),
    }
    for error, expected_status in cases.items():
        assert resolve_verification_status(error) == expected_status
    assert resolve_verification_status(mysql.connector.Error("x")) == "DB_ERROR"


# --- Widok Transakcje ------------------------------------------------------


def test_transaction_report_shows_the_name_stored_with_each_decision() -> None:
    """Kolumna dostawcy czyta ai_decisions.ai_name, bez mapowania na Qwen."""
    column = market_data_api.TRANSACTION_REPORT_COLUMNS["ai_name"]

    assert column["expression"] == "ad.ai_name"
    assert column["filter"] == "exact"
