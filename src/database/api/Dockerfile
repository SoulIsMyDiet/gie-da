FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY database/api/requirements.txt ./requirements.txt
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home appuser \
    && mkdir -p /var/lib/grok-sp500 /var/lib/ctrader /var/log/gieda \
    && chown appuser:appuser /var/lib/grok-sp500 /var/lib/ctrader /var/log/gieda

COPY database/api/app.py ./app.py
COPY database/api/transaction_start_time.py ./transaction_start_time.py
COPY database/api/signal_candle_source.py ./signal_candle_source.py
COPY database/api/ctrader/ ./ctrader/
COPY database/api/todo_repository.py ./todo_repository.py
COPY database/api/ai_verification.py ./ai_verification.py
COPY database/api/ai_verification_config.json ./ai_verification_config.json
COPY database/api/algorithm_registry.py ./algorithm_registry.py
COPY database/api/error_file_logging.py ./error_file_logging.py
COPY database/api/candle_prompt_context.py ./candle_prompt_context.py
COPY database/api/prompt_templates.py ./prompt_templates.py
COPY database/api/prompt_versioning.py ./prompt_versioning.py
COPY database/api/verification_prompt_store.py ./verification_prompt_store.py
COPY database/api/signal_potential_calculator.py ./signal_potential_calculator.py
COPY database/api/signal_spread_migration.py ./signal_spread_migration.py
COPY database/api/daily_sentences.py ./daily_sentences.py
COPY database/api/market_products.py ./market_products.py
COPY database/api/sound_alert.py ./sound_alert.py
COPY database/api/strategy_context_registry.py ./strategy_context_registry.py
COPY database/api/transaction_tracker.py ./transaction_tracker.py
COPY database/api/transaction_candle_selector.py ./transaction_candle_selector.py
COPY database/api/transaction_catch_up.py ./transaction_catch_up.py
COPY database/api/transaction_anchor_repair.py ./transaction_anchor_repair.py
COPY database/api/transaction_anchor_repair_report.py ./transaction_anchor_repair_report.py
COPY database/api/transaction_simulation_rules.py ./transaction_simulation_rules.py
COPY database/api/transaction_variant_definitions.py ./transaction_variant_definitions.py
COPY database/api/transaction_variant_levels.py ./transaction_variant_levels.py
COPY database/api/transaction_variant_simulator.py ./transaction_variant_simulator.py
COPY database/api/transaction_variant_repository.py ./transaction_variant_repository.py
COPY database/api/transaction_variant_service.py ./transaction_variant_service.py
COPY database/api/transaction_variant_backfill.py ./transaction_variant_backfill.py
COPY database/api/transaction_variant_report_sql.py ./transaction_variant_report_sql.py
COPY database/api/transaction_variant_export.py ./transaction_variant_export.py
COPY database/api/transaction_report_filters.py ./transaction_report_filters.py
COPY database/api/transaction_reason_symbols.py ./transaction_reason_symbols.py
COPY database/api/transaction_report_catalog.py ./transaction_report_catalog.py
COPY database/api/transaction_report_aggregator.py ./transaction_report_aggregator.py
COPY database/api/transaction_report_context.py ./transaction_report_context.py
COPY database/api/transaction_report_llm_export.py ./transaction_report_llm_export.py
COPY database/api/transaction_report_pdf.py ./transaction_report_pdf.py
COPY database/api/transaction_report_service.py ./transaction_report_service.py
COPY database/api/transaction_pip_distance.py ./transaction_pip_distance.py
COPY database/api/transaction_details_repository.py ./transaction_details_repository.py
COPY database/api/transaction_details_serializer.py ./transaction_details_serializer.py
COPY database/api/real_trading/ ./real_trading/
COPY algorithms/Chat-gpt6/EURUSD/ ./algorithm/
COPY algorithms/Grok-45/EURUSD/EURUSDStrategyV2.py ./grok_algorithm/
COPY algorithms/Claude-sonnet55/EURUSD/ ./claude_eurusd_algorithm/
COPY algorithms/Claude-sonnet55/DAX40/ ./dax_algorithm/
COPY algorithms/Chat-gpt6/DAX40/ ./chat_dax_algorithm/
COPY algorithms/Chat-gpt6/USDMXN/ ./usdmxn_algorithm/
COPY algorithms/Chat-gpt6/USDJPY/ ./usdjpy_algorithm/
COPY algorithms/Claude-sonnet55/USDJPY/ ./claude_usdjpy_algorithm/
COPY algorithms/Grok-45/USDMXN/ ./grok_usdmxn_algorithm/
COPY algorithms/Grok-45/BTCUSD/ ./btc_algorithm/
COPY algorithms/Chat-gpt6/BTCUSD/ ./chat_btc_algorithm/
COPY algorithms/Claude-sonnet55/BTCUSD/ ./claude_btc_algorithm/
COPY algorithms/Claude-sonnet55/S&P500/ ./sp500_algorithm/
COPY algorithms/Grok-45/S&P500/ ./grok_sp500_algorithm/
COPY algorithms/Chat-gpt6/XAUUSD/ ./xauusd_algorithm/
COPY algorithms/Claude-sonnet55/XAUUSD/ ./claude_xauusd_algorithm/
COPY algorithms/human/ ./human_algorithm/
USER appuser
ENV HOME=/home/appuser

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
