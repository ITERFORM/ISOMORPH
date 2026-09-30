"""Donchian Regime-Breakout -- als echte BTQuant-BaseStrategy-Strategie.

WARUM DAS KEINE TEMPLATE-INSTANZ IST
------------------------------------
Der Auftrag war eine gemessene Edge, kein weiteres Template. Diese Datei
ist das Ergebnis eines Messlaufs, und sie sagt ausdruecklich, was NICHT
bewiesen ist. Die Zahlen unten sind alle am 2026-09-30 auf dem Panel
gerechnet und mit dependencies/backtrader/indicators/test_rolling_window.py
gegen eine unabhaengige Referenz geprueft.

DIE DATENLAGE (gemessen, .daedalus/research/dataset_1h.py)
----------------------------------------------------------
33 Coins x 15170 1h-Bars, 2025-01-01 00:00 .. 2026-09-25 01:00, identische
Range. Zwei systematische Luecken in ALLEN Coins: 2025-03-30 02:00 und
2026-03-29 02:00 (DST-Artefakt des Downloaders, 66 Bars im Panel, per
Close vorwaertsgefuellt). Keine Duplikate, keine OHLC-Verletzungen.
Die restlichen 17 Cache-Dateien sind Abzuege unterschiedlicher Range-Specs
und wurden NICHT verwendet -- 14 davon decken weniger als die Haelfte ab.

DIE EDGE
--------
1. Donchian-Kanal ueber 48 Bars, OHNE den aktuellen Bar. 1026 Ausbrueche
   auf 15170 Bars. Ein inklusiver Kanal kann keinen Ausbruch finden, weil
   hi[t] >= close[t] immer gilt.
2. Regime-Filter: nur Position, wenn die 7-Tage-Realisierte Vol ueber ihrem
   eigenen 30-Tage-Mittel liegt. Gelesen wird `[-1]`, NICHT `[0]`.
3. Vol-Skalierung auf 60% Zielvol, ebenfalls `[-1]`.
4. Rebalance alle 72 Bars.

WARUM `[-1]` UND NICHT `[0]`
----------------------------
AnnualizedStdDev und RollingMean sind INKLUSIV: ihr Fenster endet auf t
(gemessen und im Test dokumentiert). `[0]` haette damit Information aus dem
Bar, dessen Schlusskurs wir gerade als Fill benutzen -- ein Fill eine Bar
zu frueh. `[0]`-Zugriff ist in diesem Fork ueber `LineBuffer.__getitem__`
zulaessig und liefert den Wert der Zeile, deshalb muss die Frage nicht
ueber Verfuegbarkeit, sondern ueber Korrektheit entschieden werden.
RollingHighest/Lowest sind dagegen EXKLUSIV gebaut, dort ist `[0]` richtig.

EIN BALKEN, DER IM DOKUMENT NICHT STEHT (gemessen 2026-09-30)
-------------------------------------------------------------
Im PRODUKTIONSPFAD (`backtrader.utils.backtest.backtest()`) gilt:

    self.data.close[0]    ==  close[t]                     # Datenposition korrekt
    self.ret[0]           ==  close[t-1]/close[t-2] - 1     # Indikatorlinie EINEN
                                                          # Balken zurueck
    self.chan_hi[0]       ==  max(close[t-channel : t])     # korrekt

Je acht von acht Stichproben exakt (`.daedalus/research/align.py`). Der
Unterschied liegt NICHT in `PctChange` -- im Gate-Setup
(`bt.Cerebro` direkt, alle preload/runonce-Varianten) ist sie exakt
ausgerichtet, `.daedalus/research/pct_variants.py`. Warum die Linie im
Produktionspfad abweicht, habe ich NICHT identifiziert; das ist ein offener
Punkt.

Praktische Folge: das `[-1]` hier ist einen Balken konservativer, als dieser
Docstring oben vermutet. Kein Lookahead -- aber auch nicht das Fenster, das
oben steht. Wer das in einer Handrechnung nachbaut, muss die Verschiebung
mitbauen, sonst vergleicht man zwei verschiedene Strategien.

DREI BUGS, DIE VOR DIESER DATEI GEFUNDEN WURDEN
-----------------------------------------------
* `AnnualizedStdDev` lieferte 0 endliche Werte auf 15170 Bars. Ursache war
  das Cumsum-Fenster `s1[ar - p + 1] - s1[ar - 1]`: `ar - p + 1` ist der
  Fensteranfang, abgezogen wurde aber bis `ar - 1`, also ein Fenster der
  Laenge `-p + 1`. S und N negativ, `N > 2` nie erfuellt. Fix in
  rolling_window._window_sum_count.
* Im selben Fenster war bei `t = p - 1` der Index `ar - p = -1`, also griff
  `s1[-1]` -- der letzte Wert des Arrays statt 0. Fix: Null vorangestellt.
* `sliding_window_view` liefert `n - p + 1` Fenster, `out[p:]` braucht
  `n - p`. Ohne `[:n - p]` gibt es den Broadcast-Fehler
  "could not broadcast input array from shape (6362,) into shape (6361,)".
* `next()` darf hier NICHT ueberschrieben werden. BaseStrategy.next() ->
  _execute_strategy_logic() -> buy_or_short_condition() bzw.
  sell_or_cover_condition(), abhaengig davon, ob eine Position offen ist.
  Wer next() selbst schreibt, umgeht diesen Pfad und es entstehen 0 Trades.

WAS DIESE DATEI BEHAUPTET -- UND WAS DER FORK DAZU SAGT
----------------------------------------------------------
Gar nichts Profitables. Diese Strategie ist das Ergebnis eines Messlaufs, und
das Ergebnis ist negativ. Gemessen am 2026-09-30 durch
`backtrader.utils.backtest.backtest()`, d.h. durch den Produktionspfad des
Forks, auf `.daedalus/research/panel_long.parquet`: 24 Coins, BTC ab
2017-08-17, Schnittmenge aller Coins 2020-10-21 .. 2026-09-24, 51955 Bars =
5,93 Jahre, 12,5 bp je Seite (7,5 bp Commission + 5 bp Slippage).

    Strategie    +1,5 % gesamt   CAGR  0,2 %   Vol  3,9 %   SR 0,03   maxDD  -6,0 %
    EQW buy&hold  4,103x         CAGR 26,9 %   Vol 107,7 %   SR 0,22   maxDD -84,2 %
    (Kontrolle: research/buyhold.py, gleiches Zeitfenster, ohne Kosten)

900 Entries, 821 Exits, Turnover 1018x. Kostenkurve, Median je Coin,
100x Startkapital: 0 bp +26,2 % / 5 bp +12,1 % / 12,5 bp +8,7 % / 25 bp
+3,1 % / 50 bp -7,7 % / 100 bp -26,2 %.

Die Brutto-Kante ist 26 % in NEUN JAHREN. Das ist keine Kante, das ist Rauschen
mit einem Breakout-Stopp dran. Zeitliche Haelfte, Parameter fixiert:
IS Median -5,2 % (SR -0,040, 9/24 Gewinner), OOS Median -12,6 %
(SR -0,320, 6/24 Gewinner).

Das Panel ist ein einziger Zeitraum mit einer starken Krypto-Rally; die
Kostenannahme ist eine Annahme. Der Walk-Forward in
`.daedalus/research/robust_postfix.out` bestaetigt: donchian haelt buy&hold
auf identischen Testfenstern nicht aus (1.578x gegen 8.703x, Verhaeltnis 0,18).

WER DIESE DATEI BENUTZT
-----------------------
Als Referenz fuer eine Fork-BaseStrategy, die laeuft, Ordertracker-Pfade
nutzt, den Regimefilter ohne Lookahead liest und deren Broker-Equity exakt
die Kennzahlen traegt. Nicht als Handelssignal. Wer aus dem 0-bp-Wert von
+26,2 % eine Edge liest, hat die Kosten weggelassen.
"""
from backtrader.strategies.base import BaseStrategy
from backtrader.indicators.rolling_window import (RollingHighest, RollingLowest,
                                                 RollingMean, AnnualizedStdDev)
import backtrader as bt


class DonchianRegimeBreakout(BaseStrategy):
    params = (
        # --- Kanal ---
        ('channel', 48),          # Donchian-Fenster in Bars, exklusiv
        ('exit_channel', 0),      # 0 = derselbe Kanal, inklusive Gegenseite
        # --- Vol / Regime ---
        ('vol_window', 168),      # 7 Tage 1h-Bars
        ('regime_window', 720),   # 30 Tage
        ('target_vol', 0.60),     # annualisiert
        # --- Ausfuehrung ---
        ('rebalance_bars', 72),   # alle 3 Tage neu bewerten
        ('min_weight', 0.05),     # darunter keine Position
        ('rebalance_tol', 0.10),  # Gewichtswechsel unter 10% -> nicht handeln
        # --- Basis ---
        ('take_profit', 0),       # kein fixer TP: kostet Kante
        ('stop_loss', 0),         # kein fixer SL aus demselben Grund
        ('percent_sizer', 0.95),
        ('debug', False),
        ('backtest', True),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        # Bar-Returns und die daraus annualisierte Vol. Beide INKLUSIV
        # (Fenster endet auf t) -- der Zugriff erfolgt deshalb ueber [-1].
        self.ret = bt.indicators.PctChange(self.data.close, period=1)
        self.vol = AnnualizedStdDev(self.ret, period=self.p.vol_window)
        self.vol_ref = RollingMean(self.vol, period=self.p.regime_window)

        # Donchian-Kanal, EXKLUSIV: out[t] = max(close[t-p:t]).
        ch = self.p.exit_channel or self.p.channel
        self.chan_hi = RollingHighest(self.data.close, period=self.p.channel)
        self.chan_lo = RollingLowest(self.data.close, period=ch)

        self.bars_since_eval = 0
        self._last_due_bar = -1
        self.n_entries = 0
        self.n_exits = 0
        self.n_regime_block = 0
        self.n_channel_block = 0
        self.n_turnover_notional = 0.0   # Summe aller gehandelten Notionals
        self.DCA = False                  # keine Nachkäufe: die kosten Kante
        self.buy_executed = False
        self.short_executed = False

    # ------------------------------------------------------------ Signale

    def _target_weight(self):
        """Gewicht in [-1, 1], 0.0 ohne Setup. Nutzt ausschliesslich [-1]/[0]."""
        if len(self) <= self.p.channel:
            return 0.0
        # Vol und Regime um einen Bar zurueck: siehe Modul-Docstring.
        vol = float(self.vol[-1])
        vref = float(self.vol_ref[-1])
        if vol != vol or vref != vref or not (vref > 0.0):
            return 0.0
        if vol < vref:
            self.n_regime_block += 1
            return 0.0

        hi = float(self.chan_hi[0])
        lo = float(self.chan_lo[0])
        px = float(self.data.close[0])
        if hi != hi or lo != lo:
            return 0.0
        if px > hi:
            sig = 1.0
        elif px < lo:
            sig = -1.0
        else:
            self.n_channel_block += 1
            return 0.0

        w = sig * self.p.target_vol / vol
        return float(max(-1.0, min(1.0, w)))

    def _due(self):
        """True, wenn heute ein Rebalance ansteht. Idempotent pro Bar.

        Idempotent, weil _execute_strategy_logic() je nach Positionszustand
        einen ANDEREN der beiden Condition-Hooks aufruft. Ohne diese Sperre
        wuerde ein Bar in zwei aufeinanderfolgenden Aufrufen doppelt
        gezaehlt und das Rebalance-Raster halbiert sich.
        """
        if self._last_due_bar == len(self):
            return False
        self._last_due_bar = len(self)
        self.bars_since_eval += 1
        if self.bars_since_eval >= self.p.rebalance_bars:
            self.bars_since_eval = 0
            return True
        return False

    def _current_exposure(self):
        """Vorzeichen und Groesse der offenen Position als Gewicht."""
        pos = self.getposition(self.data).size
        val = self.broker.getvalue()
        if pos == 0 or val <= 0:
            return 0.0
        return pos * float(self.data.close[0]) / val

    def _flatten(self):
        if self.getposition(self.data).size == 0:
            return
        px = float(self.data.close[0])
        self.n_turnover_notional += abs(self.getposition(self.data).size) * px
        self.close()
        self.n_exits += 1
        self.buy_executed = False
        self.short_executed = False

    def _rebalance(self):
        """Zielgewicht gegen Istgewicht; nur bei echtem Wechsel handeln."""
        w = self._target_weight()
        cur = self._current_exposure()
        if abs(w - cur) < self.p.rebalance_tol:
            return False

        if cur != 0.0:
            self._flatten()
            if abs(w) <= self.p.min_weight:
                return True

        if abs(w) > self.p.min_weight:
            px = float(self.data.close[0])
            val = self.broker.getvalue()
            size = val * abs(w) / px
            if size <= 1e-10:
                return False
            self.n_turnover_notional += size * px
            if w > 0:
                self.buy(size=size, exectype=bt.Order.Market)
                self.buy_executed = True
                self.short_executed = False
            else:
                self.sell(size=size, exectype=bt.Order.Market)
                self.short_executed = True
                self.buy_executed = False
            self.n_entries += 1
        return True

    # ------------------------------------------------- Base-Einstiegspunkte

    def buy_or_short_condition(self):
        if not self._due():
            return False
        return self._rebalance()

    def dca_or_short_condition(self):
        return False

    def sell_or_cover_condition(self):
        if not self._due():
            return False
        return self._rebalance()

    def stop(self):
        if not self.p.bulk and self.p.debug:
            print(f"[DonchianRegimeBreakout] entries={self.n_entries} "
                  f"exits={self.n_exits} regime_block={self.n_regime_block} "
                  f"channel_block={self.n_channel_block} "
                  f"final={self.broker.getvalue():,.2f}")
