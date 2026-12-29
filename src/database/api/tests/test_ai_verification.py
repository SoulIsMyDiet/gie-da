"""Testy kontraktu odpowiedzi i kontekstu wysyłanego do weryfikatora AI."""

from __future__ import annotations

import json
import os
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")

import app as market_data_api  # noqa: E402
from ai_verification import (  # noqa: E402
    AIVerificationWorker,
    AIVerificationError,
    AIVerificationRouter,
    AnthropicMessagesClient,
    GeminiGenerateContentClient,
    GroqChatClient,
    MODEL_DISPLAY_NAME,
    OpenAICompatibleChatClient,
    ProviderRequestDiagnostics,
    VerifierResult,
    _signal_datetime_to_utc,
    assemble_verifier_prompt,
    run_provider_diagnostic,
    validate_verifier_response,
)
from candle_prompt_context import (  # noqa: E402
    CandlePromptContextBuilder,
    PromptContextError,
)
from strategy_context_registry import load_strategy_context_registry  # noqa: E402
from prompt_templates import INITIAL_SIGNAL_REVIEW_PROMPT  # noqa: E402


def _prompts_for_all(prompt_text: str) -> Mock:
    """Zwraca atrapę przypisań: każdy dostawca ma ten sam prompt (7, 12)."""
    return Mock(
        side_effect=lambda _algorithm, provider_ids: {
            provider_id: (7, 12, prompt_text) for provider_id in provider_ids
        }
    )


def _valid_response() -> dict[str, object]:
    """Tworzy małą odpowiedź przykładową zgodną ze schematem weryfikatora."""
    variant = {
        "transaction": "LONG",
        "open_price": 17.102,
        "take_profit": 17.125,
        "stop_loss": 17.085,
        "pts": 72,
        "decision": "YES",
        "reason_msg": "M1 i M5 potwierdzają kierunek.",
    }
    return {
        "aggressive": variant.copy(),
        "moderate": variant.copy(),
    }


def _history(count: int = 200) -> list[dict[str, object]]:
    """Buduje uporządkowany zestaw świec M1 bez użycia floatów."""
    start = 1_800_000_000 - (1_800_000_000 % 60)
    history = []
    for index in range(count):
        price = Decimal("100") + Decimal(index) / Decimal("1000")
        history.append(
            {
                "timestamp_utc": start + index * 60,
                "open": str(price),
                "high": str(price + Decimal("0.01")),
                "low": str(price - Decimal("0.01")),
                "close": str(price + Decimal("0.005")),
                "gap_before": False,
            }
        )
    return history


def test_signal_verification_trigger_uses_matching_algorithm_collation() -> None:
    """Chroni zapis sygnału przed konfliktem kolacji w wyzwalaczu MySQL."""
    cursor = Mock()
    cursor.fetchone.return_value = ("calculation_start_utc",)

    with (
        patch.object(
            market_data_api.MarketDataRepository,
            "_migrate_ai_decisions_prompt_id",
        ),
        patch.object(
            market_data_api.MarketDataRepository,
            "_migrate_ai_decisions_prompt_version_id",
        ),
        patch.object(
            market_data_api.transaction_variant_repository,
            "ensure_schema",
        ),
        patch.object(
            market_data_api.MarketDataRepository,
            "_migrate_transactions_verifier_schema",
        ),
        patch.object(
            market_data_api.MarketDataRepository,
            "_migrate_ai_verification_metadata",
        ),
        patch.object(
            market_data_api.MarketDataRepository,
            "_migrate_ai_verification_attempt_diagnostics",
        ),
    ):
        market_data_api.MarketDataRepository._initialize_ai_verification_schema(
            cursor
        )

    trigger_statement = next(
        execution.args[0]
        for execution in cursor.execute.call_args_list
        if execution.args[0].lstrip().startswith("CREATE TRIGGER")
    )
    normalized_statement = " ".join(trigger_statement.split())
    assert (
        "signal_algorithm.name = NEW.algorithm_name "
        "COLLATE utf8mb4_unicode_ci"
    ) in normalized_statement


class _MemoryCursor:
    """Imituje identyfikatory INSERT bez połączenia z bazą MySQL."""

    def __init__(self, fetchone_results: tuple[object, ...] = ()) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.lastrowid = 0
        self.fetchone_results = list(fetchone_results)

    def execute(
        self, query: str, parameters: tuple[object, ...] = ()
    ) -> None:
        self.calls.append((query, parameters))
        if query.lstrip().startswith("INSERT"):
            self.lastrowid += 1

    def fetchall(self) -> list[tuple[object, ...]]:
        return []

    def fetchone(self) -> object:
        if not self.fetchone_results:
            return None
        return self.fetchone_results.pop(0)

    def close(self) -> None:
        return None


class _RotationMemoryDatabase:
    """Imituje blokadę rotacji i trwały status zadań w testach współbieżności."""

    def __init__(self, jobs: list[dict[str, object]], next_index: int = 0):
        self.jobs = jobs
        self.next_index = next_index
        self.lock = Lock()

    def connect(self, **_settings):
        """Tworzy połączenie testowe współdzielące kolejkę i licznik."""
        return _RotationMemoryConnection(self)


class _RotationMemoryConnection:
    """Udostępnia transakcję pamięciową do testów przydziału."""

    def __init__(self, database: _RotationMemoryDatabase):
        self.database = database
        self.locked = False

    def cursor(self):
        """Zwraca kursor obsługujący zapytania kolejki weryfikacji."""
        return _RotationMemoryCursor(self)

    def start_transaction(self):
        """Rozpoczyna transakcję testową."""
        return None

    def commit(self):
        """Zwalnia blokadę po zatwierdzeniu przydziału."""
        self._release_lock()

    def rollback(self):
        """Zwalnia blokadę po wycofaniu przydziału."""
        self._release_lock()

    def close(self):
        """Zwalnia ewentualną blokadę przy zamykaniu połączenia."""
        self._release_lock()

    def _release_lock(self):
        """Kończy sekcję krytyczną tylko dla transakcji, która ją uzyskała."""
        if self.locked:
            self.database.lock.release()
            self.locked = False


class _RotationMemoryCursor:
    """Obsługuje minimalny zestaw zapytań używany przez przydział rotacji."""

    def __init__(self, connection: _RotationMemoryConnection):
        self.connection = connection
        self.result = None

    def execute(self, query: str, parameters=()):
        """Wykonuje zapytanie kolejki na współdzielonym stanie testowym."""
        database = self.connection.database
        if "SELECT next_provider_index" in query:
            assert "FOR UPDATE" in query.upper()
            database.lock.acquire()
            self.connection.locked = True
            self.result = (database.next_index,)
        elif "FROM ai_verification_jobs AS j" in query:
            assert "FOR UPDATE" in query.upper()
            pending_jobs = [
                job for job in database.jobs if job["status"] == "pending"
            ]
            pending_jobs.sort(key=lambda job: job["signal_id"])
            if not pending_jobs:
                self.result = None
            else:
                job = pending_jobs[0]
                self.result = (
                    job["job_id"],
                    job["signal_id"],
                    job["product"],
                    job["signal_datetime"],
                    job["price"],
                    job["direction"],
                    job["algorithm"],
                    job["parameters"],
                    job["source_timestamp"],
                    job["assigned_provider_id"],
                )
        elif "UPDATE ai_verification_rotation" in query:
            database.next_index = parameters[0]
        elif "UPDATE ai_verification_jobs" in query:
            if "assigned_provider_id = %s" in query:
                provider_id, job_id = parameters
                job = next(item for item in database.jobs if item["job_id"] == job_id)
                job["assigned_provider_id"] = provider_id
                job["status"] = "processing"
            else:
                job_id = parameters[0]
                job = next(item for item in database.jobs if item["job_id"] == job_id)
                job["status"] = "processing"
        else:
            raise AssertionError(f"Nieobsługiwane zapytanie: {query}")

    def fetchone(self):
        """Zwraca pojedynczy wiersz ostatniego zapytania."""
        return self.result

    def close(self):
        """Kończy korzystanie z kursora."""
        return None


def test_validator_accepts_both_modes_and_preserves_decimal_values() -> None:
    """Parsuje warianty agresywny i umiarkowany bez utraty precyzji cen."""
    validated = validate_verifier_response(
        json.dumps(_valid_response(), ensure_ascii=False)
    )

    assert set(validated) == {"aggressive", "moderate"}
    assert validated["aggressive"]["open_price"] == Decimal("17.102")
    assert validated["moderate"]["decision"] == "YES"


def test_validator_rejects_a_model_name_returned_in_the_json() -> None:
    """Nie przyjmuje llm_name w JSON-ie, bo nazwę ustala konfiguracja kodu."""
    response = _valid_response()
    response["llm_name"] = "Dodatkowy model"

    with pytest.raises(AIVerificationError, match="wyłącznie aggressive i moderate"):
        validate_verifier_response(json.dumps(response, ensure_ascii=False))


@pytest.mark.parametrize(
    "change",
    [
        lambda value: value.pop("moderate"),
        lambda value: value["aggressive"].update(pts=101),
        lambda value: value["aggressive"].update(take_profit=17.100),
        lambda value: value["aggressive"].update(reason_msg="x" * 251),
    ],
)
def test_validator_rejects_invalid_response_shapes(change) -> None:
    """Odrzuca niekompletną odpowiedź i błędne wartości."""
    response = _valid_response()
    change(response)

    with pytest.raises(AIVerificationError):
        validate_verifier_response(json.dumps(response))


def test_validator_rejects_non_finite_json_values() -> None:
    """Nie akceptuje NaN, mimo że standardowy dekoder Pythona go dopuszcza."""
    response = json.dumps(_valid_response()).replace(
        '"open_price": 17.102', '"open_price": NaN'
    )

    with pytest.raises(AIVerificationError):
        validate_verifier_response(response)


def test_prompt_replaces_only_the_named_variables() -> None:
    """Podstawia dane w szablonie i pozostawia pozostały tekst bez zmian."""
    prompt = assemble_verifier_prompt(
        "P=<parametry_algorytmu>; C=<kontekst_algorytmu>; H=<historia_świec>",
        {"ema": 12},
        "Opis strategii",
        '{"M1":[]}',
    )

    assert '"ema": 12' in prompt
    assert "Opis strategii" in prompt
    assert '{"M1":[]}' in prompt


def test_seed_prompt_does_not_spend_tokens_on_the_model_name() -> None:
    """Pozostawia identyfikację modelu kodowi i zachowuje zmienne promptu."""
    assert "llm_name" not in INITIAL_SIGNAL_REVIEW_PROMPT
    assert "spread_confidence" not in INITIAL_SIGNAL_REVIEW_PROMPT
    assert '"spread"' not in INITIAL_SIGNAL_REVIEW_PROMPT
    assert "<parametry_algorytmu>" in INITIAL_SIGNAL_REVIEW_PROMPT
    assert "<kontekst_algorytmu>" in INITIAL_SIGNAL_REVIEW_PROMPT
    assert "<historia_świec>" in INITIAL_SIGNAL_REVIEW_PROMPT


def test_groq_client_reports_missing_key_without_sending_a_request() -> None:
    """Brak klucza API kończy się czytelnym błędem bez połączenia sieciowego."""
    client = GroqChatClient(api_key="", opener=lambda *_args, **_kwargs: None)

    with pytest.raises(AIVerificationError, match="GROK_API_KEY"):
        client.complete("prompt")


def test_groq_client_uses_the_desktop_user_agent() -> None:
    """Identyfikuje klienta tak samo jak działający klient sentencji dnia."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = (
        b'{"choices":[{"message":{"content":"Odpowiedz"}}]}'
    )
    opener = Mock(return_value=response)
    client = GroqChatClient(api_key="test-key", opener=opener)

    assert client.complete("prompt") == "Odpowiedz"
    request = opener.call_args.args[0]
    assert request.get_header("User-agent") == "gie-da/1.0"


@pytest.mark.parametrize(
    ("diagnostic", "max_output_tokens"),
    [(False, 900), (True, 128)],
)
def test_gemini_client_uses_native_generate_content_request(
    diagnostic: bool, max_output_tokens: int
) -> None:
    """Wysyła prompt w formacie Gemini i odczytuje parts z odpowiedzi."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = (
        b'{"candidates":[{"content":{"parts":[{"text":"Odpowiedz"}]}}]}'
    )
    opener = Mock(return_value=response)
    client = GeminiGenerateContentClient(
        model="gemini-test",
        display_name="Gemini testowy",
        api_key_env="GEMINI_API_KEY",
        api_key="test-key",
        opener=opener,
    )

    assert client.complete("prompt", diagnostic=diagnostic) == "Odpowiedz"
    request = opener.call_args.args[0]
    request_body = json.loads(request.data.decode("utf-8"))
    assert request.full_url.endswith("/gemini-test:generateContent")
    assert request.get_header("X-goog-api-key") == "test-key"
    assert request_body["contents"] == [
        {"role": "user", "parts": [{"text": "prompt"}]}
    ]
    expected_generation_config: dict[str, Any] = {
        "maxOutputTokens": max_output_tokens,
        "responseMimeType": "application/json",
    }
    if diagnostic:
        expected_generation_config["thinkingConfig"] = {"thinkingLevel": "low"}
    assert request_body["generationConfig"] == expected_generation_config


def test_gemini_client_reports_prompt_block_reason() -> None:
    """Rozpoznaje blokadę promptu zamiast raportować pustą odpowiedź."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = 200
    response.read.return_value = (
        b'{"promptFeedback":{"blockReason":"SAFETY"},"candidates":[]}'
    )
    client = GeminiGenerateContentClient(
        model="gemini-test",
        display_name="Gemini testowy",
        api_key_env="GEMINI_API_KEY",
        api_key="test-key",
        opener=Mock(return_value=response),
    )

    with pytest.raises(AIVerificationError, match="blockReason=SAFETY"):
        client.complete("prompt")

    assert client.last_request_diagnostics is not None
    assert client.last_request_diagnostics.http_status == 200
    assert client.last_request_diagnostics.response_json["promptFeedback"][
        "blockReason"
    ] == "SAFETY"


def test_provider_diagnostic_uses_a_client_without_the_verification_worker() -> None:
    """Testuje klienta bez dotykania kolejki lub tabeli decyzji."""
    diagnostics = ProviderRequestDiagnostics(
        provider_name="OpenRouter testowy",
        model_id="small-model",
        endpoint="https://provider.example/v1/chat/completions",
        started_at_utc="2026-12-17T00:00:00+00:00",
        completed_at_utc="2026-12-17T00:00:01+00:00",
        elapsed_ms=1000,
        http_status=200,
        response_json={"choices": [{"message": {"content": '{"ok": true}'}}]},
    )
    client = Mock()
    client.display_name = "OpenRouter testowy"
    client.model_id = "small-model"
    client._endpoint = diagnostics.endpoint
    client.last_request_diagnostics = diagnostics
    client.complete.return_value = '{"ok": true}'
    router = Mock()
    router.configured_provider_ids = ("openrouter",)
    router.client_for_provider.return_value = client

    result = run_provider_diagnostic("openrouter", router)

    assert result["parse_ok"] is True
    assert result["http_status"] == 200
    assert result["response_time_ms"] == 1000
    assert result["parsed_json"] == {"ok": True}
    router.client_for_provider.assert_called_once_with("openrouter")
    client.complete.assert_called_once()
    assert client.complete.call_args.kwargs == {"diagnostic": True}


@pytest.mark.parametrize(
    ("exception", "error_type"),
    [
        (HTTPError("https://provider.test", 429, "limit", {}, None), "rate_limit"),
        (HTTPError("https://provider.test", 401, "auth", {}, None), "authentication_error"),
        (URLError(socket.timeout("late")), "timeout"),
        (URLError(OSError("offline test-key")), "connection_error"),
    ],
)
def test_groq_client_classifies_api_and_network_failures(
    exception: Exception, error_type: str
) -> None:
    """Rozpoznaje limity, autoryzację, timeout i błąd połączenia."""
    client = GroqChatClient(
        api_key="test-key",
        opener=Mock(side_effect=exception),
    )

    with pytest.raises(AIVerificationError) as raised:
        client.complete("prompt")

    assert raised.value.error_type == error_type
    assert "test-key" not in str(raised.value)


def test_groq_client_classifies_malformed_provider_response() -> None:
    """Odróżnia wadliwą odpowiedź HTTP od błędu parsowania decyzji."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = b'{"unexpected":true}'
    client = GroqChatClient(
        api_key="test-key", opener=Mock(return_value=response)
    )

    with pytest.raises(AIVerificationError) as raised:
        client.complete("prompt")

    assert raised.value.error_type == "invalid_response"


def test_invalid_model_json_is_recorded_as_a_parse_failure() -> None:
    """Odróżnia poprawny transport API od niepoprawnego JSON-u modelu."""
    client = Mock()
    client.display_name = "Model testowy"
    client.model_id = "test-model"
    client.complete.return_value = "to nie jest JSON"
    worker = AIVerificationWorker(SimpleNamespace(database_settings={}))
    worker._start_attempt = Mock(return_value=13)
    worker._update_attempt_status = Mock()

    with pytest.raises(AIVerificationError) as raised:
        worker._request_verifier_results(
            4, 8, (("test-provider", client),), "prompt"
        )

    assert raised.value.error_type == "parse_error"
    worker._update_attempt_status.assert_called_once_with(
        13,
        "failed",
        "parse_error",
        str(raised.value),
        verification_status="PARSE_ERROR",
        http_status=None,
    )


def test_http_429_keeps_the_signal_on_its_assigned_provider() -> None:
    """Błąd limitu zapisuje failed i nie uruchamia innego dostawcy."""
    rate_limit = HTTPError(
        "https://provider.test", 429, "limit", {}, None
    )
    groq_client = GroqChatClient(
        api_key="test-key", opener=Mock(side_effect=rate_limit)
    )
    router = Mock()
    router.client_for_provider.return_value = groq_client
    router.supplemental_clients_for.return_value = ()
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=router, transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = _prompts_for_all("Sprawdź sygnał.")
    worker._start_attempt = Mock(return_value=22)
    worker._update_attempt_status = Mock()
    worker._mark_failed = Mock()

    worker._process_job(
        (
            1,
            2,
            "BTC/USD",
            datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"),
            "long",
            "test-strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
            "groq",
        )
    )

    assert router.client_for_provider.call_args.args == ("groq",)
    router.supplemental_clients_for.assert_called_once_with("BTC/USD")
    router.clients_for.assert_not_called()
    worker._update_attempt_status.assert_called_once_with(
        22,
        "failed",
        "rate_limit",
        "Groq przekroczył limit żądań (HTTP 429).",
        verification_status="RATE_LIMIT",
        http_status=429,
    )
    assert worker._mark_failed.call_args.args[-1] == "rate_limit"


def test_router_supports_multiple_models_for_one_instrument(
    tmp_path: Path,
) -> None:
    """Zwraca wszystkie modele przypisane do instrumentu w kolejności z pliku."""
    config_path = tmp_path / "ai_verification_config.json"
    config_path.write_text(
        json.dumps(
            {
                "default_provider": "groq",
                "round_robin_providers": ["groq", "secondary"],
                "instrument_routes": {
                    "USD/MXN": ["secondary", "groq"]
                },
                "providers": {
                    "groq": {"type": "groq"},
                    "secondary": {
                        "type": "openai_compatible",
                        "chat_completions_url": (
                            "https://provider.example/v1/chat/completions"
                        ),
                        "model": "small-model",
                        "display_name": "Dodatkowy model",
                        "api_key_env": "SECONDARY_LLM_API_KEY",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    router = AIVerificationRouter(config_path)

    assert router.provider_ids_for("USD/MXN") == ("secondary", "groq")
    assert router.provider_ids_for("USD/JPY") == ("groq",)
    assert router.round_robin_provider_ids == ("groq", "secondary")
    clients = router.clients_for("USD/MXN")
    assert isinstance(clients[0][1], OpenAICompatibleChatClient)
    assert isinstance(clients[1][1], GroqChatClient)
    assert router.clients_for("USD/MXN") == clients


def test_router_keeps_claude_as_a_usdmxn_supplement_to_global_rotation() -> None:
    """Pozostawia Claude jako dodatkową weryfikację niezależną od cyklu."""
    router = AIVerificationRouter(
        Path(__file__).resolve().parents[1]
        / "ai_verification_config.json"
    )

    assert router.provider_ids_for("USD/MXN") == ("claude_sonnet55",)
    assert router.provider_ids_for("USD/JPY") == ("groq",)
    assert router.round_robin_provider_ids == (
        "groq",
        "gemini",
        "openrouter",
        "cloudflare",
    )
    claude_client = router.supplemental_clients_for("USD/MXN")[0][1]
    assert isinstance(claude_client, AnthropicMessagesClient)
    assert claude_client.model_id == "claude-sonnet-5-6"
    assert claude_client.display_name == "Claude Sonnet 5.6 (Anthropic)"


def test_provider_config_uses_requested_models_and_service_endpoints() -> None:
    """Tworzy natywny adapter Gemini i właściwe adaptery chat completions."""
    router = AIVerificationRouter(
        Path(__file__).resolve().parents[1]
        / "ai_verification_config.json"
    )
    gemini = router.client_for_provider("gemini")
    openrouter = router.client_for_provider("openrouter")
    cloudflare = router.client_for_provider("cloudflare")

    assert isinstance(gemini, GeminiGenerateContentClient)
    assert gemini.model_id == "gemini-3.1-flash-lite"
    assert gemini._api_key_env == "GEMINI_API_KEY"
    assert isinstance(openrouter, OpenAICompatibleChatClient)
    assert openrouter.model_id == "nvidia/nemotron-3.5-lightning:free"
    assert openrouter._chat_completions_url == (
        "https://openrouter.ai/api/v1/chat/completions"
    )
    assert openrouter._api_key_env == "OPENROUTER_API_KEY"
    assert isinstance(cloudflare, OpenAICompatibleChatClient)
    assert cloudflare.model_id == "@cf/openai/gpt-oss-120b"
    assert cloudflare._chat_completions_url == (
        "https://api.cloudflare.com/client/v4/accounts/"
        "2438afeb6157514dc909a7618322a8fc/ai/v1/chat/completions"
    )
    assert cloudflare._api_key_env == "CLAUDEFLARE_API_KEY"


def _rotation_job(
    job_id: int,
    signal_id: int,
    product: str,
    algorithm: str,
    assigned_provider_id: str | None = None,
) -> dict[str, object]:
    """Tworzy wiersz sygnału dla testowej kolejki globalnej."""
    return {
        "job_id": job_id,
        "signal_id": signal_id,
        "product": product,
        "signal_datetime": datetime(2026, 11, 17, 13, 0),
        "price": Decimal("17.102"),
        "direction": "long",
        "algorithm": algorithm,
        "parameters": "{}",
        "source_timestamp": 1_800_000_000,
        "assigned_provider_id": assigned_provider_id,
        "status": "pending",
    }


def _rotation_worker(providers: tuple[str, ...]) -> AIVerificationWorker:
    """Tworzy worker z kolejnością dostawców kontrolowaną przez test."""
    router = Mock()
    router.round_robin_provider_ids = providers
    return AIVerificationWorker(
        SimpleNamespace(database_settings={}),
        router=router,
        transaction_tracker=Mock(),
    )


def test_round_robin_is_global_ordered_and_survives_worker_restart() -> None:
    """Rotuje globalnie między instrumentami i workerami aplikacji."""
    providers = ("groq", "gemini", "openrouter", "cloudflare")
    database = _RotationMemoryDatabase(
        [
            _rotation_job(1, 1, "BTC/USD", "strategy-a"),
            _rotation_job(2, 2, "EUR/USD", "strategy-b"),
            _rotation_job(3, 3, "XAU/USD", "strategy-a"),
            _rotation_job(4, 4, "GER30", "strategy-c"),
            _rotation_job(5, 5, "BTC/USD", "strategy-c"),
        ]
    )
    with patch(
        "ai_verification.mysql.connector.connect", side_effect=database.connect
    ):
        assigned = []
        for signal_number in range(1, 6):
            worker = _rotation_worker(providers)
            job = worker._claim_next_job()
            assert job is not None
            assigned.append((signal_number, job[9]))

    assert assigned == [
        (1, "groq"),
        (2, "gemini"),
        (3, "openrouter"),
        (4, "cloudflare"),
        (5, "groq"),
    ]


def test_concurrent_claims_assign_distinct_slots_in_signal_order() -> None:
    """Serializuje przydziały równoległych sygnałów przez blokadę rotacji."""
    providers = ("groq", "gemini", "openrouter", "cloudflare")
    database = _RotationMemoryDatabase(
        [
            _rotation_job(index, index, f"instrument-{index}", f"algo-{index}")
            for index in range(1, 9)
        ]
    )
    workers = [_rotation_worker(providers) for _ in range(8)]
    with patch(
        "ai_verification.mysql.connector.connect", side_effect=database.connect
    ), ThreadPoolExecutor(max_workers=8) as executor:
        claimed_jobs = list(executor.map(lambda worker: worker._claim_next_job(), workers))

    assignments = sorted(
        (job[1], job[9]) for job in claimed_jobs if job is not None
    )
    assert assignments == [
        (signal_id, providers[(signal_id - 1) % len(providers)])
        for signal_id in range(1, 9)
    ]
    assert len({signal_id for signal_id, _provider in assignments}) == 8


def test_retry_reuses_provider_without_advancing_rotation() -> None:
    """Ponowienie failed pozostawia przypisanego dostawcę i nie rusza indeksu."""
    providers = ("groq", "gemini", "openrouter", "cloudflare")
    database = _RotationMemoryDatabase(
        [_rotation_job(1, 77, "EUR/USD", "strategy", "gemini")],
        next_index=2,
    )

    with patch(
        "ai_verification.mysql.connector.connect", side_effect=database.connect
    ):
        job = _rotation_worker(providers)._claim_next_job()
        second_job = _rotation_worker(providers)._claim_next_job()

    assert job is not None and job[9] == "gemini"
    assert second_job is None
    assert database.next_index == 2


def test_openai_compatible_client_sends_model_without_requesting_its_name() -> None:
    """Wysyła model z konfiguracji bez proszenia o nazwę w odpowiedzi."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = (
        b'{"choices":[{"message":{"content":"Odpowiedz"}}]}'
    )
    opener = Mock(return_value=response)
    client = OpenAICompatibleChatClient(
        chat_completions_url=(
            "https://provider.example/v1/chat/completions"
        ),
        model="small-model",
        display_name="Dodatkowy model",
        api_key_env="SECONDARY_LLM_API_KEY",
        api_key="test-key",
        opener=opener,
    )

    assert client.complete("prompt") == "Odpowiedz"
    request = opener.call_args.args[0]
    request_body = json.loads(request.data.decode("utf-8"))
    assert request.get_header("Authorization") == "Bearer test-key"
    assert request_body["model"] == "small-model"
    assert "llm_name" not in request_body["messages"][0]["content"]


@pytest.mark.parametrize(
    ("message", "finish_reason", "expected_reason"),
    [
        (
            {"content": None, "reasoning": "wewnętrzna analiza"},
            "stop",
            "wyłącznie reasoning",
        ),
        (
            {"content": None, "reasoning": "wewnętrzna analiza"},
            "length",
            "limitem tokenów",
        ),
        (
            {"content": None, "refusal": "Nie mogę wykonać żądania."},
            "stop",
            "odmowę",
        ),
        (
            {"content": None, "tool_calls": [{"id": "call-1"}]},
            "tool_calls",
            "tool_calls",
        ),
        (
            {"content": None},
            "length",
            "limitem tokenów",
        ),
    ],
)
def test_openai_compatible_client_explains_empty_content(
    message: dict[str, object],
    finish_reason: str,
    expected_reason: str,
) -> None:
    """Rozróżnia reasoning, odmowę, tool calls i limit generowania."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = 200
    response.read.return_value = json.dumps(
        {
            "choices": [
                {
                    "finish_reason": finish_reason,
                    "message": message,
                }
            ],
            "usage": {"completion_tokens": 12},
        }
    ).encode("utf-8")
    client = OpenAICompatibleChatClient(
        chat_completions_url="https://provider.example/v1/chat/completions",
        model="small-model",
        display_name="Dostawca testowy",
        api_key_env="TEST_API_KEY",
        api_key="test-key",
        opener=Mock(return_value=response),
    )

    with pytest.raises(AIVerificationError, match=expected_reason):
        client.complete("prompt")

    assert client.last_request_diagnostics is not None
    assert client.last_request_diagnostics.http_status == 200
    assert (
        client.last_request_diagnostics.response_json["choices"][0][
            "finish_reason"
        ]
        == finish_reason
    )
    assert expected_reason in client.last_request_diagnostics.rejection_reason


def test_openai_compatible_client_preserves_full_http_error_body() -> None:
    """Zapisuje status i treść błędu przed zamknięciem odpowiedzi HTTP."""
    http_error = HTTPError(
        "https://provider.example/v1/chat/completions",
        429,
        "limit",
        {},
        BytesIO(b'{"error":{"message":"limit reached"}}'),
    )
    client = OpenAICompatibleChatClient(
        chat_completions_url="https://provider.example/v1/chat/completions",
        model="small-model",
        display_name="Dostawca testowy",
        api_key_env="TEST_API_KEY",
        api_key="test-key",
        opener=Mock(side_effect=http_error),
    )

    with pytest.raises(AIVerificationError, match="HTTP 429"):
        client.complete("prompt")

    assert client.last_request_diagnostics is not None
    assert client.last_request_diagnostics.http_status == 429
    assert client.last_request_diagnostics.http_error_body == (
        '{"error":{"message":"limit reached"}}'
    )


def test_anthropic_client_uses_messages_api_and_claude_key() -> None:
    """Buduje żądanie Messages API bez wysyłania go do zewnętrznej usługi."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = (
        b'{"content":[{"type":"text","text":"{\\"aggressive\\":{},\\"moderate\\":{}}"}]}'
    )
    opener = Mock(return_value=response)
    client = AnthropicMessagesClient(
        model="claude-sonnet-5-6",
        display_name="Claude Sonnet 5.6 (Anthropic)",
        api_key_env="CLAUDE_API_KEY",
        api_key="test-key",
        opener=opener,
    )

    result = client.complete("prompt")

    assert result == '{"aggressive":{},"moderate":{}}'
    request = opener.call_args.args[0]
    request_body = json.loads(request.data.decode("utf-8"))
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert request.get_header("X-api-key") == "test-key"
    assert request.get_header("Anthropic-version") == "2026-10-21"
    assert request_body["model"] == "claude-sonnet-5-6"
    assert request_body["max_tokens"] == 900
    assert request_body["output_config"] == {"effort": "medium"}
    assert request_body["messages"] == [{"role": "user", "content": "prompt"}]
    assert "llm_name" not in request_body["system"]


def test_anthropic_client_rejects_missing_key_without_sending_a_request() -> None:
    """Nie próbuje użyć Claude, jeśli nie ma klucza API."""
    opener = Mock()
    client = AnthropicMessagesClient(
        model="claude-sonnet-5-6",
        display_name="Claude Sonnet 5.6 (Anthropic)",
        api_key_env="CLAUDE_API_KEY",
        api_key="",
        opener=opener,
    )

    with pytest.raises(AIVerificationError, match="CLAUDE_API_KEY"):
        client.complete("prompt")

    opener.assert_not_called()


def test_worker_requests_all_models_assigned_to_the_signal_product() -> None:
    """Odpytuje Claude i Groq dla sygnału USD/MXN i zapisuje oba wyniki."""
    claude_client = Mock()
    claude_client.display_name = "Claude Sonnet 5.6 (Anthropic)"
    claude_client.model_id = "claude-sonnet-5-6"
    groq_client = Mock()
    groq_client.display_name = MODEL_DISPLAY_NAME
    groq_client.model_id = "qwen/qwen3.8-27b"
    response = _valid_response()
    simultaneous_requests = Barrier(2, timeout=2)
    response_text = json.dumps(response, ensure_ascii=False)

    def complete_in_parallel(prompt: str) -> str:
        assert prompt == "Sprawdź sygnał."
        simultaneous_requests.wait()
        return response_text

    claude_client.complete.side_effect = complete_in_parallel
    groq_client.complete.side_effect = complete_in_parallel
    router = Mock()
    router.clients_for.return_value = (
        ("claude_sonnet55", claude_client),
        ("groq", groq_client),
    )
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository,
        router=router,
        transaction_tracker=Mock(),
    )
    worker._get_prompts_for_providers = _prompts_for_all("Sprawdź sygnał.")
    worker._save_success = Mock()
    worker._start_attempt = Mock(side_effect=(11, 12))
    worker._update_attempt_status = Mock()
    signal_parameters = json.dumps(
        {"timestamp": "2026-11-17T12:00:00Z"}
    )

    worker._process_job(
        (
            1,
            2,
            "USD/MXN",
            datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"),
            "long",
            "test-strategy",
            signal_parameters,
            1_800_000_000,
        )
    )

    repository.fetch_ibkr_spread.assert_called_once_with(
        "USD/MXN", 1_800_000_000
    )
    router.clients_for.assert_called_once_with("USD/MXN")
    claude_client.complete.assert_called_once_with("Sprawdź sygnał.")
    groq_client.complete.assert_called_once_with("Sprawdź sygnał.")
    results = worker._save_success.call_args.args[6]
    assert [result.provider_id for result in results] == [
        "claude_sonnet55",
        "groq",
    ]
    assert worker._save_success.call_args.args[7] == 7
    assert [result.ai_name for result in results] == [
        "Claude Sonnet 5.6 (Anthropic)",
        MODEL_DISPLAY_NAME,
    ]
    assert worker._save_success.call_args.args[9] == Decimal("0.0002")
    assert worker._save_success.call_args.kwargs["prompt_version_id"] == 12


def test_successful_claude_result_is_saved_when_assigned_provider_fails() -> None:
    """Zachowuje poprawny wynik Claude mimo błędu dostawcy z rotacji."""
    assigned_client = Mock()
    assigned_client.display_name = "NVIDIA Nemotron (OpenRouter)"
    assigned_client.model_id = "nvidia/nemotron-free"
    assigned_client.complete.side_effect = AIVerificationError(
        "Dostawca zwrócił pustą treść.", "invalid_response"
    )
    claude_client = Mock()
    claude_client.display_name = "Claude Sonnet 5.6 (Anthropic)"
    claude_client.model_id = "claude-sonnet-5-6"
    claude_client.complete.return_value = json.dumps(
        _valid_response(), ensure_ascii=False
    )
    router = Mock()
    router.client_for_provider.return_value = assigned_client
    router.supplemental_clients_for.return_value = (
        ("claude_sonnet55", claude_client),
    )
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=router, transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = _prompts_for_all("Sprawdź sygnał.")
    worker._start_attempt = Mock(side_effect=(11, 12))
    worker._update_attempt_status = Mock()
    worker._save_success = Mock()
    worker._mark_failed = Mock()

    worker._process_job(
        (
            1,
            2,
            "USD/MXN",
            datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"),
            "long",
            "test-strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
            "openrouter",
        )
    )

    saved_results = worker._save_success.call_args.args[6]
    assert [result.provider_id for result in saved_results] == [
        "claude_sonnet55"
    ]
    assert worker._update_attempt_status.call_args_list[0].args == (
        11,
        "failed",
        "invalid_response",
        "Dostawca zwrócił pustą treść.",
    )
    assert worker._update_attempt_status.call_args_list[1].args == (
        12,
        "response_received",
    )
    worker._mark_failed.assert_not_called()


def test_active_prompt_returns_the_id_of_the_selected_database_record() -> None:
    """Zwraca rzeczywiste ID promptu wybranego z tabeli prompts."""
    cursor = Mock()
    cursor.fetchall.return_value = [(17, "Prompt dla nowej strategii.")]
    connection = Mock()
    connection.cursor.return_value = cursor
    worker = AIVerificationWorker(SimpleNamespace(database_settings={}))

    with patch(
        "ai_verification.mysql.connector.connect",
        return_value=connection,
    ):
        active_prompt = worker._get_active_prompt()

    assert active_prompt == (17, "Prompt dla nowej strategii.")
    assert "SELECT id, prompt" in cursor.execute.call_args.args[0]
    connection.close.assert_called_once()


def test_prompt_lookup_uses_the_assignments_for_one_algorithm_and_provider() -> None:
    """Odczytuje prompt i wersję po nazwie algorytmu i id dostawcy."""
    cursor = Mock()
    cursor.fetchall.return_value = [
        ("groq", 17, 42, "Prompt przypisany parze."),
    ]
    connection = Mock()
    connection.cursor.return_value = cursor
    worker = AIVerificationWorker(SimpleNamespace(database_settings={}))

    with patch(
        "ai_verification.mysql.connector.connect",
        return_value=connection,
    ):
        prompts = worker._get_prompts_for_providers(
            "ChatGPT/BTCUSD", ("groq", "gemini")
        )

    assert prompts == {"groq": (17, 42, "Prompt przypisany parze.")}
    query, parameters = cursor.execute.call_args.args
    assert "verification_prompt_assignments" in query
    assert parameters == ("ChatGPT/BTCUSD", "groq", "gemini")
    connection.close.assert_called_once()


def test_each_provider_gets_only_its_own_prompt_and_version() -> None:
    """Dostawcy tego samego algorytmu dostają różne prompty i wersje."""
    groq_client = Mock(display_name="Groq", model_id="g-model")
    groq_client.complete.return_value = json.dumps(
        _valid_response(), ensure_ascii=False
    )
    gemini_client = Mock(display_name="Gemini", model_id="m-model")
    gemini_client.complete.return_value = json.dumps(
        _valid_response(), ensure_ascii=False
    )
    router = Mock()
    router.clients_for.return_value = (
        ("groq", groq_client),
        ("gemini", gemini_client),
    )
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=router, transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = Mock(
        return_value={
            "groq": (1, 10, "Prompt 1.0"),
            "gemini": (1, 11, "Prompt 1.1"),
        }
    )
    worker._save_success = Mock()
    worker._start_attempt = Mock(side_effect=(11, 12))
    worker._update_attempt_status = Mock()

    worker._process_job(
        (
            1, 2, "USD/MXN", datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"), "long", "test-strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
        )
    )

    groq_client.complete.assert_called_once_with("Prompt 1.0")
    gemini_client.complete.assert_called_once_with("Prompt 1.1")
    results = {
        result.provider_id: result
        for result in worker._save_success.call_args.args[6]
    }
    assert results["groq"].prompt_version_id == 10
    assert results["gemini"].prompt_version_id == 11
    assert results["gemini"].full_prompt == "Prompt 1.1"


def test_provider_without_assignment_is_not_called_and_never_borrows_a_prompt() -> None:
    """Dostawca bez przypisania nie dostaje promptu innego dostawcy."""
    groq_client = Mock(display_name="Groq", model_id="g-model")
    gemini_client = Mock(display_name="Gemini", model_id="m-model")
    gemini_client.complete.return_value = json.dumps(
        _valid_response(), ensure_ascii=False
    )
    router = Mock()
    router.clients_for.return_value = (
        ("groq", groq_client),
        ("gemini", gemini_client),
    )
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=router, transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = Mock(
        return_value={"gemini": (1, 11, "Prompt 1.1")}
    )
    worker._save_success = Mock()
    worker._start_attempt = Mock(return_value=12)
    worker._update_attempt_status = Mock()

    worker._process_job(
        (
            1, 2, "USD/MXN", datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"), "long", "test-strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
        )
    )

    groq_client.complete.assert_not_called()
    assert [r.provider_id for r in worker._save_success.call_args.args[6]] == [
        "gemini"
    ]


def test_job_is_skipped_when_no_pair_has_a_prompt() -> None:
    """Brak przypisań dla wszystkich dostawców kończy zadanie jako skipped."""
    client = Mock()
    router = Mock()
    router.clients_for.return_value = (("groq", client),)
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=Decimal("0.0002")),
    )
    worker = AIVerificationWorker(
        repository, router=router, transaction_tracker=Mock()
    )
    worker._get_prompts_for_providers = Mock(return_value={})
    worker._mark_skipped = Mock()

    worker._process_job(
        (
            1, 2, "USD/MXN", datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"), "long", "test-strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
        )
    )

    client.complete.assert_not_called()
    worker._mark_skipped.assert_called_once()


def test_missing_ibkr_quotes_fail_before_requesting_a_model() -> None:
    """Kończy weryfikację przed kosztochłonnym wywołaniem AI bez kwotowań."""
    client = Mock()
    repository = SimpleNamespace(
        database_settings={},
        fetch_ibkr_spread=Mock(return_value=None),
    )
    worker = AIVerificationWorker(repository, client=client)
    worker._get_prompts_for_providers = _prompts_for_all("Sprawdź sygnał.")
    worker._mark_failed = Mock()

    worker._process_job(
        (
            1,
            2,
            "USD/MXN",
            datetime(2026, 11, 17, 13, 0),
            Decimal("17.102"),
            "long",
            "test-strategy",
            json.dumps({"timestamp": "2026-11-17T12:00:00Z"}),
            1_800_000_000,
        )
    )

    client.complete.assert_not_called()
    worker._get_prompts_for_providers.assert_not_called()
    worker._mark_failed.assert_called_once()
    assert "bid/ask" in worker._mark_failed.call_args.args[1]


def test_strategy_registry_maps_known_signal_names() -> None:
    """Łączy nazwy z konfiguracji z kontekstem strategii bez jej uruchamiania."""
    api_directory = Path(__file__).resolve().parents[1]
    registry = load_strategy_context_registry(api_directory)

    expected_names = {
        "Chat-gpt6/EURUSDStrategyV1",
        "Chat-gpt6/DAX40StrategyV1",
        "Chat-gpt6/USDJPYStrategyV1",
        "Chat-gpt6/USDMXNStrategyV1",
        "Chat-gpt6/XAUUSDStrategyV1",
        "Claude-sonnet55/DAX40",
        "Claude-sonnet55/EURUSDStrategyV1",
        "Claude-sonnet55/S&P500",
        "Claude-sonnet55/USDJPYStrategyV1",
        "Claude-sonnet55/XAUUSDStrategyV1",
        "Grok-45/EURUSDC++StrategyV1",
        "Grok-45/EURUSDStrategyV2",
        "Grok-45/S&P500",
        "Grok-45/USDMXNStrategyV1",
    }

    assert expected_names <= registry.keys()


def test_candle_context_contains_50_m1_and_30_complete_m5_bars() -> None:
    """Tworzy zgodny z klasą C++ JSON bez ekspozycji świec po czasie sygnału."""
    context = json.loads(
        CandlePromptContextBuilder.build_json("TEST", _history())
    )

    assert len(context["M1"]["ohlc_ticks"]) == 50
    assert len(context["M5"]["ohlc_ticks"]) == 30
    assert context["M1"]["step_minutes"] == 1
    assert context["M5"]["step_minutes"] == 5
    assert context["synthetic"] is False


def test_candle_context_rejects_duplicate_timestamps() -> None:
    """Nie pozwala, by nieuporządkowana historia trafiła do modelu."""
    history = _history()
    history[1]["timestamp_utc"] = history[0]["timestamp_utc"]

    with pytest.raises(PromptContextError, match="uporządkowane"):
        CandlePromptContextBuilder.build_json("TEST", history)


def test_signal_cutoff_is_timezone_aware() -> None:
    """Konwertuje lokalny czas zapisany w MySQL na UTC zgodnie ze strefą."""
    local_signal_time = datetime(2026, 1, 15, 13, 0)

    assert _signal_datetime_to_utc(local_signal_time) == datetime(
        2026, 1, 15, 12, 0, tzinfo=timezone.utc
    )


def test_signal_payload_timestamp_takes_precedence_over_local_database_time() -> None:
    """Używa dokładnego UTC z sygnału, także w powtarzającej się godzinie DST."""
    local_signal_time = datetime(2026, 10, 25, 2, 30)

    assert _signal_datetime_to_utc(
        local_signal_time,
        {"timestamp": "2026-10-25T01:30:00Z"},
    ) == datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)


def test_signal_cutoff_uses_candle_close_from_source_timestamp() -> None:
    """Payload z czasem otwarcia ?wiecy nie cofa wej?cia przed jej zamkni?cie."""
    candle_open = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)

    assert _signal_datetime_to_utc(
        datetime(2026, 1, 15, 13, 1),
        {"timestamp": "2026-01-15T12:00:00Z"},
        int(candle_open.timestamp()),
    ) == datetime(2026, 1, 15, 12, 1, tzinfo=timezone.utc)


def test_retry_endpoint_requeues_a_failed_job() -> None:
    """Ponawia zadanie failed po ręcznym żądaniu bez bezpośredniego wywołania AI."""
    cursor = Mock()
    cursor.fetchone.return_value = ("failed",)
    connection = Mock()
    connection.cursor.return_value = cursor
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                repository=SimpleNamespace(database_settings={})
            )
        )
    )

    with patch.object(
        market_data_api.mysql.connector,
        "connect",
        return_value=connection,
    ):
        result = market_data_api.retry_ai_verification_job(123, request)

    assert result == {"signal_id": 123, "status": "pending"}
    assert connection.commit.called
    assert cursor.execute.call_args_list[-1].args[1] == (123,)
    assert "assigned_provider_id" not in (
        cursor.execute.call_args_list[-1].args[0]
    )


def test_attempt_history_endpoint_returns_provider_model_and_error_type() -> None:
    """Udostępnia metadane API bez kluczy i treści żądań."""
    cursor = Mock()
    cursor.fetchall.return_value = [
        (
            1,
            "groq",
            "qwen/qwen3.8-27b",
            "failed",
            "rate_limit",
            "Groq przekroczył limit żądań (HTTP 429).",
            datetime(2026, 12, 12, 10, 0),
            datetime(2026, 12, 12, 10, 0, 30),
            "RATE_LIMIT",
            429,
            0,
            0,
        )
    ]
    connection = Mock()
    connection.cursor.return_value = cursor
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                repository=SimpleNamespace(database_settings={})
            )
        )
    )

    with patch.object(
        market_data_api.mysql.connector,
        "connect",
        return_value=connection,
    ):
        result = market_data_api.ai_verification_attempts(123, request)

    assert result["signal_id"] == 123
    assert result["attempts"][0]["provider_id"] == "groq"
    assert result["attempts"][0]["model_id"] == "qwen/qwen3.8-27b"
    assert result["attempts"][0]["error_type"] == "rate_limit"
    assert result["attempts"][0]["verification_status"] == "RATE_LIMIT"
    assert result["attempts"][0]["http_status"] == 429
    assert result["attempts"][0]["decision_saved"] is False
    assert "SELECT attempt_number, provider_id, model_id" in (
        cursor.execute.call_args.args[0]
    )


def test_retry_endpoint_rejects_a_job_already_in_progress() -> None:
    """Nie pozwala na ręczne ponowienie aktywnego żądania modelu."""
    cursor = Mock()
    cursor.fetchone.return_value = ("processing",)
    connection = Mock()
    connection.cursor.return_value = cursor
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                repository=SimpleNamespace(database_settings={})
            )
        )
    )

    with patch.object(
        market_data_api.mysql.connector,
        "connect",
        return_value=connection,
    ), pytest.raises(HTTPException) as error:
        market_data_api.retry_ai_verification_job(123, request)

    assert error.value.status_code == 409
    assert connection.rollback.called
    assert not connection.commit.called


def test_success_persists_each_model_and_both_modes_even_when_decision_is_no() -> None:
    """Zapisuje osobne transakcje obu modeli i nie pomija decyzji NO."""
    cursor = _MemoryCursor()
    connection = Mock()
    connection.cursor.return_value = cursor
    transaction_tracker = Mock()
    repository = SimpleNamespace(database_settings={})
    worker = AIVerificationWorker(
        repository,
        client=Mock(),
        transaction_tracker=transaction_tracker,
    )
    raw_model_response = _valid_response()
    raw_model_response["moderate"]["open_price"] = 17.101
    raw_model_response["moderate"]["decision"] = "NO"
    response_text = json.dumps(raw_model_response, ensure_ascii=False)
    response = validate_verifier_response(response_text)
    signal_close_utc = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)

    with patch.object(
        market_data_api.mysql.connector,
        "connect",
        return_value=connection,
    ):
        verifier_results = (
            VerifierResult(
                provider_id="claude_sonnet55",
                ai_name="Claude Sonnet 5.6 (Anthropic)",
                response=response,
                response_text=response_text,
                model_id="claude-sonnet-5-6",
                attempt_id=51,
            ),
            VerifierResult(
                provider_id="groq",
                ai_name=MODEL_DISPLAY_NAME,
                response=response,
                response_text=response_text,
                model_id="qwen/qwen3.8-27b",
                attempt_id=52,
            ),
        )
        worker._save_success(
            10,
            20,
            "USD/MXN",
            signal_close_utc,
            Decimal("17.102"),
            "long",
            verifier_results,
            7,
            "pełny prompt",
            Decimal("0.0002"),
            prompt_version_id=42,
        )

    transactions = [
        parameters
        for query, parameters in cursor.calls
        if "INSERT INTO `transactions`" in query
    ]
    decisions = [
        parameters
        for query, parameters in cursor.calls
        if "INSERT INTO ai_decisions" in query
    ]
    decision_queries = [
        query
        for query, _parameters in cursor.calls
        if "INSERT INTO ai_decisions" in query
    ]
    revisions = [
        parameters
        for query, parameters in cursor.calls
        if "INSERT INTO prompts_revision" in query
    ]
    assert len(transactions) == len(decisions) == len(revisions) == 4
    assert all("prompt_id" in query for query in decision_queries)
    assert transactions[0][1:3] == ("claude_sonnet55", "aggressive")
    assert transactions[1][1:3] == ("claude_sonnet55", "moderate")
    assert transactions[0][9:11] == (0, "in progress")
    assert transactions[1][9:11] == (None, "awaiting")
    assert all(
        transaction[8] == Decimal("0.0002")
        for transaction in transactions
    )
    assert transactions[2][1:3] == ("groq", "aggressive")
    assert transactions[3][1:3] == ("groq", "moderate")
    assert [decision[2] for decision in decisions] == [42, 42, 42, 42]
    assert [decision[3] for decision in decisions] == [
        "claude_sonnet55",
        "claude_sonnet55",
        "groq",
        "groq",
    ]
    assert [decision[4] for decision in decisions] == [
        "claude-sonnet-5-6",
        "claude-sonnet-5-6",
        "qwen/qwen3.8-27b",
        "qwen/qwen3.8-27b",
    ]
    assert [decision[5] for decision in decisions] == [
        "Claude Sonnet 5.6 (Anthropic)",
        "Claude Sonnet 5.6 (Anthropic)",
        MODEL_DISPLAY_NAME,
        MODEL_DISPLAY_NAME,
    ]
    assert all(
        "UTC_TIMESTAMP(6)" in query and "verified_at_utc" in query
        for query in decision_queries
    )
    assert [
        parameters
        for query, parameters in cursor.calls
        if "UPDATE ai_verification_attempts" in query
    ] == [(51,), (52,)]
    assert [decision[1] for decision in decisions] == [7, 7, 7, 7]
    assert decisions[1][7] == "decline"
    assert [revision[1] for revision in revisions] == [2, 5, 8, 11]
    assert connection.commit.called
    transaction_tracker.process_historical_candles.assert_called_once()


def test_new_ger30_transactions_wait_for_the_real_insert_minute_candle() -> None:
    """Zapisuje punkt startu i pozostawia nowe transakcje oczekujące na świecę."""
    insert_epoch = datetime(
        2026, 12, 10, 20, 12, 58, tzinfo=timezone.utc
    ).timestamp()
    cursor = _MemoryCursor(((insert_epoch,),))
    connection = Mock()
    connection.cursor.return_value = cursor
    transaction_tracker = Mock()
    worker = AIVerificationWorker(
        SimpleNamespace(database_settings={}),
        client=Mock(),
        transaction_tracker=transaction_tracker,
    )
    response_text = json.dumps(_valid_response(), ensure_ascii=False)
    verifier_result = VerifierResult(
        provider_id="test",
        ai_name="Test AI",
        response=validate_verifier_response(response_text),
        response_text=response_text,
    )
    signal_close_utc = datetime(
        2026, 12, 10, 19, 58, tzinfo=timezone.utc
    )
    source_timestamp = int(
        datetime(2026, 12, 10, 19, 57, tzinfo=timezone.utc).timestamp()
    )

    with patch.object(
        market_data_api.mysql.connector,
        "connect",
        return_value=connection,
    ):
        worker._save_success(
            10,
            7745,
            "GER30",
            signal_close_utc,
            Decimal("25400"),
            "long",
            (verifier_result,),
            7,
            "pełny prompt",
            Decimal("1.5"),
            source_timestamp=source_timestamp,
        )

    transaction_rows = [
        parameters
        for query, parameters in cursor.calls
        if "INSERT INTO `transactions`" in query
    ]
    assert len(transaction_rows) == 2
    assert all(row[9:11] == (None, "awaiting") for row in transaction_rows)
    assert all(row[11] == datetime(2026, 12, 10, 19, 58) for row in transaction_rows)
    assert all(row[12] == datetime(2026, 12, 10, 20, 12) for row in transaction_rows)
    assert all(row[13] is None for row in transaction_rows)
    transaction_tracker.process_historical_candles.assert_called_once_with(
        cursor,
        "GER30",
        datetime(2026, 12, 10, 20, 12, tzinfo=timezone.utc),
        require_start_candle=True,
    )
