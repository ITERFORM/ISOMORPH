from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
import backtrader as bt
import numpy as np
import os
import csv
import sys
import traceback
import multiprocessing

from backtrader.TransparencyPatch import TransparencyPatch
optimized_patch = TransparencyPatch()


def activate_patch(debug: bool = False):
    optimized_patch.debug = debug
    optimized_patch.apply_indicator_patch()


def capture_patch(strategy):
    optimized_patch.capture_patch_fast(strategy)


# === Console Formatting Utilities ===
try:
    from colorama import init as colorama_init, Fore, Style
    colorama_init(autoreset=True)
    COLORAMA = True
except Exception:
    COLORAMA = False

    class _NoColor:
        def __getattr__(self, name):
            return ''

    Fore = Style = _NoColor()


def cinfo(msg):   return f"{Fore.CYAN}ℹ {msg}{Style.RESET_ALL}" if COLORAMA else f"[i] {msg}"
def cgood(msg):   return f"{Fore.GREEN}✔ {msg}{Style.RESET_ALL}" if COLORAMA else f"[OK] {msg}"
def cwarn(msg):   return f"{Fore.YELLOW}⚠ {msg}{Style.RESET_ALL}" if COLORAMA else f"[!] {msg}"
def cerr(msg):    return f"{Fore.RED}✘ {msg}{Style.RESET_ALL}" if COLORAMA else f"[x] {msg}"


def chead(title, char='━', color=Fore.MAGENTA):
    line = char * max(10, len(title) + 8)
    if COLORAMA:
        return f"{color}{line}\n  {title}\n{line}{Style.RESET_ALL}"
    return f"{line}\n  {title}\n{line}"


def csep(char='─', width=80, color=Fore.BLUE):
    if COLORAMA:
        return f"{color}{char*width}{Style.RESET_ALL}"
    return char * width


def fmt_num(val, prec=8, width=None, plus=False):
    if isinstance(val, (int, float)):
        s = f"{val:+.{prec}f}" if plus else f"{val:.{prec}f}"
    else:
        s = str(val)
    if width:
        return s.rjust(width)
    return s


INIT_CASH = 1000.0


def setup_logger(name, log_file, level=logging.INFO):
    """Rotating file logger. strategies used to get this via live_functions."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    handler = RotatingFileHandler(log_file, maxBytes=10_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
    logger.setLevel(level)
    logger.addHandler(handler)
    return logger


def _detect_default_base_dir() -> str:
    """
    Detect a sane default base directory for OrderTracker:

    - If running inside a virtualenv/venv:
        -> <venv_root>/.OrderTracker_Live
          e.g. /home/user/project/.priv/.OrderTracker_Live

    - Otherwise:
        -> <cwd>/.OrderTracker_Live
    """
    prefix = getattr(sys, "prefix", None)
    base_prefix = getattr(sys, "base_prefix", None)

    in_venv = (
        prefix is not None
        and base_prefix is not None
        and os.path.isdir(prefix)
        and prefix != base_prefix
    )

    if in_venv:
        # venv root (e.g. /home/alca/projects/BTQuant/.priv)
        return os.path.join(prefix, ".OrderTracker_Live")

    # Fallback: local to current working directory
    return os.path.join(os.getcwd(), ".OrderTracker_Live")


class CustomData(bt.feeds.PolarsData):
    params = (
        ('Datetime', 'datetime'),
        ('open', 'open'),
        ('high', 'high'),
        ('low', 'low'),
        ('close', 'close'),
        ('volume', 'volume'),
        ('openinterest', None)
    )


class CustomSQN(bt.Analyzer):
    params = (('compressionFactor', 1e6),)

    def __init__(self):
        super(CustomSQN, self).__init__()
        self.pnl = []
        self.count = 0

    def notify_trade(self, trade):
        if trade.status == trade.Closed:
            self.pnl.append(trade.pnlcomm / self.p.compressionFactor)
            self.count += 1

    def stop(self):
        if self.count > 1:
            pnl_array = np.array(self.pnl)
            sqrt_n = np.sqrt(len(pnl_array))
            sqn = sqrt_n * np.mean(pnl_array) / np.std(pnl_array, ddof=1)
            self.rets['sqn'] = sqn
            self.rets['trades'] = self.count
        else:
            self.rets['sqn'] = 0.0
            self.rets['trades'] = self.count


class BuySellArrows(bt.observers.BuySell):
    def next(self):
        super().next()

        if self.lines.buy[0]:
            self.lines.buy[0] -= self.data.low[0] * 0.02

        if self.lines.sell[0]:
            self.lines.sell[0] += self.data.high[0] * 0.02

    plotlines = dict(
        buy=dict(marker='$⇧$', markersize=8.0),
        sell=dict(marker='$⇩$', markersize=8.0)
    )


class OrderTracker:
    """
    Tracks individual orders/positions with automatic CSV persistence.
    Completely independent - strategies don't need to manage this directly.
    Supports separate CSV files per symbol.

    CSV persistence is DISABLED during:
    - Backtests (backtest=True)
    - Bulk operations (bulk=True)
    - Optuna optimizations (optuna=True)

    CSV files are stored in a dedicated folder:
    - Default: inside current venv (e.g. .priv/.OrderTracker_Live)
    - Fallback: ./ .OrderTracker_Live in CWD
    """

    _order_counter = 0
    _persistence_enabled = True  # Global flag to disable CSV operations
    _base_dir = _detect_default_base_dir()  # Default folder for CSV files

    def __init__(
        self,
        entry_price,
        size,
        take_profit_pct,
        symbol=None,
        order_type="BUY",
        backtest=False,
        bulk=False,
        optuna=False,
        data_datetime=None,
    ):
        self.entry_price = entry_price
        self.size = size
        self.take_profit_price = entry_price * (1 + take_profit_pct / 100)
        self.executed = True
        self.backtest = backtest
        self.bulk = bulk
        self.optuna = optuna

        OrderTracker._order_counter += 1
        self.tracker_id = (
            f"order_{OrderTracker._order_counter}_"
            f"{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
        )
        self.timestamp = data_datetime if data_datetime else datetime.now()

        if symbol is None or (hasattr(symbol, "is_empty") and symbol.is_empty()):
            symbol = "UNKNOWN"
        elif hasattr(symbol, "__len__") and len(symbol) == 0:
            symbol = "UNKNOWN"
        elif isinstance(symbol, (str, int, float)) and not symbol:
            symbol = "UNKNOWN"

        self.symbol = symbol
        self.order_type = order_type
        self.closed = False
        self.exit_price = None
        self.exit_timestamp = None
        self.profit_pct = None

        # Only save to CSV if NOT in backtest/bulk/optuna mode
        if self._should_persist():
            self.save_to_csv()

    # ------------------------------------------------------------------
    # Base directory helpers
    # ------------------------------------------------------------------
    @classmethod
    def set_base_dir(cls, path: str):
        """Set custom base directory for all CSV files."""
        cls._base_dir = path

    @classmethod
    def get_base_dir(cls) -> str:
        """Get current base directory (absolute path)."""
        base = cls._base_dir
        if not os.path.isabs(base):
            base = os.path.abspath(base)
        return base

    @classmethod
    def _ensure_base_dir(cls) -> str:
        """Ensure that the base directory exists on disk."""
        base = cls.get_base_dir()
        os.makedirs(base, exist_ok=True)
        return base

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _should_persist(self) -> bool:
        """
        Determine if CSV persistence should be enabled.
        Returns False for backtest, bulk, optuna, or if globally disabled.
        """
        # Check global flag first
        if not OrderTracker._persistence_enabled:
            return False

        # Disable for backtest, bulk, or optuna.
        # backtest=None means "unspecified" -> it IS a backtest. Plain truthiness
        # let every such run append its orders to the CSV forever.
        if self.backtest is not False or self.bulk or self.optuna:
            return False

        return True

    def _get_csv_file(self) -> str:
        """Return the CSV filename for this symbol (full path)."""
        safe_symbol = self.symbol.replace("/", "_") if self.symbol else "unknown"
        base_dir = self._ensure_base_dir()
        return os.path.join(base_dir, f"{safe_symbol}_order_tracker.csv")

    @classmethod
    def _get_csv_file_for_symbol(cls, symbol: str) -> str:
        """Return CSV filename (full path) for a given symbol."""
        if not symbol:
            safe_symbol = "unknown"
        else:
            safe_symbol = symbol.replace("/", "_")
        base_dir = cls._ensure_base_dir()
        return os.path.join(base_dir, f"{safe_symbol}_order_tracker.csv")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def close_order(self, exit_price, exit_datetime=None):
        self.closed = True
        self.exit_price = exit_price
        self.exit_timestamp = exit_datetime if exit_datetime else datetime.now()
        if self.order_type == "BUY":
            self.profit_pct = ((exit_price / self.entry_price) - 1) * 100
        else:
            self.profit_pct = ((self.entry_price / exit_price) - 1) * 100

        # Only update CSV if persistence is enabled
        if self._should_persist():
            self.update_csv()

    def save_to_csv(self):
        """Save order to CSV - only called if _should_persist() returns True."""
        csv_file = self._get_csv_file()
        # Ensure directory exists
        self._ensure_base_dir()
        file_exists = os.path.isfile(csv_file)

        with open(csv_file, "a", newline="") as f:
            fieldnames = [
                "tracker_id",
                "symbol",
                "order_type",
                "entry_price",
                "size",
                "take_profit_price",
                "timestamp",
                "closed",
                "exit_price",
                "exit_timestamp",
                "profit_pct",
            ]
            writer = csv.DictWriter(f, fieldnames=fieldnames)

            if not file_exists:
                writer.writeheader()

            writer.writerow(
                {
                    "tracker_id": self.tracker_id,
                    "symbol": self.symbol,
                    "order_type": self.order_type,
                    "entry_price": f"{self.entry_price:.8f}",
                    "size": f"{self.size:.10f}",
                    "take_profit_price": f"{self.take_profit_price:.8f}",
                    "timestamp": self.timestamp.isoformat(),
                    "closed": self.closed,
                    "exit_price": f"{self.exit_price:.8f}"
                    if self.exit_price
                    else "",
                    "exit_timestamp": self.exit_timestamp.isoformat()
                    if self.exit_timestamp
                    else "",
                    "profit_pct": f"{self.profit_pct:.4f}"
                    if self.profit_pct is not None
                    else "",
                }
            )
            f.flush()
            os.fsync(f.fileno())

    def update_csv(self):
        """Update CSV - only called if _should_persist() returns True."""
        try:
            csv_file = self._get_csv_file()
            # Ensure directory exists
            self._ensure_base_dir()

            if not os.path.isfile(csv_file):
                self.save_to_csv()
                return

            temp_file = f"{csv_file}.tmp"
            modified = False

            with open(csv_file, "r", newline="") as infile, open(
                temp_file, "w", newline=""
            ) as outfile:
                reader = csv.DictReader(infile)
                fieldnames = reader.fieldnames
                writer = csv.DictWriter(outfile, fieldnames=fieldnames)
                writer.writeheader()

                for row in reader:
                    if row["tracker_id"] == self.tracker_id:
                        row["closed"] = "True"
                        row["exit_price"] = f"{self.exit_price:.8f}"
                        row["exit_timestamp"] = self.exit_timestamp.isoformat()
                        row["profit_pct"] = f"{self.profit_pct:.4f}"
                        modified = True
                    writer.writerow(row)

            os.replace(temp_file, csv_file)

            if not modified:
                self.save_to_csv()

        except Exception as e:
            print(f"Error updating CSV: {e}")
            traceback.print_exc()

    @classmethod
    def load_active_orders_from_csv(
        cls, symbol=None, backtest=False, bulk=False, optuna=False
    ):
        """
        Load active orders from CSV.
        Returns empty list if in backtest/bulk/optuna mode.
        """
        # Never load from CSV during backtest, bulk, or optuna
        if backtest or bulk or optuna or not cls._persistence_enabled:
            return []

        active_orders = []
        try:
            if not symbol:
                return active_orders

            csv_file = cls._get_csv_file_for_symbol(symbol)
            if not os.path.isfile(csv_file):
                return active_orders

            with open(csv_file, "r", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if row["closed"].lower() == "false":
                        order = cls.__new__(cls)
                        order.entry_price = float(row["entry_price"])
                        order.size = float(row["size"])
                        order.take_profit_price = float(row["take_profit_price"])
                        order.executed = True
                        order.tracker_id = row["tracker_id"]
                        order.timestamp = (
                            datetime.fromisoformat(row["timestamp"])
                            if row["timestamp"]
                            else datetime.now()
                        )
                        order.symbol = row["symbol"]
                        order.order_type = row["order_type"]
                        order.closed = False
                        order.exit_price = None
                        order.exit_timestamp = None
                        order.profit_pct = None
                        order.backtest = backtest
                        order.bulk = bulk
                        order.optuna = optuna

                        active_orders.append(order)
            return active_orders
        except Exception as e:
            print(f"Error loading orders from CSV: {e}")
            traceback.print_exc()
            return []

    @classmethod
    def disable_persistence(cls):
        """Globally disable CSV persistence (useful for bulk/optuna operations)."""
        cls._persistence_enabled = False

    @classmethod
    def enable_persistence(cls):
        """Re-enable CSV persistence."""
        cls._persistence_enabled = True


class BaseStrategy(bt.Strategy):
    params = (
        ('init_cash', INIT_CASH),
        ('exchange', None),
        ('account', None),
        ('asset', None),
        ('amount', None),
        ('coin', None),
        ('collateral', None),
        ('debug', False),
        ('capture_data', False),
        ('backtest', True),
        ('bulk', False),      # Flag for bulk operations
        ('optuna', False),    # Flag for optuna optimization
        ('quantstats', None),
        ('use_stoploss', None),
        ('pnl', None),
        ('final_value', None),
        ('channel', ""),
        ('symbol', ""),
        ('stop_loss', 0),
        ('stop_trail', 0),
        ('take_profit', 0),
        ('percent_sizer', 0),
        ('order_cooldown', 0),
        ('enable_alerts', False),
        ('alert_channel', None)
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        # Lazy import: the delegation modules import .base at module level,
        # so importing them here avoids an import cycle.
        from .alerts import AlertService
        from .orders import OrderPipeline
        from .sizing import PositionSizer
        from .exchanges import ExchangeAdapter
        self._alert_service = AlertService
        self._order_pipeline = OrderPipeline
        self._position_sizer = PositionSizer
        self._exchange_adapter = ExchangeAdapter

        # Core data references
        self.dataclose = self.datas[0].close
        self.symbol = self.p.asset or self.p.symbol
        self.live_data = False      # True only when feed is LIVE
        self._warming_up = False    # True during DELAYED phase

        # Auto-initialize all tracking variables - strategies don't need to do this
        self._init_position_tracking()
        self._init_metrics()

        # Backtesting setup
        if self._is_backtest:
            BuySellArrows(self.data0, barplot=True)

        if hasattr(self.datas[0], '_dataname'):
            symbol = self.symbol or 'UNKNOWN'
            loaded = OrderTracker.load_active_orders_from_csv(
                symbol=symbol,
                backtest=self.params.backtest,
                bulk=self.params.bulk,
                optuna=self.params.optuna
            )
            if loaded:
                self.active_orders = loaded
                self._sync_state_from_active_orders()

        if self.p.capture_data:
            activate_patch(debug=False)

        # Live trading setup. backtest=None means "not specified" -> treat as backtest,
        # otherwise a strategy without a live exchange dies in init_live_trading().
        if not self._is_backtest and self.p.exchange:
            self.init_live_trading()

    def _init_position_tracking(self):
        """Initialize all position tracking variables - strategies don't need to touch these"""
        self.conditions_checked = False
        self.entry_price = None
        self.take_profit_price = None
        self.first_entry_price = None
        self.stop_loss_price = None
        self.buy_executed = False
        self.average_entry_price = None
        self.usdt_amount = None
        self.stake_to_use = None
        self.stake_to_sell = None
        self.stake = None
        self.order = None
        self.DCA = False
        self.in_position = False

        # Order tracking - centralized
        self.entry_prices = []
        self.sizes = []
        self.short_entry_prices = []
        self.short_sizes = []
        self.active_orders = []

        # Timing and cooldown
        self.last_order_time = 0
        self.order_cooldown = self.p.order_cooldown
        self.position_count = 0
        self.position_history = []

        # Short position tracking
        self.average_short_price = None
        self.first_short_entry_price = None
        self.short_take_profit_price = None
        self.short_average_entry_price = 0
        self.short_executed = False
        self.short_count = 0

        # Live-trading state
        self.last_close = None
        self.amount = None
        self._live_broker = None
        self._live_feed = None
        self._last_order_id = None
        self.alert_loop = None
        self.alert_thread = None
        self.alert_manager = None
        self.telegram_service = None

        # Debug/reporting
        self.print_counter = 0
        self.live_data = False


    def _init_metrics(self):
        """Initialize performance metrics"""
        self.init_cash = self.params.init_cash
        self.total_cash_added = 0
        self.total_pnl = 0.0
        self.total_wins = 0
        self.total_losses = 0
        self.total_trades = 0
        self.win_rate = 0
        self.final_value = 0.0

    # ==========================================================================
    # STATE SYNC + STRATEGY INTERFACE
    # ==========================================================================
    def _sync_state_from_active_orders(self):
        self._order_pipeline.sync_from_active_orders(self)

    def buy_or_short_condition(self):
        return False

    def dca_or_short_condition(self):
        return False

    def sell_or_cover_condition(self):
        return False

    def check_stop_loss(self):
        return False

    def _determine_size(self):
        return self._position_sizer.determine(self)

    def create_order(self, action="BUY", size=None, price=None):
        return self._order_pipeline.create(self, action=action, size=size, price=price)

    def close_order(self, order_tracker, exit_price=None):
        return self._order_pipeline.close(self, order_tracker, exit_price)

    def calc_averages(self):
        self._order_pipeline.calc_averages(self)

    def reset_position_state(self):
        self._order_pipeline.reset(self)

    @property
    def _is_backtest(self):
        """backtest=None means 'not specified' -> backtest. Explicit False selects live."""
        return self.p.backtest is not False

    @property
    def _exchange(self):
        return (self.p.exchange or "").lower()

    # ==========================================================================
    # LIVE / EXCHANGE DELEGATION
    # ==========================================================================
    def init_live_trading(self):
        self._exchange_adapter.init_live(self)

    def _init_alert_system(self, session="._"):
        self._alert_service.init(self, session)

    def send_alert(self, message):
        self._alert_service.send(self, message)

    def process_web3orders(self):
        self._exchange_adapter.process(self)

    def enqueue_web3order(self, action, **params):
        self._exchange_adapter.enqueue(self, action, **params)

    def load_trade_data(self):
        self._exchange_adapter.load_trade_data(self)

    def calculate_position_size(self):
        return self._position_sizer.calculate(self)

    # ==========================================================================
    # CORE LIFECYCLE METHODS
    # ==========================================================================
    def start(self):
        """Called once at the start of the backtest/live session"""
        if not self._is_backtest:
            if self._exchange == "pancakeswap":
                print(chead(f"BTQuant initialized for {self.p.exchange}"))
                self.load_trade_data()
            else:
                print(chead(f"BTQuant initialized for {self.p.exchange}"))
                self.load_trade_data()

                try:
                    for data in self.datas:
                        symbol = getattr(data, 'symbol', '')
                        currency = symbol.split('/')[0]

                        try:
                            pos_obj = self.broker.getposition(data)
                            actual_position = pos_obj.size if hasattr(pos_obj, 'size') else float(pos_obj)
                        except:  # noqa: E722
                            try:
                                actual_position = float(self.broker.store.getposition(currency))
                            except:  # noqa: E722
                                actual_position = 0.0

                        print(cinfo(f"Validated position for {currency}: {actual_position}"))

                        if actual_position > 0 and (not self.buy_executed or not self.entry_prices):
                            print(cwarn(f"Ensuring position tracking for {actual_position} {currency}"))
                            try:
                                position_info = self.broker.get_position_info(data)
                                if position_info['size'] > 0:
                                    self.entry_price = position_info['price']
                                    self.entry_prices = [self.entry_price]
                                    self.sizes = [actual_position]
                                    self.first_entry_price = self.entry_price
                                    self.buy_executed = True
                                    self.DCA = True
                                    self.calc_averages()

                                    order_tracker = OrderTracker(
                                        entry_price=self.entry_price,
                                        size=actual_position,
                                        take_profit_pct=self.params.take_profit,
                                        symbol=symbol,
                                        order_type="BUY",
                                        backtest=False
                                    )
                                    self.active_orders.append(order_tracker)
                                    print(cgood("Added existing position to tracking"))
                            except Exception as inner_e:
                                print(cerr(f"Error initializing tracking: {inner_e}"))
                except Exception as e:
                    print(cerr(f"Error during validation: {e}"))
                    traceback.print_exc()

    def next(self):
        """Called for every data point - this is where strategy logic runs"""
        if self.p.capture_data:
            capture_patch(self)

        self.conditions_checked = False

        # MODE FLAGS
        # backtest=None means "unspecified" -> treat as backtest. bool(None) is False,
        # which would route a strategy into the live/warmup branch and skip EVERY bar.
        is_backtest = self._is_backtest
        is_live_trading = not is_backtest
        is_live_data = bool(getattr(self, 'live_data', False))

        # ─────────────────────────────────────────
        # 1) LIVE run but still on historical warmup (DELAYED)
        #    → indicators warm, NO trades, NO state changes
        # ─────────────────────────────────────────
        if is_live_trading and not is_live_data:
            # Let indicators update, but DON'T size or execute anything
            if self.p.debug:
                # optional one-liner so you see warmup is happening
                # print(f"[{self.data.datetime.datetime(0)}] WARMUP (no trades)")
                pass
            return  # EARLY EXIT: warmup only

        # From here on we are either:
        #  - pure backtest      (is_backtest True), or
        #  - live + LIVE data   (is_live_trading True AND is_live_data True)

        # Position sizing (shared for backtest + live once live_data=True)
        if self.dataclose[0] > 0:
            self.stake = self.broker.getcash() * self.p.percent_sizer / self.dataclose
        else:
            self.stake = 0

        # Debug output only when we're "active" (backtest or true live)
        if self.p.debug and (is_backtest or (is_live_trading and is_live_data)):
            if self.buy_executed:
                self.print_counter += 1
            if self.print_counter % 15 == 0:
                pos = "OPEN" if self.buy_executed else "FLAT"
                dca = "DCA" if self.DCA else "-"
                price = fmt_num(self.data.close[0], 6)
                cash = fmt_num(self.broker.getcash(), 2)
                print(
                    f"{Fore.WHITE if COLORAMA else ''}⏱ {datetime.now().strftime('%H:%M:%S')} "
                    f"| {self.symbol or ''} | {pos} {dca} | Px {price} | Cash {cash}"
                    f"{Style.RESET_ALL if COLORAMA else ''}"
                )
                if (
                    self.buy_executed
                    and getattr(self, "average_entry_price", None)
                    and getattr(self, "take_profit_price", None)
                ):
                    print(chead("Position Report", char='─', color=Fore.BLUE))
                    print(f"Price:        {fmt_num(self.data.close[0], prec=9)}")
                    print(f"Entry (avg):  {fmt_num(self.average_entry_price, prec=9)}")
                    print(f"Take Profit:  {fmt_num(self.take_profit_price, prec=9)}")
                    print(csep('─', 60, color=Fore.BLUE))

        # ─────────────────────────────────────────
        # 2) Execute strategy logic
        #    - backtest: on all bars
        #    - live: only once data is LIVE
        # ─────────────────────────────────────────
        self._execute_strategy_logic()

    def _execute_strategy_logic(self):
        """
        Centralized strategy execution logic - same for backtest and live
        Automatically handles the order flow, strategies just override the condition methods
        """
        # Check cash before DCA in backtest mode
        if self._is_backtest and self.broker.getcash() < 10.0:
            if self.p.debug:
                print(cwarn('Insufficient cash for new orders'))
            # Still allow exits
            if self.buy_executed:
                self.sell_or_cover_condition()
            self.conditions_checked = True
            return

        if not self.buy_executed:
            # No position - look for entry
            if self.buy_or_short_condition():
                self.conditions_checked = True
                return

        elif self.DCA and self.buy_executed:
            # Position open with DCA enabled
            # First check exits
            if self.sell_or_cover_condition():
                self.conditions_checked = True
                return
            # Then check for DCA opportunity
            self.dca_or_short_condition()

        elif self.buy_executed:
            # Position open without DCA
            self.sell_or_cover_condition()

        self.conditions_checked = True

    # ==========================================================================
    # REPORTING & VISUALIZATION
    # ==========================================================================
    def report_positions(self):
        """Print a compact, perfectly aligned ACTIVE POSITIONS table."""
        if not self.active_orders:
            print(f"\n{Fore.YELLOW if COLORAMA else ''}📊 No active positions to display{Style.RESET_ALL if COLORAMA else ''}\n")
            return

        data_rows = []
        now = datetime.now()
        price = self.data.close[0]

        for t in self.active_orders:
            pnl = (price / t.entry_price - 1) * 100
            hours = (now - t.timestamp).total_seconds() / 3600 if t.timestamp else 0

            if hours < 1:
                time_s = f"{hours * 60:.0f}m"
            elif hours < 24:
                time_s = f"{hours:.0f}h"
            else:
                time_s = f"{hours / 24:.1f}d"

            data_rows.append({
                'entry': f"{t.entry_price:.8f}",
                'size': f"{t.size:,.4f}",
                'tp': f"{t.take_profit_price:.8f}",
                'pnl': f"{pnl:+.2f}%",
                'pnl_val': pnl,
                'time': time_s
            })

        w_entry = max(12, max(len(r['entry']) for r in data_rows))
        w_size = max(12, max(len(r['size']) for r in data_rows))
        w_tp = max(13, max(len(r['tp']) for r in data_rows))
        w_pnl = max(7, max(len(r['pnl']) for r in data_rows))
        w_time = max(6, max(len(r['time']) for r in data_rows))

        total_width = w_entry + w_size + w_tp + w_pnl + w_time + 18

        print()
        print(f"{Fore.CYAN if COLORAMA else ''}{'═' * total_width}{Style.RESET_ALL if COLORAMA else ''}")
        title = "📈 ACTIVE POSITIONS"
        print(f"{Fore.CYAN if COLORAMA else ''}║{Style.RESET_ALL if COLORAMA else ''} {Fore.WHITE + Style.BRIGHT if COLORAMA else ''}{title.center(total_width - 4)}{Style.RESET_ALL if COLORAMA else ''} {Fore.CYAN if COLORAMA else ''}║{Style.RESET_ALL if COLORAMA else ''}")
        print(f"{Fore.CYAN if COLORAMA else ''}{'═' * total_width}{Style.RESET_ALL if COLORAMA else ''}")

        top = f"╭{'─' * (w_entry + 2)}┬{'─' * (w_size + 2)}┬{'─' * (w_tp + 2)}┬{'─' * (w_pnl + 2)}┬{'─' * (w_time + 2)}╮"
        print(f"{Fore.BLUE if COLORAMA else ''}{top}{Style.RESET_ALL if COLORAMA else ''}")

        h1 = "💰 Entry Price".center(w_entry)
        h2 = "📊 Size".center(w_size + 1)
        h3 = "🎯 Take Profit".center(w_tp + 1)
        h4 = "📈 P/L".center(w_pnl + 1)
        h5 = "⏱️ Time".center(w_time + 3)
        print(f"│{h1}│{h2}│{h3}│{h4}│{h5}│")

        mid = f"├{'─' * (w_entry + 2)}┼{'─' * (w_size + 2)}┼{'─' * (w_tp + 2)}┼{'─' * (w_pnl + 2)}┼{'─' * (w_time + 2)}┤"
        print(f"{Fore.BLUE if COLORAMA else ''}{mid}{Style.RESET_ALL if COLORAMA else ''}")

        for row in data_rows:
            c1 = row['entry'].rjust(w_entry)
            c2 = row['size'].rjust(w_size)
            c3 = row['tp'].rjust(w_tp)
            c4 = row['pnl'].rjust(w_pnl)
            c5 = row['time'].rjust(w_time)

            if COLORAMA:
                if row['pnl_val'] > 0:
                    c4 = f"{Fore.GREEN}{c4}{Style.RESET_ALL}"
                elif row['pnl_val'] < 0:
                    c4 = f"{Fore.RED}{c4}{Style.RESET_ALL}"
                else:
                    c4 = f"{Fore.YELLOW}{c4}{Style.RESET_ALL}"

            print(f"│ {c1} │ {c2} │ {c3} │ {c4} │ {c5} │")

        bot = f"╰{'─' * (w_entry + 2)}┴{'─' * (w_size + 2)}┴{'─' * (w_tp + 2)}┴{'─' * (w_pnl + 2)}┴{'─' * (w_time + 2)}╯"
        print(f"{Fore.BLUE if COLORAMA else ''}{bot}{Style.RESET_ALL if COLORAMA else ''}")

        total = sum(t.entry_price * t.size for t in self.active_orders)
        avg = sum((price / t.entry_price - 1) * 100 for t in self.active_orders) / len(self.active_orders)
        summary = f"📊 {len(self.active_orders)} positions │ Total ${total:,.2f} │ Avg P/L {avg:+.2f}%"

        if COLORAMA:
            print(f"\n{Fore.CYAN + Style.BRIGHT}{summary}{Style.RESET_ALL}\n")
        else:
            print(f"\n{summary}\n")

    # ==========================================================================
    # BACKTRADER NOTIFICATION HANDLERS
    # ==========================================================================
    def notify_data(self, data, status, *args, **kwargs):
        """
        Track data status so we know when we are:
        - DELAYED  -> historical warmup in live run (no new trades)
        - LIVE     -> true live trading (respect existing positions)
        """
        if status == data.DELAYED:
            # Historical warmup for live session
            self.live_data = False
            self._warming_up = True

            if self.p.debug:
                print("[BaseStrategy] Data DELAYED (historical warmup active)")

        elif status == data.LIVE:
            # Live trading – DO NOT reset existing orders/position state,
            # they come from exchange/CSV and should be respected.
            self.live_data = True
            self._warming_up = False

            if self.p.debug:
                print("[BaseStrategy] Data LIVE (preserving existing positions)")

        else:
            # NOTSUBSCRIBED / other statuses
            self.live_data = False
            # keep _warming_up as-is
            if self.p.debug:
                print(f"[BaseStrategy] Data status: {status}")

    def notify_order(self, order):
        """Handle order execution notifications"""
        if order.status in [order.Completed]:
            if order.isbuy():
                # Update the last order tracker with the broker's order reference
                if hasattr(self, 'active_orders') and self.active_orders:
                    # Backtrader might assign an order ID, but we use tracker_id
                    pass
                self.action = "buy"
                self.buyprice = order.executed.price
                self.buycomm = order.executed.comm
            else:
                self.action = "sell"

            self.bar_executed = len(self)

        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            if self.p.debug:
                print(cerr(f"Order {order.status}: Canceled={order.status == order.Canceled}, "
                          f"Margin={order.status == order.Margin}, Rejected={order.status == order.Rejected}"))

        self.order = None

    def notify_trade(self, trade):
        """Handle trade close notifications"""
        if trade.isclosed:
            self.total_trades += 1
            self.total_pnl += trade.pnl

            if trade.pnl > 0:
                self.total_wins += 1
            else:
                self.total_losses += 1

            self.win_rate = (self.total_wins / self.total_trades) * 100 if self.total_trades > 0 else 0

    def notify_cashvalue(self, cash, value):
        """Handle cash/value updates"""
        self.cash = cash
        self.value = value

    def stop(self):
        """Called when strategy stops - print results and cleanup"""
        in_bulk_mode = (
            "FORK" in multiprocessing.current_process().name.upper() or
            "SPAWN" in multiprocessing.current_process().name.upper()
        )
        if in_bulk_mode or self.p.optuna:
            return
        if self._is_backtest and not self.p.quantstats:
            self.final_value = self.broker.getvalue()
            print("\n" + "=" * 120)
            print(chead("STRATEGY BACKTEST RESULTS", char='═'))
            print("=" * 120)
            print("+-------------------------------------+-----------------+-------------+-----------+------------+----------------+--------------+--------+")
            print("| Strategy                            | Initial Capital | Final Value | Total P&L | Return (%) | Avg Return (%) | Win Rate (%) | Trades |")
            print("+-------------------------------------+-----------------+-------------+-----------+------------+----------------+--------------+--------+")
            print("| {0:<35} | {1:<15} | {2:<11} | {3:<9} | {4:<10} | {5:<14} | {6:<12} | {7:<6} |".format(
                self.__class__.__name__[:35],
                f"${self.init_cash:,.2f}",
                f"${self.final_value:,.2f}",
                f"${self.total_pnl:,.2f}",
                f"{(self.total_pnl / self.init_cash * 100):.2f}%",
                f"${(self.total_pnl / self.total_trades):.2f}" if self.total_trades > 0 else "N/A",
                f"{self.win_rate:.2f}%",
                f"{self.total_wins}/{self.total_losses}"
            ))
            print("+-------------------------------------+-----------------+-------------+-----------+------------+----------------+--------------+--------+")
            print("=" * 120 + "\n")

        elif not self._is_backtest:
            # Clean up live trading resources
            self._alert_service.teardown(self)
            super().stop()


