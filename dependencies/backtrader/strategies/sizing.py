"""
PositionSizer — live and backtest position sizing.

Extracted from BaseStrategy. Receives the strategy (bt.Strategy instance)
as its first argument.

Public API:
    PositionSizer.determine(strategy) -> float
    PositionSizer.calculate(strategy) -> float
"""

# base.py is fully loaded before this module (package __init__ imports
# .base first; base.py imports .sizing only lazily inside methods), so a
# module-level import is safe — no circularity.
from .base import cerr


def _determine(strategy):
    """Calculate position size based on backtesting or live trading mode."""
    if strategy._is_backtest:
        available_cash = strategy.broker.get_cash()
        return (
            (available_cash * strategy.p.percent_sizer) / strategy.dataclose[0]
            if strategy.dataclose[0] > 0
            else 0
        )
    else:
        _calculate(strategy)
        return strategy.usdt_amount


def _calculate(strategy):
    """Calculate the position size based on available balance and current price.

    Returns the computed amount (coin units) or 0 if insufficient.
    """
    if strategy._exchange == "binance":
        min_order_value = 5.50
    elif strategy._exchange == "mexc":
        min_order_value = 1.10
    elif strategy._exchange == "pancakeswap":
        min_order_value = 0.00001
    else:
        min_order_value = 10

    if strategy._exchange == "pancakeswap":
        if hasattr(strategy, "pcswap") and strategy.pcswap:
            actual_bnb_balance = strategy.pcswap.get_collateral_balance()
            bnb_to_use = actual_bnb_balance * strategy.p.percent_sizer
            gas_reserve = 0.001
            if bnb_to_use > actual_bnb_balance - gas_reserve:
                bnb_to_use = max(actual_bnb_balance - gas_reserve, 0)
            if bnb_to_use < min_order_value:
                print(
                    cerr(
                        f"Insufficient BNB. Need {min_order_value}, "
                        f"have {bnb_to_use:.8f}"
                    )
                )
                return 0
            strategy.amount = bnb_to_use
            strategy.usdt_amount = bnb_to_use
            return strategy.amount
        else:
            print(cerr("PancakeSwap order base not initialized"))
            return 0
    else:
        # NOTE: was getcash() (typo), now get_cash()
        usdt_to_use = (
            strategy.broker.get_cash()
            * strategy.p.percent_sizer
            / strategy.dataclose
        )
        if (
            hasattr(strategy, "dataclose")
            and len(strategy.dataclose) > 0
            and strategy.dataclose[0] > 0
        ):
            strategy.amount = usdt_to_use / strategy.dataclose[0]
            order_value = strategy.amount * strategy.dataclose[0]
            if order_value < min_order_value:
                strategy.amount = min_order_value / strategy.dataclose[0]
                usdt_to_use = min_order_value
            strategy.amount = round(strategy.amount, 8)
            strategy.usdt_amount = round(strategy.amount * strategy.dataclose[0], 8)
        else:
            strategy.amount = min_order_value / 1000
            strategy.usdt_amount = min_order_value
        return strategy.amount


class PositionSizer:
    """
    Namespace object exposing the position sizing functions.

    Usage:
        PositionSizer.determine(strategy) -> float
        PositionSizer.calculate(strategy) -> float
    """
    determine = staticmethod(_determine)
    calculate = staticmethod(_calculate)
