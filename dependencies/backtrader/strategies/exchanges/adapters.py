"""
ExchangeAdapter — live-trading bootstrap and Web3 order plumbing.

Extracted from BaseStrategy. Receives the strategy (bt.Strategy instance)
as its first argument so it can read strategy.params, hold the
exchange/pcswap/web3order_queue attributes, and be called from
BaseStrategy.init_live_trading, BaseStrategy.process_web3orders,
BaseStrategy.enqueue_web3order, and BaseStrategy.load_trade_data.

Public API:
    ExchangeAdapter.init_live(strategy)
    ExchangeAdapter.process(strategy)
    ExchangeAdapter.enqueue(strategy, action, **params)
    ExchangeAdapter.load_trade_data(strategy)

Thread/queue cooldown state (last_order_time / order_cooldown) lives on the
strategy: enqueue reads it, adapter only performs the queue put.
"""

import queue
import threading
import time
import traceback
from datetime import datetime
from ..base import cinfo, cgood, cwarn, cerr, OrderTracker


def _init_live(strategy):
    """Initialize live trading components based on exchange type."""
    if strategy._exchange == "pancakeswap":
        _init_pancakeswap(strategy)
    elif strategy._exchange == "mimic":
        _init_jrr_exchange(strategy)
    else:
        print(cwarn('No JackRabbitRelay / Web3 exchange detected'))


def _init_jrr_exchange(strategy):
    """Initialize standard exchange trading with JackRabbitRelay."""
    # When using JrrBroker, we don't need a separate thread/queue in the strategy.
    # The broker handles the JRR connection and order execution.
    from backtrader.brokers.jrrbroker import JrrBroker

    # Check if cerebro already has JrrBroker
    if isinstance(strategy.broker, JrrBroker):
        print(cgood("Strategy using JrrBroker for live trading"))
    else:
        print(cwarn("Strategy not using JrrBroker. Live orders may not work via self.buy()"))

    strategy.exchange = strategy.p.exchange
    strategy.account = strategy.p.account
    strategy.asset = strategy.p.asset


def _init_pancakeswap(strategy):
    """Initialize PancakeSwap trading."""
    from backtrader.brokers.pancakeswap_orders import PancakeSwapV2DirectOrderBase as _web3order

    strategy.pcswap = _web3order(coin=strategy.p.coin, collateral=strategy.p.collateral)
    strategy.web3order_queue = queue.Queue()
    strategy.web3order_thread = threading.Thread(target=strategy.process_web3orders, daemon=True)
    strategy.web3order_thread.start()
    print(cgood("PancakeSwap Web3 trading initialized"))


def _process(strategy):
    """Process Web3 order queue."""
    while True:
        order = strategy.web3order_queue.get()
        if order is None:
            break
        action, params = order
        if action == 'buy':
            try:
                strategy.pcswap.send_pcs_buy_request(**params)
                print(cgood("Web3 buy request sent"))
            except Exception as e:
                print(cerr(f"Web3 buy error: {e}"))
        elif action == 'sell':
            try:
                strategy.pcswap.send_pcs_close_request(**params)
                print(cgood("Web3 close request sent"))
            except Exception as e:
                print(cerr(f"Web3 close error: {e}"))
            strategy.reset_position_state()
        strategy.web3order_queue.task_done()


def _enqueue(strategy, action, **params):
    """Add Web3 order to queue with cooldown check."""
    current_time = time.time()
    if current_time - strategy.last_order_time >= strategy.order_cooldown:
        strategy.web3order_queue.put((action, params))
        strategy.last_order_time = time.time()


def _load_trade_data(strategy):
    """Load existing positions from CSV or API."""
    try:
        if strategy._exchange == 'mimic':
            pass  # Implement later
        elif strategy._exchange not in ('mimic', 'pancakeswap'):
            cash = strategy.broker.getcash()
            strategy.stake_to_use = cash
            print(cinfo(f"Available USDT: {strategy.stake_to_use}"))

            if not hasattr(strategy, 'active_orders') or strategy.active_orders is None:
                strategy.active_orders = []

            for data in strategy.datas:
                symbol = strategy.symbol
                print(cinfo(f"Loading trade data for symbol: {symbol}"))

                try:
                    loaded_orders = OrderTracker.load_active_orders_from_csv(symbol)
                    if loaded_orders:
                        strategy.active_orders = loaded_orders
                        strategy._sync_state_from_active_orders()
                        print(cgood(f"Loaded {len(loaded_orders)} orders from CSV"))
                        continue
                    else:
                        print(cwarn("No active orders in CSV, falling back to API"))
                except Exception as e:
                    print(cerr(f"Error loading from CSV: {e}"))

                position_infos = strategy.broker.get_all_positions(data)
                if not position_infos:
                    print(cwarn(f"No positions found for {symbol}"))
                    continue

                print(cinfo(f"Found {len(position_infos)} open positions"))

                for position_info in position_infos:
                    if position_info['size'] > 0:
                        entry_info = strategy.broker.get_entry_price(symbol, position_info['id'])
                        if entry_info and entry_info['trade']:
                            entry_trade = entry_info['trade']
                            entry_price = entry_trade.price
                            entry_size = entry_trade.size
                            entry_time = datetime.fromtimestamp(entry_trade.timestamp / 1000)

                            strategy.entry_prices.append(entry_price)
                            strategy.sizes.append(entry_size)

                            if not strategy.first_entry_price:
                                strategy.first_entry_price = entry_price

                            order_tracker = OrderTracker(
                                entry_price=entry_price,
                                size=entry_size,
                                take_profit_pct=strategy.params.take_profit,
                                symbol=symbol,
                                order_type="BUY",
                                backtest=strategy.params.backtest
                            )
                            order_tracker.timestamp = entry_time
                            order_tracker.tracker_id = str(position_info['id'])
                            strategy.active_orders.append(order_tracker)

                if strategy.entry_prices or strategy.active_orders:
                    strategy._sync_state_from_active_orders()
                    print(cgood(f"Loaded {len(strategy.active_orders)} positions from API"))

        elif strategy._exchange == 'pancakeswap':
            if not hasattr(strategy, 'active_orders') or strategy.active_orders is None:
                strategy.active_orders = []

            for data in strategy.datas:
                symbol = strategy.symbol
                try:
                    loaded_orders = OrderTracker.load_active_orders_from_csv(symbol)
                    if loaded_orders:
                        print(cgood(f"Loaded {len(loaded_orders)} orders from CSV"))
                        strategy.active_orders = loaded_orders
                        strategy._sync_state_from_active_orders()
                    else:
                        print(cwarn("No active orders found, starting fresh"))
                except Exception as e:
                    print(cerr(f"Error loading from CSV: {e}"))

    except Exception as e:
        print(cerr(f"Error loading trade data: {e}"))
        traceback.print_exc()
        strategy.reset_position_state()


class ExchangeAdapter:
    """
    Stateless facade over the live-exchange bootstrap helpers above.

    All state (pcswap, web3order_queue, exchange/account/asset, active_orders)
    lives on the strategy instance; the adapter only moves the code out of
    the god class.
    """
    init_live = staticmethod(_init_live)
    process = staticmethod(_process)
    enqueue = staticmethod(_enqueue)
    load_trade_data = staticmethod(_load_trade_data)
