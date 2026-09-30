"""Rolling-Highest / Rolling-Lowest / annualisierte StdDev als echte
backtrader-Indikatoren mit once()-Vektorisierung.

WARUM EIGENE INDIKATOREN STATT numpy
-------------------------------------
* bt.indicators.Max/Min sind KEIN Rolling-Fenster, sondern MultiLogic-Reduktionen
  ueber mehrere Linien (functions.py:193). `Max(close, period=48)` wirft
  `Logic.__init__() got an unexpected keyword argument 'period'`.
* Der Fork hat keinen Rolling-Highest/Lowest.
* numpy auf self.data.close funktioniert nicht: LineBuffer.__getitem__ gibt
  `self.array[self.idx + ago]` zurueck, also einen SKALAR, und cerebro laeuft
  mit runonce=True (vektorisierte Vorberechnung). Dazu ist len(data) != Anzahl
  Bars. Beides 2026-09-30 gemessen; Ergebnis war ein eingefrorener
  Donchian-Kanal und 0 Trades.

Ein Indikator mit `once()` ist der von backtrader vorgesehene Weg: einmal
vektorisieren, danach nur noch ablegen. `next()` bleibt als Fallback fuer
runonce=False.

DER BLIT
--------
Der Buffer eines Indikators ist KUERZER als die Datenzeile, wenn er auf einem
anderen Indikator aufsetzt. Gemessen 2026-09-30 (BTC 1h): Daten 15168,
AnnualizedStdDev-Buffer 15001. Ein `self.array[:] = out` wirft dann

    ValueError: NumPy boolean array indexing assignment cannot assign
    15168 input values to the 15001 output values

Deshalb wird ausschliesslich der Schnitt [start, hi) geschrieben, mit
hi = min(end, Buffergroesse, Ergebnisgroesse). Alles davor bleibt NaN, was
ohnehin der Warmup-Zustand ist.
"""

import numpy as np
import backtrader as bt


def _window_sum_count(arr, p):
    """Summe und Anzahl der LETZTEN p Werte, Fenster ENDET auf dem Index.

    out_S[t] = arr[t-p+1 : t+1], out_N[t] = Anzahl endlicher Werte darin.
    Fuer t < p-1 bleibt alles NaN -- das ist der Warmup, nicht ein Fehler.

    GEMESSENER BUG 2026-09-30: die erste Fassung rechnete
    S = s1[ar - p + 1] - s1[ar - 1]. `ar - p + 1` ist der FensterANFANG, aber
    abgezogen wurde bis `ar - 1`, also ein Fenster von Laenge -p+1. Ergebnis:
    S und N negativ, `N > 2` nie erfuellt, AnnualizedStdDev lieferte auf
    15170 Bars exakt 0 endliche Werte und die Strategie 0 Trades.
    Richtig ist gegen das Element VOR dem Fenster zu subtrahieren: s1[ar-p].
    """
    n = arr.size
    out_S = np.full(n, np.nan)
    out_N = np.full(n, np.nan)
    if n < p:
        return out_S, out_N
    finite = np.isfinite(arr)
    a = np.where(finite, arr, 0.0)
    # Null vorangestellt: das Fenster endet auf t und beginnt bei t-p+1, also
    # ist t-p das Element DAVOR -- und bei t = p-1 ist das Index -1. Ohne die
    # Null holt s1[-1] den LETZTEN Wert des Arrays statt 0 (gemessen
    # 2026-09-30: AnnualizedStdDev[start] an Bar p-1 war dadurch NaN).
    s1 = np.concatenate(([0.0], np.cumsum(a)))
    c = np.concatenate(([0.0], np.cumsum(finite.astype(np.float64))))
    ar = np.arange(p - 1, n)            # nur t >= p-1 ist ein volles Fenster
    out_S[ar] = s1[ar + 1] - s1[ar - p + 1]
    out_N[ar] = c[ar + 1] - c[ar - p + 1]
    return out_S, out_N


class _BlitMixin(object):
    def _blit(self, out, start, end):
        # `self.array` ist ein array.array, kein ndarray: numpy-Slices mit
        # NaN lehnt es ab ("can only assign array (not float) to array
        # slice"). Deshalb ueber die Indikatorlinie elementweise schreiben.
        line = self.lines[0]
        hi = int(min(end, len(self.array), out.size))
        for i in range(0, hi):
            v = out[i]
            line.array[i] = v if v == v else float("nan")
        for i in range(hi, len(self.array)):
            line.array[i] = float("nan")


class RollingHighest(_BlitMixin, bt.indicators.Indicator):
    """Hoechster Wert der letzten `period` Bars, OHNE den aktuellen Bar.

    out[t] = max(arr[t-period : t]) — der heutige Bar ist nicht enthalten, damit
    das Signal bei t auf Daten bis t-1 steht und der Fill nichts vorwegnimmt.
    """

    lines = ('highest',)
    params = (('period', 48),)
    plotinfo = dict(subplot=False)

    def _compute(self):
        arr = np.asarray(self.data.array, dtype=np.float64)
        p = int(self.p.period)
        n = arr.size
        out = np.full(n, np.nan, dtype=np.float64)
        if n > p:
            # sliding_window_view liefert n-p+1 Fenster, out[p:] braucht
            # n-p. Deshalb w[:n-p]: Fenster j deckt arr[j:j+p] ab, also
            # out[t] = max(arr[t-p:t]) -- OHNE den aktuellen Bar.
            w = np.lib.stride_tricks.sliding_window_view(arr, p)[:n - p]
            with np.errstate(invalid="ignore"):
                out[p:] = np.nanmax(w, axis=-1)
        return out

    def once(self, start, end):
        out = self._compute()
        self._blit(out, start, end)

    def next(self):
        p = int(self.p.period)
        if len(self) < p:
            return
        window = np.asarray(self.data.get(start=-(p - 1), end=0),
                            dtype=np.float64)
        self.highest[0] = np.nanmax(window)


class RollingLowest(_BlitMixin, bt.indicators.Indicator):
    """Tiefster Wert der letzten `period` Bars, OHNE den aktuellen Bar."""

    lines = ('lowest',)
    params = (('period', 48),)
    plotinfo = dict(subplot=False)

    def _compute(self):
        arr = np.asarray(self.data.array, dtype=np.float64)
        p = int(self.p.period)
        n = arr.size
        out = np.full(n, np.nan, dtype=np.float64)
        if n > p:
            # sliding_window_view liefert n-p+1 Fenster, out[p:] braucht
            # n-p. Deshalb w[:n-p]: Fenster j deckt arr[j:j+p] ab, also
            # out[t] = max(arr[t-p:t]) -- OHNE den aktuellen Bar.
            w = np.lib.stride_tricks.sliding_window_view(arr, p)[:n - p]
            with np.errstate(invalid="ignore"):
                out[p:] = np.nanmin(w, axis=-1)
        return out

    def once(self, start, end):
        out = self._compute()
        self._blit(out, start, end)

    def next(self):
        p = int(self.p.period)
        if len(self) < p:
            return
        window = np.asarray(self.data.get(start=-(p - 1), end=0),
                            dtype=np.float64)
        self.lowest[0] = np.nanmin(window)


class RollingMean(_BlitMixin, bt.indicators.Indicator):
    """Einfacher gleitender Durchschnitt ueber `period` Bars.

    EIGENER Indikator statt bt.indicators.SMA, weil der Stock-SMA in diesem
    Fork bei einem Indikator als Datenquelle an seinen Buffern scheitert:

        ValueError: could not broadcast input array from shape (15121,)
        into shape (15120,)

    (gemessen 2026-09-30, BTC 1h, SMA(vol, period=720)). Fehlende Bars
    zaehlen nicht mit: der Mittelwert ist eine gewichtete Summe geteilt durch
    die Anzahl tatsaechlicher Werte im Fenster.
    """

    lines = ('mean',)
    params = (('period', 720),)
    plotinfo = dict(subplot=False)

    def once(self, start, end):
        arr = np.asarray(self.data.array, dtype=np.float64)
        p = int(self.p.period)
        S, N = _window_sum_count(arr, p)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = np.where(N > 0, S / np.maximum(N, 1.0), np.nan)
        self._blit(out, start, end)

    def next(self):
        p = int(self.p.period)
        if len(self) < p:
            return
        window = np.asarray(self.data.get(start=-p, end=0),
                            dtype=np.float64)
        window = window[np.isfinite(window)]
        self.mean[0] = float(np.mean(window)) if window.size else np.nan


class AnnualizedStdDev(_BlitMixin, bt.indicators.Indicator):
    """Standardabweichung ueber ein Fenster, annualisiert.

    Nimmt eine beliebige Linie (z.B. PctChange) und annualisiert mit
    sqrt(bars_per_year), damit der Wert direkt als Vol in Prozent lesbar ist.
    Fehlende Bars brechen die Statistik nicht ab: sie zaehlen nicht in N.
    """

    lines = ('stddev',)
    params = (('period', 168), ('bars_per_year', 24 * 365))
    plotinfo = dict(subplot=False)

    def once(self, start, end):
        arr = np.asarray(self.data.array, dtype=np.float64)
        p = int(self.p.period)
        A1, N = _window_sum_count(arr, p)
        A2, _ = _window_sum_count(arr * arr, p)   # NaN^2 bleibt NaN, zaehlt nicht mit
        with np.errstate(invalid="ignore", divide="ignore"):
            var = (A2 - A1 * A1 / N) / (N - 1.0)
            out = np.where(N > 2, np.sqrt(np.maximum(var, 0.0)), np.nan)
        out = out * float(self.p.bars_per_year) ** 0.5
        self._blit(out, start, end)

    def next(self):
        p = int(self.p.period)
        if len(self) < p:
            return
        window = np.asarray(self.data.get(start=-p, end=0),
                            dtype=np.float64)
        window = window[np.isfinite(window)]
        if window.size > 2:
            self.stddev[0] = float(np.std(window, ddof=1)) * \
                float(self.p.bars_per_year) ** 0.5
        else:
            self.stddev[0] = np.nan
