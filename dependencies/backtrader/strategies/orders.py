"""
OrderPipeline — unified order creation, closing, averaging, and state reset.

Extracted from BaseStrategy. Receives the strategy (bt.Strategy instance)
as its first argument so it can access strategy.params, strategy.broker,
strategy.data, strategy.active_orders, etc.

Public API:
    OrderPipeline.create(strategy, action='BUY', size=None, price=None)
    OrderPipeline.close(strategy, order_tracker, exit_price=None)
    OrderPipeline.calc_averages(strategy)
    OrderPipeline.reset(strategy)
    OrderPipeline.sync_from_active_orders(strategy)
"""

# base.py is fully loaded before this module (package __init__ imports
# .base first; base.py imports .orders only lazily inside methods), so a
# module-level import is safe — no circularity.
from .base import cinfo, cgood, cwarn, OrderTracker


def _create(strategy, action="BUY", size=None, price=None):
    """
    Unified order creation that handles OrderTracker automatically.

    Args:
        strategy: BaseStrategy instance
        action: 'BUY' or 'SELL'
        size: position size (auto-calculated if None)
        price: entry price (uses current close if None)

    Returns:
        OrderTracker instance if successful, None otherwise
    """
    if size is None:
        from .sizing import PositionSizer
        size = PositionSizer.determine(strategy)

    if price is None:
        price = strategy.data.close[0]

    if size <= 0:
        if strategy.p.debug:
            print(cwarn(f"Invalid size {size}, order not created"))
        return None

    current_dt = strategy.data.datetime.datetime(0)

    order_tracker = OrderTracker(
        entry_price=price,
        size=size,
        take_profit_pct=strategy.params.take_profit,
        symbol=strategy.data._dataname,
        order_type=action,
        backtest=strategy.params.backtest,
        bulk=strategy.params.bulk,
        optuna=strategy.params.optuna,
        data_datetime=current_dt,
    )

    strategy.active_orders.append(order_tracker)
    strategy.entry_prices.append(price)
    strategy.sizes.append(size)

    if not strategy.first_entry_price:
        strategy.first_entry_price = price

    strategy.buy_executed = True
    _calc_averages(strategy)

    # Place actual order
    import backtrader as bt

    if action == "BUY":
        strategy.order = strategy.buy(size=size, exectype=bt.Order.Market)
    else:
        strategy.order = strategy.sell(size=size, exectype=bt.Order.Market)

    if strategy.p.debug:
        print(cgood(f"{action} order created: {size:.8f} @ {price:.8f}"))

    return order_tracker


def _close(strategy, order_tracker, exit_price=None):
    """
    Close a specific order and update tracking.

    Args:
        strategy: BaseStrategy instance
        order_tracker: OrderTracker instance to close
        exit_price: exit price (uses current close if None)
    """
    if exit_price is None:
        exit_price = strategy.data.close[0]

    current_dt = strategy.data.datetime.datetime(0)
    order_tracker.close_order(exit_price, exit_datetime=current_dt)

    import backtrader as bt

    # Execute the sell
    strategy.order = strategy.sell(
        size=order_tracker.size, exectype=bt.Order.Market
    )

    if strategy.p.debug:
        profit_pct = ((exit_price / order_tracker.entry_price) - 1) * 100
        print(cgood(f"Order closed: {profit_pct:.2f}% profit"))

    # Remove from active orders
    if order_tracker in strategy.active_orders:
        strategy.active_orders.remove(order_tracker)

    # Update tracking
    strategy.entry_prices = [o.entry_price for o in strategy.active_orders]
    strategy.sizes = [o.size for o in strategy.active_orders]

    if not strategy.active_orders:
        _reset(strategy)
    else:
        _calc_averages(strategy)


def _calc_averages(strategy):
    """Calculate average entry price and take profit from active orders."""
    if not strategy.active_orders:
        strategy.average_entry_price = None
        strategy.take_profit_price = None
        return

    total_value = sum(o.entry_price * o.size for o in strategy.active_orders)
    total_size = sum(o.size for o in strategy.active_orders)

    if total_size > 0:
        strategy.average_entry_price = total_value / total_size
        if strategy.first_entry_price:
            strategy.take_profit_price = (
                strategy.first_entry_price
                * (1 + strategy.params.take_profit / 100)
            )
        strategy.buy_executed = True


def _reset(strategy):
    """Reset all position tracking - called automatically after full exit."""
    if strategy.p.debug:
        print(cinfo("Resetting position state"))

    strategy.buy_executed = False
    strategy.entry_price = None
    strategy.entry_prices = []
    strategy.average_entry_price = None
    strategy.take_profit_price = None
    strategy.first_entry_price = None
    strategy.sizes = []
    strategy.active_orders = []
    strategy.position_count = 0
    strategy.stop_loss_price = 0.0
    if strategy.p.debug:
        print(cinfo("Position state reset complete"))


def _sync_from_active_orders(strategy):
    """
    Hydrate BaseStrategy's internal position state from strategy.active_orders.

    This makes a live session look exactly like a session where the same
    orders had been opened via create() in this process.
    """
    if not strategy.active_orders:
        return

    from datetime import datetime

    try:
        orders = sorted(
            strategy.active_orders,
            key=lambda o: getattr(o, "timestamp", datetime.min),
        )
    except Exception:
        orders = list(strategy.active_orders)
    strategy.active_orders = orders
    strategy.entry_prices = [o.entry_price for o in orders]
    strategy.sizes = [o.size for o in orders]
    strategy.first_entry_price = orders[0].entry_price          # oldest leg
    strategy.entry_price = orders[-1].entry_price               # LAST executed leg
    strategy.buy_executed = True
    strategy.position_count = len(orders)
    if len(orders) > 1:
        strategy.DCA = True   # multi-leg - treat as DCA position
    _calc_averages(strategy)


class OrderPipeline:
    """
    Namespace object exposing the order pipeline functions.

    Usage:
        OrderPipeline.create(strategy, action='BUY', size=None, price=None)
        OrderPipeline.close(strategy, order_tracker, exit_price=None)
        OrderPipeline.calc_averages(strategy)
        OrderPipeline.reset(strategy)
        OrderPipeline.sync_from_active_orders(strategy)
    """
    create = staticmethod(_create)
    close = staticmethod(_close)
    calc_averages = staticmethod(_calc_averages)
    reset = staticmethod(_reset)
    sync_from_active_orders = staticmethod(_sync_from_active_orders)
