"""Strategie wzorcowe tworzone bez udziału modeli AI."""

from .models import Candle
from .random.config import STRATEGY_NAME as RANDOM_STRATEGY_NAME
from .random.randomStrategyV1 import RandomStrategyV1
from .simple.config import STRATEGY_NAME as SIMPLE_STRATEGY_NAME
from .simple.simpleStrategyV1 import SimpleStrategyV1

__all__ = [
    "RANDOM_STRATEGY_NAME",
    "SIMPLE_STRATEGY_NAME",
    "Candle",
    "RandomStrategyV1",
    "SimpleStrategyV1",
]
