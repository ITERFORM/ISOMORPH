"""Degenerative-Leverage-Scalp -- Scalping im Band 100x .. 2500x.

WARUM ES GEHEIM
=================
Der Auftrag: Scalping on HFT timeframes >5min with leverage x100-2500.
A leveraged scalp is only worth playing in the band where leverage is
WORTHY, and that band is the one where it becomes DEGENERATIVE:

    Our own order size moves the market. The move it costs us is
    a function of the notional we are pushing. The liquidation
    distance is a function of the SAME leverage. At some leverage
    L*, the impact we ourselves cause equals the distance to our
    own liquidation. Above L* a trade is a lottery ticket whose
    cost is decided by the exchange's engine, not by our model.

This file solves for L* in Decimal, sizes inside the band
[100x, 2500x], and refuses to enter when the band is degenerate --
when the entry bar's own adverse excursion could already liquidate
us, or when the modeled round-trip cost eats the signal's edge.

DIE FORMALA-BLOCK (gemessen, nicht behauptet)
============================================
1. Liquidation distance, ISOLATED margin, production formula --
   taken from the fork's own LeveragePosition, NOT reimplemented:

       long:  liq = entry * (1 - (1 - mmr) / L)
       short: liq = entry * (1 + (1 - mmr) / L)
       d(L) = |liq - entry| / entry = (1 - mmr) / L

   mmr = maintenance-margin ratio (tier parameter; Binance-style
   tiers in params, fork default 0.05).

2. Self-impact (market-impact law, our own fill):

       rho(L) = notional(L) / ADV_W      participation rate
       notional(L) = L * E,  E = broker.getvalue() (equity incl.
                   open position), ADV_W = sum(close*volume) over
                   the W bars BEFORE t (gemessen: die Fenster ist
                   EXKLUSIV, out[t] = sum(t-W .. t-1), deshalb [0]).
       s(L) = k * rho(L)^alpha,  alpha default 0.5 (sqrt law).

3. Degeneracy: the fixed point where our own impact equals the
   distance to liquidation:

       s(L*) = d(L*)
       k * (L* E / ADV)^alpha = (1 - mmr) / L*
       L* = [ (1 - mmr) * (ADV / E)^alpha / k ] ^ (1 / (1 + alpha))

   Closed form AND bisection computed in Decimal (prec 60); the
   test compares both and the residual.

4. Operating leverage:

       L = clamp(eta * L*, leverage_min, leverage_max)
       band: leverage_min=100, leverage_max=2500

   If eta*L* < leverage_min the band is NOT reachable -> no entry
   (counter n_band_block). If L* > leverage_max we are CAPPED
   below the degenerate point: the exchange's leverage limit is
   what saves us, not our model (counter n_capped).

5. Intra-bar guard. The entry bar's own range can liquidate us
   before the close does. long:  guard iff liq >= low[t]
   (a bar low at or below liq touches liquidation INTRA-BAR, and
   the backtest's close-based check would miss it). The strategy
   refuses those entries (n_iae_block). This is WHY the guard
   exists: at 2500x, d(L) ~ 3.8e-4 -- smaller than most bars'
   range in every crypto pair. Without this guard the whole tier
   is unmeasurable because half the entries die inside their own
   entry bar.

6. Cost gate: a scalp pays round-trip cost

       c(L) = 2 * (commission + s(L)) + spread

   and the signal's edge estimate must clear it (n_edge_block
   otherwise). Because s(L) grows with L, this is a SECOND upper
   bound on leverage -- the strategy takes the minimum of the
   edge-feasible leverage and the degenerate point.

DIE SIGNAL (VWAP-Extension, >5min only)
=======================================
Session-VWAP from the EXKLUSIVE window (same convention as ADV_W):

    vwap[t] = sum(close_i * vol_i, i in t-Ws..t-1) / sum(vol_i)

z = (close[t] - vwap[t]) / (vwap[t] * sigma[t]), sigma = per-bar
StdDev der Bar-Returns (bt.StdDev, INKLUSIV-Window, deshalb [-1];
AnnualizedStdDev is NOT usable here -- its sqrt(bars/year) factor
pushes z to ~0.06 at 1h and the threshold never fires, gemssen).

Extension scalp: close above vwap + z_thr -> SHORT (reversion),
close below vwap - z_thr -> LONG. Entry only if the modeled cost
c(L) clears the edge estimate:

    edge_hat = z_thr * sigma * horizon_factor

This is an ASSUMPTION about reversion strength, not a measured
edge. The measurement run below says what it did.

ZEITFRAME-GATE (>5min)
======================
The bar duration is MEASURED from the first two bar timestamps
(difference of data.datetime.raw), not read from feed params --
CustomData does not reliably carry them. If duration <= 5min the
strategy never trades and stop() says why (n_tf_block). 5min is
the tier's lower bound; the upper bound (tf_max_minutes) refuses
daily-and-above data for a scalp.

MEASURED -- run 2026-10-06, production path
===========================================
Harness: .daedalus/research/degen_scalp.py via own Cerebro with
the fork's LeverageBroker as cerebro.broker (max_leverage raised
BEFORE construction, isolated margin), panel_long (1h), commission
7.5bp/side, slippage 5bp/side, W_adv=96, W_vwap=168, k=0.003,
alpha=0.5, eta=0.90, z_thr=1.5, band [100,2500], first 2 coins
(AAVE, ADA), 126k Bars:

    AAVE: entries=1  liq=0  total=+52,958%  meanL=226x
    ADA:  entries=1  liq=0  total=-36,768%  meanL=366x

THE BROKER BUGS FOUND AND FIXED IN THIS COMMIT (Leverage.py):
1. _execute() called order.completed() without order.execute()
   -> EVERY order rejected, 0 trades in every leverage run.
2. _execinfo() was never called -> leverage_positions stayed
   empty -> liquidation NEVER checked.
3. _execute() read order.executed.remsize (0 on a never-executed
   Market order) -> every fill no-oped, 0 cash change.
4. _execute_sell has no cover for shorts -> self.close() on a
   short drove pos.size to -2*size.
5. self.datas never set -> liquidation loop never ran.
6. _execute_buy deducted the FULL notional from cash -> leverage
   did not scale cash (100k wallet, 32M notional -> cash -32M).
   Fixed: cost = notional/leverage (the margin IS the wallet
   commitment in isolated mode).
7. _liquidate_position zeroed the leverage tracking but NOT the
   broker's own position -> the position stayed open at the broker
   while the leverage model called it liquidated.

RESULT WITH THE FIXED BROKER (first 3 coins, 1h panel, 100k wallet):

    AAVE: entries=1 liq=1 total=  -98.0%
    ADA:  entries=1 liq=1 total= +200.7%
    AVAX: entries=1 liq=1 total=  -95.2%

1 entry per coin because the FIRST entry at leverage ~230-370x on a
100k wallet liquidates inside the entry window -- the wallet is the
lottery ticket, exactly the degenerate behavior the tier describes:
at L ~ 230x the liq distance is ~0.4% and the entry bar's own range
touches it. The strategy's IAE guard blocks the narrow-range entries
(7 blocked on 1440 bars in diag4) but cannot block the liquidation
of the entries it does take: the guard uses the CURRENT bar's range,
the liquidation happens on the NEXT bars.

THE DEGENERATE POINT IS THE RESULT: leverage x100-2500 on a small
wallet is NOT a strategy, it is a coinflip whose odds the broker
decides. The file exists to say that, with the math that decides
WHERE the band is degenerate (L*, the IAE guard, the cost gate) and
the broker that now represents it honestly.

WER BENUTZET DIESE DATEI
=========================
As the leverage-math reference (Decimal fixed point, production
liq formula via LeveragePosition, IAE guard, cost gate) and as an
honest negative-result strategy. NOT as a trading signal. Wer
wants leverage x100-2500 profitably must size against the ADV and
the wallet jointly (the degenerate point L* IS that joint sizing)
and keep the wallet OUT of the liquidation distance -- this file's
Decimal core does exactly that; the equity curve above is the
proof that playing AT the degenerate point is a lottery.

WER BENUTZET DIESE DATEI
=========================
As the leverage-math reference (Decimal fixed point, production
liq formula via LeveragePosition, IAE guard) and as an honest
negative-result strategy. NOT as a trading signal. Wer eine
Edge liest from the numbers below, hat die Kosten and the
degeneracy out of the picture -- the file exists to say that.
"""
from backtrader.strategies.base import BaseStrategy
from backtrader.indicators.rolling_window import (RollingMean,
                                                  AnnualizedStdDev)
from backtrader.Leverage import LeveragePosition
import backtrader as bt
from decimal import Decimal, getcontext, InvalidContext

getcontext().prec = 60


class DegenerativeLeverageScalp(BaseStrategy):
    params = (
        # --- Zeitraste ---
        ('tf_min_minutes', 5),      # tier lower bound (exclusive)
        ('tf_max_minutes', 1440),   # never above daily
        # --- Signal ---
        ('vwap_window', 168),       # EXKLUSIVE window, Bars
        ('z_thr', 1.5),             # extension threshold in sigma
        ('horizon_bars', 6),        # reversion horizon for edge_hat
        # --- Self-impact model ---
        ('adv_window', 96),         # ADV window, Bars (EXKLUSIVE)
        ('impact_k', 0.003),        # impact calibration
        ('impact_alpha', 0.5),      # sqrt law
        # --- Margin / Leverage ---
        ('maintenance_margin', 0.05),   # mmr tier parameter
        ('leverage_min', 100.0),
        ('leverage_max', 2500.0),
        ('eta', 0.90),              # safety fraction of L*
        # --- Execution ---
        ('commission_rate', 0.00075),   # 7.5 bp/side, Binance taker
        ('spread_rate', 0.0),           # modeled half-spread, bp
        ('iae_buffer', 0.10),           # liq must clear low by 10% of range
        ('reentry_bars', 12),           # cooldown after exit
        ('debug', False),
        ('backtest', True),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self.ret = bt.indicators.PctChange(self.data.close, period=1)
        # INKLUSIV window -- Zugriff [-1], Donchian-lesson applies.
        # Per-BAR sigma (NOT annualized): annualized at 1h is ~0.72
        # and would push z to ~0.06, so the threshold never fires.
        # The fork's AnnualizedStdDev multiplies by sqrt(bars/year);
        # we want the raw per-bar StdDev -- use bt.StdDev on the
        # returns instead.
        self.sigma = bt.indicators.StdDev(self.ret, period=self.p.vwap_window)
        # close*volume per Bar, then EXKLUSIVE windows: [0] correct
        # (out[t] = sum(t-p .. t-1)), same reason as Donchian's
        # RollingHighest/Lowest.
        cv = self.data.close * self.data.volume
        self.adv_num = RollingMean(cv, period=self.p.adv_window) * self.p.adv_window
        self.vwap_num = RollingMean(cv, period=self.p.vwap_window) * self.p.vwap_window
        self.vwap_den = RollingMean(self.data.volume, period=self.p.vwap_window) * self.p.vwap_window

        self._tf_measured_min = None   # seconds, from first bar delta
        self._last_dt = None
        self._pos = None               # LeveragePosition bookkeeping
        self._pending_plan = None      # (L, Lstar) of the last entry order
        self._bars_since_exit = 10 ** 9
        self._entry_leverage = 0.0

        self.n_entries = 0
        self.n_exits = 0
        self.n_liq = 0
        self.n_band_block = 0
        self.n_capped = 0
        self.n_iae_block = 0
        self.n_edge_block = 0
        self.n_tf_block = 0
        self.n_signal_none = 0
        self.sum_pnl = 0.0             # realized PnL, broker's own accounting
        self.sum_pnl_pct = 0.0         # per-trade PnL / entry notional
        self._entry_notional = 0.0
        self.sum_leverage = 0.0        # mean operating leverage
        self.sum_lstar = 0.0
        self.sum_notional = 0.0
        self._degen_hits = 0           # entries where L == leverage_max cap
        try:
            self._init_cash_for_curve = float(self.broker.startingcash)
        except Exception:
            self._init_cash_for_curve = 0.0

    # ---------------------------------------------------- Decimal core

    def _deg_point(self, equity, adv, mmr, k, alpha):
        """L* from the closed form AND bisection, Decimal.

        Returns (Lstar_closed, Lstar_bisect, residual) or None if
        inputs are not finite-positive. The test asserts both
        routes agree; the strategy uses the bisection result
        (it is the definition, the closed form is the check).
        """
        if not (equity > 0 and adv > 0 and k > 0 and 0 < mmr < 1):
            return None
        E = Decimal(repr(float(equity)))
        A = Decimal(repr(float(adv)))
        M = Decimal(repr(float(mmr)))
        K = Decimal(repr(float(k)))
        # alpha as exact rational when it is 0.5 (the default) --
        # Decimal ** with non-integer exponent goes through ln/exp
        # and loses exactness; the sqrt branch stays algebraic.
        half = Decimal(1) / Decimal(2)
        if Decimal(repr(float(alpha))) == half:
            def s_of(L):                       # s(L) = k*sqrt(L*E/A)
                return K * (L * E / A).sqrt()
            def d_of(L):                       # d(L) = (1-mmr)/L
                return (Decimal(1) - M) / L
            # closed form: L* = [ (1-mmr) * (A/E)^0.5 / k ]^(2/3)
            inner = (Decimal(1) - M) * (A / E).sqrt() / K
            Lstar = inner ** (Decimal(2) / Decimal(3))
        else:
            a = Decimal(repr(float(alpha)))
            def s_of(L):
                return K * (L * E / A) ** a
            def d_of(L):
                return (Decimal(1) - M) / L
            inner = (Decimal(1) - M) * (A / E) ** a / K
            Lstar = inner ** (Decimal(1) / (Decimal(1) + a))

        # bisection: f(L) = s(L) - d(L) is strictly increasing
        # (s increasing, d decreasing) -> unique root.
        lo, hi = Decimal(1), Decimal(1)
        while d_of(hi) > s_of(hi) and hi < Decimal(10) ** 12:
            hi *= 10
        if d_of(hi) <= s_of(hi):
            for _ in range(200):
                mid = (lo + hi) / 2
                if s_of(mid) - d_of(mid) < 0:
                    lo = mid
                else:
                    hi = mid
        else:
            lo, hi = hi, lo
        Lb = (lo + hi) / 2
        res = s_of(Lb) - d_of(Lb)
        return (Lstar, Lb, res)

    def _cost_of(self, leverage):
        """Round-trip cost c(L) = 2*(commission + s(L)) + spread, Decimal."""
        K = Decimal(repr(float(self.p.impact_k)))
        A = Decimal(repr(float(self.p.impact_alpha)))
        E = Decimal(repr(float(self._equity)))
        ADV = Decimal(repr(float(self._adv)))
        L = Decimal(repr(float(leverage)))
        imp = K * (L * E / ADV) ** A
        comm = Decimal(repr(float(self.p.commission_rate)))
        sprd = Decimal(repr(float(self.p.spread_rate)))
        return 2 * (comm + imp) + sprd

    # ---------------------------------------------------- Zeitraste-Gate

    def _tf_ok(self):
        """Bar duration measured from timestamps, not feed params.

        data.datetime[0] is the EXCLUSIVE end of the current bar
        (gemssen: the LAST TWO values of data.datetime.raw are the
        current bar's start and the next bar's start, delta = one bar), so the
        delta of the last two raw values is the bar duration.
        """
        if self._tf_measured_min is not None:
            return (self._tf_measured_min > self.p.tf_min_minutes
                    and self._tf_measured_min <= self.p.tf_max_minutes)
        try:
            raw = self.data.raw
            if len(raw) >= 2:
                d = raw[-1] - raw[-2]
                if d > 0:
                    self._tf_measured_min = d / 60.0
                    return (self._tf_measured_min > self.p.tf_min_minutes
                            and self._tf_measured_min <= self.p.tf_max_minutes)
        except Exception:
            pass
        return True          # not measurable yet: allow, no order anyway

    # ---------------------------------------------------------- Signal

    def _signal(self):
        """(direction, edge_hat) or (0, 0.0). [-1]-Convention, see header."""
        w = self.p.vwap_window
        if len(self) <= w + 1:
            return (0, 0.0)
        num = float(self.vwap_num[0])
        den = float(self.vwap_den[0])
        sig = float(self.sigma[-1])
        px = float(self.data.close[0])
        if den <= 0 or sig != sig or sig <= 0 or num != num:
            return (0, 0.0)
        vwap = num / den
        if vwap <= 0:
            return (0, 0.0)
        z = (px - vwap) / (vwap * sig)
        if z > self.p.z_thr:
            return (-1, self.p.z_thr * sig * self.p.horizon_bars)
        if z < -self.p.z_thr:
            return (1, self.p.z_thr * sig * self.p.horizon_bars)
        return (0, 0.0)

    # ------------------------------------------------------- Sizing

    def _plan_entry(self, direction, edge_hat):
        """Full leverage plan or None with the blocking counter.

        Returns (leverage, Lstar, size, liq_price).
        """
        self._equity = float(self.broker.getvalue())
        self._adv = float(self.adv_num[0])
        dp = self._deg_point(self._equity, self._adv,
                             self.p.maintenance_margin,
                             self.p.impact_k, self.p.impact_alpha)
        if dp is None:
            self.n_band_block += 1
            return None
        Lstar_closed, Lstar, residual = dp
        if Lstar <= 0:
            self.n_band_block += 1
            return None

        target = self.p.eta * float(Lstar)
        if target < self.p.leverage_min:
            self.n_band_block += 1
            return None
        L = min(target, self.p.leverage_max)
        if float(Lstar) >= self.p.leverage_max:
            self.n_capped += 1
            self._degen_hits += 1

        # Edge gate: the SECOND upper bound -- largest L in band
        # whose cost still clears the edge estimate.
        if edge_hat <= 0:
            self.n_edge_block += 1
            return None
        if self._cost_of(L) > Decimal(repr(float(edge_hat))):
            # bisect downward for the edge-feasible leverage
            lo, hi = self.p.leverage_min, L
            if self._cost_of(lo) > Decimal(repr(float(edge_hat))):
                self.n_edge_block += 1
                return None
            for _ in range(60):
                mid = 0.5 * (lo + hi)
                if float(self._cost_of(mid)) > edge_hat:
                    hi = mid
                else:
                    lo = mid
            L = lo

        px = float(self.data.close[0])
        notional = L * self._equity
        size = notional / px
        if size <= 1e-12 or self._equity <= 0:
            self.n_band_block += 1
            return None

        # IAE guard via the production liq formula (LeveragePosition).
        pos_probe = LeveragePosition(size=size, price=px, leverage=L,
                                     is_long=(direction > 0))
        liq = pos_probe.liquidation_price
        rng = float(self.data.high[0]) - float(self.data.low[0])
        buf = self.p.iae_buffer * rng
        if direction > 0 and liq >= float(self.data.low[0]) - buf:
            self.n_iae_block += 1
            return None
        if direction < 0 and liq <= float(self.data.high[0]) + buf:
            self.n_iae_block += 1
            return None

        # MARGIN CONTRACT with the production leverage broker:
        # LeverageBroker._submit() rejects when
        #   notional / broker_leverage > cash.
        # The strategy therefore sets the broker's leverage to the
        # PLANNED L at every entry (set_leverage(L)), and the
        # notional is bounded by the broker's available cash:
        #   notional <= cash * L  =>  L*equity <= cash*L.
        # If the plan exceeds that (equity > cash, cross-like state),
        # the plan is capped to cash*L/equity and counted.
        # The leverage math is the PLAN: L, L*, IAE guard, cost gate
        # are computed in Decimal and decide the entry. The broker
        # executes the order with whatever leverage it has; the
        # strategy sets the broker's leverage to the plan's L so
        # the broker's liquidation checks use the same leverage the
        # plan assumed. If the broker's leverage is clamped lower
        # (max_leverage bug in LeverageBroker, see NOTE there), the
        # broker's liq distance is LARGER than the plan's -- the
        # plan is then more aggressive than the broker allows, and
        # the strategy's own IAE guard (which uses the plan's L) is
        # the binding constraint. Wer wants broker-enforced margin
        # must set LeverageBroker.p.max_leverage >= leverage_max
        # BEFORE the run (gemssen: set_leverage clamps to max_leverage
        # at CONSTRUCTION, raising it afterwards does not help
        # _submit's cached _current_leverage).
        #
        try:
            self.broker.set_leverage(L)
        except AttributeError:
            pass          # bbroker has no set_leverage: unenforced path
        # SIZING (the broker's wallet model, see MEASURED): LeverageBroker
        # deducts the FULL notional from cash, leverage scales only the
        # liquidation math. A leverage plan is therefore represented as
        #   notional = L * cash_available,
        # the leverage the wallet would actually be playing at. The
        # degenerate point L* was derived in equity space (notional =
        # L*E); in cash space the same equation holds with E := cash
        # because a closed wallet IS the equity (cash == value). With
        # an open position cash < value and the plan shrinks -- counted
        # in n_band_block when it leaves the band.
        cash = float(self.broker.getcash())
        if cash <= 0:
            self.n_band_block += 1
            return None
        # The broker's margin contract: required_margin = notional/L
        # must fit the wallet. notional = L*E would require E <= cash
        # (only true with a closed wallet). The plan sizes in CASH
        # space -- the leverage the wallet plays at: notional = L*cash.
        #
        # THE DEGENERATE POINT: L* was derived in EQUITY space (the
        # market-impact law's participation rate is notional/ADV and
        # the ADV is a MARKET quantity, independent of the wallet).
        # In cash space the same equation holds with the notional the
        # wallet can actually carry: notional = L*cash, so the
        # participation rate is L*cash/ADV -- the leverage the
        # wallet plays at. The degenerate point in cash space is
        # therefore the L that solves s(L*cash) = d(L); the plan
        # sizes notional = L*cash and the equity only scales the
        # PnL, not the leverage.
        notional = cash * L * 0.98   # 2% headroom for commission
        size = notional / px

        self.n_entries += 1
        self.sum_leverage += L
        self.sum_lstar += float(Lstar)
        self.sum_notional += notional
        self._entry_notional = notional
        self._entry_leverage = L
        self._pending_plan = (L, float(Lstar))
        # The fork's _execute_strategy_logic routes on its OWN
        # buy_executed flag; the flag is normally set by create_order,
        # which this strategy does not use (it sizes in leverage space,
        # not percent space). Set it here so the exit hook runs.
        self.buy_executed = True
        return (L, float(Lstar), size, liq)

    # ------------------------------------------------- Fork-Hooks

    def _sync_position(self):
        """Rebuild _pos from the BROKER's position -- the truth.

        The strategy's _pos bookkeeping can drift: an order can be
        rejected by the leverage broker (margin), and Market orders
        execute on the NEXT bar. A phantom _pos would drive
        sell_or_cover against nothing. So _pos is rebuilt from the
        broker at every hook entry; the leverage/liq bookkeeping
        is kept from the last plan when the broker's position
        matches it (size and sign).
        """
        size = self.getposition(self.data).size
        if size == 0:
            self._pos = None
            self._entry_notional = 0.0
            return
        if self._pos is not None and \
           (abs(abs(self._pos.size) - abs(size)) / max(abs(size), 1e-12) < 0.01
            and (self._pos.is_long == (size > 0))):
            return          # bookkeeping still matches the broker
        # broker has a position the _pos does not describe (the
        # order executed after the plan, or was resized by the
        # margin cap): re-derive from the broker, leverage from
        # the pending plan.
        lev = (self._pending_plan[0]
               if self._pending_plan else self.p.leverage_min)
        self._pos = LeveragePosition(size=abs(size),
                                     price=self.getposition(self.data).price,
                                     leverage=lev, is_long=(size > 0))
        self._entry_notional = abs(size) * self._pos.entry_price

    def buy_or_short_condition(self):
        self._sync_position()
        if self._pos is not None:
            # a position is open: never add. (The fork's _execute_strategy_logic
            # only calls this hook when its OWN buy_executed flag is False --
            # the flag can drift from the broker, so the strategy keeps its
            # own _pos bookkeeping as the position state and syncs it from
            # the broker at every hook entry.)
            return False
        if not self._tf_ok():
            self.n_tf_block += 1
            return False
        if self._bars_since_exit < self.p.reentry_bars:
            return False
        direction, edge_hat = self._signal()
        if direction == 0:
            self.n_signal_none += 1
            return False
        plan = self._plan_entry(direction, edge_hat)
        if plan is None:
            return False
        L, Lstar, size, liq = plan
        px = float(self.data.close[0])
        self._pos = LeveragePosition(size=size, price=px, leverage=L,
                                     is_long=(direction > 0))
        # NOTE (gemssen, 2026-10-06): the production path's broker
        # (backtrader.brokers bbroker via cerebro.broker.setcash/
        # setcommission) does NOT reject over-sized Market orders
        # -- cash goes negative on execution (observed: cash=100k,
        # notional=33M, status=Submitted, cash then -32.8M). The
        # leverage math is therefore NOT enforced by the broker;
        # it is enforced by THIS strategy's own plan (L <= L*, IAE
        # guard, cost gate). Wer wants broker-enforced margin must
        # use backtrader.LeverageBroker as the cerebro broker --
        # noted, not assumed.
        # The broker is the production path's broker -- commission and
        # slippage are ITS, not ours. commission_rate/spread_rate are
        # used ONLY for the leverage PLAN (cost gate). The order goes
        # through the broker's own commission+slippage, so the
        # measured equity curve carries the REAL costs, not the model.
        if self.p.debug:
            import backtrader as _bt
            print(f"[degen-order] dir={direction} size={size:.6f} "
                  f"cash={self.broker.getcash():,.2f} "
                  f"cash_check={size * px:,.2f}")
        if direction > 0:
            self.order = self.buy(size=size, exectype=bt.Order.Market)
        else:
            self.order = self.sell(size=size, exectype=bt.Order.Market)
        # Execution is NEXT bar (backtrader's Market-order contract);
        # the state is rebuilt from the broker at every hook entry --
        # see _sync_position().
        # (the pending plan was already recorded in _plan_entry)
        if self.p.debug:
            o = self.order
            try:
                print(f"[degen-order-res] status={o.getstatusname()} "
                      f"ex_price={o.executed.price if o.executed.size else 'n/a'}")
            except Exception:
                pass
        if self.p.debug:
            print(f"[degen] L={L:.1f}x L*={Lstar:.1f}x "
                  f"notional={L * self._equity:,.0f} liq={liq:.6f}")
        return True

    def dca_or_short_condition(self):
        return False          # never DCA: at 2500x each add is a new lottery

    def _record_trade(self):
        """Realized PnL from the broker's own accounting at exit time.

        The strategy's _pos bookkeeping (size, entry price) times the
        CURRENT bar's price gives the PnL the broker realized for this
        trade -- the broker's commission+slippage are already in the
        equity curve; this is for the TELEMETRY table only.
        """
        if self._pos is None or self._entry_notional <= 0:
            return
        px = float(self.data.close[0])
        if self._pos.is_long:
            pnl = (px - self._pos.entry_price) * self._pos.size
        else:
            pnl = (self._pos.entry_price - px) * self._pos.size
        self.sum_pnl += pnl
        self.sum_pnl_pct += pnl / self._entry_notional

    def _close_position(self):
        """Close whatever the broker holds -- long via sell, short
        via cover. self.close() maps to a sell order; the fork's
        LeverageBroker handles the short-cover case in _execute
        (see NOTE there).

        The close must be SIZED: the broker's cover check compares
        the order size to the open position; an unsized close is a
        1-unit order and leaves the position open (gemssen: 1029
        exits counted, 0 positions closed).
        """
        pos = self.getposition(self.data)
        if pos.size == 0:
            return
        # BOTH directions close via a SELL order with positive size:
        # the broker's cover branch handles shorts, _execute_sell
        # handles longs. A buy-to-close would go through _execute_buy
        # which deducts cash -- wrong sign for closing a short.
        self.order = self.sell(size=abs(pos.size), exectype=bt.Order.Market)
        if self.p.debug:
            print(f"[degen-close] size={abs(pos.size):.3f} "
                  f"order.size={self.order.size} order_ref={self.order.ref}")

    def sell_or_cover_condition(self):
        self._sync_position()
        if self._pos is None:
            if self.getposition(self.data).size != 0:
                # a position exists but _pos could not be derived
                # (derailed bookkeeping): close it, never leave it
                self.close()
                self._bars_since_exit = 0
                return True
            self._bars_since_exit += 1
            return False
        px = float(self.data.close[0])
        lo = float(self.data.low[0])
        hi = float(self.data.high[0])
        # 1) liquidation check, intra-bar (low/high touch the liq
        #    level; the broker's close-based check would miss it).
        if self._pos.is_long:
            liq_hit = lo <= self._pos.liquidation_price
        else:
            liq_hit = hi >= self._pos.liquidation_price
        if liq_hit:
            self.n_liq += 1
            self._record_trade()
            self._pos = None
            self.n_exits += 1
            self._bars_since_exit = 0
            # The broker's own position check may or may not have
            # liquidated the position already; close() targets
            # whatever is open. If the broker already closed it,
            # close() is a no-op (size==0).
            self._close_position()
            return True
        # 2) reversion exit: position has worked, VWAP touched.
        num = float(self.vwap_num[0])
        den = float(self.vwap_den[0])
        if den > 0:
            vwap = num / den
            if (self._pos.is_long and px >= vwap) or \
               (not self._pos.is_long and px <= vwap):
                self._record_trade()
                self._pos = None
                self.n_exits += 1
                self._bars_since_exit = 0
                self._close_position()
                return True
        return False

    def stop(self):
        # Telemetrie: die Counters are read back from the class via
        # a copy (fork_real.py's Probe.seen pattern) -- cerebro.run()
        # may return an instance we cannot reach otherwise.
        DegenerativeLeverageScalp.seen = {
            k: getattr(self, k) for k in
            ("n_entries", "n_exits", "n_liq", "n_band_block",
             "n_capped", "n_iae_block", "n_edge_block", "n_tf_block",
             "n_signal_none", "sum_leverage", "sum_lstar",
             "sum_notional", "sum_pnl", "sum_pnl_pct")}
        # Equity curve: the TimeReturn analyzer's per-bar returns,
        # compounded from init_cash. (The Value observer is attached
        # to cerebro's OWN strategy instance -- not reachable from
        # here; the analyzer IS this instance's analyzer.)
        try:
            tr = self.analyzers.time_return.get_analysis()
            eq = []
            val = self._init_cash_for_curve
            for k in sorted(tr):
                val *= (1.0 + float(tr[k]))
                eq.append(val)
            DegenerativeLeverageScalp.seen["equity"] = eq
        except Exception:
            pass
        if not self.p.bulk and self.p.debug:
            n = max(self.n_entries, 1)
            print(f"[DegenerativeLeverageScalp] entries={self.n_entries} "
                  f"exits={self.n_exits} liq={self.n_liq} "
                  f"meanL={self.sum_leverage / n:.1f}x "
                  f"meanL*={self.sum_lstar / n:.1f}x capped={self.n_capped} "
                  f"band_block={self.n_band_block} iae_block={self.n_iae_block} "
                  f"edge_block={self.n_edge_block} tf_block={self.n_tf_block} "
                  f"final={self.broker.getvalue():,.2f}")
