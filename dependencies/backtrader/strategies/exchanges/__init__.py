"""
exchanges — live-trading exchange adapters (JackRabbitRelay / PancakeSwap Web3).

Public API:
    ExchangeAdapter.init_live(strategy)
    ExchangeAdapter.process(strategy)
    ExchangeAdapter.enqueue(strategy, action, **params)
    ExchangeAdapter.load_trade_data(strategy)
"""

from .adapters import ExchangeAdapter

__all__ = ["ExchangeAdapter"]
