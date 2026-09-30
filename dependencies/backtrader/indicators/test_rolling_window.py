"""Korrektheits-Gate fuer die rolling_window-Indikatoren.

Vergleicht JEDE Zeile gegen eine unabhaengige Referenz und prueft die
Fensterkonvention explizit. Ohne diesen Test ist jede Backtest-Zahl wertlos:
ein stiller NaN- oder Off-by-one-Bug sieht im Equity-Graphen wie eine
schlechte Strategie aus. Genau das ist am 2026-09-30 passiert --
AnnualizedStdDev lieferte 0 endliche Werte, die Strategie 0 Trades.

FENSTERKONVENTIONEN (zwei verschiedene, beide beabsichtigt)
-----------------------------------------------------------
RollingHighest / RollingLowest   EXKLUSIV: out[t] = f(arr[t-p : t])
    Der aktuelle Bar ist NICHT enthalten. Das ist die Signalgrundlage: der
    Vergleich `close[t] > hi[t]` ist damit eine echte Ausbruchserkennung.
    (Inklusiv waere hi[t] >= close[t] immer, ein Ausbruch unmoeglich.)

AnnualizedStdDev / RollingMean   INKLUSIV: out[t] = f(arr[t-p+1 : t+1])
    Das Fenster endet auf t. Das ist eine ZUSTANDSgroesse, kein Signal.
    Wer sie zum Handeln nutzt, muss sie um einen Bar ruecklesen
    (`self.vol[-1]`), sonst ist der Fill eine Bar zu frueh.

Die Referenz im Test haelt sich an dieselbe Konvention -- ein frueherer
Testlauf hatte die Referenz exklusive und meldete 14% Abweichung, die
tatsaechlich ein Testfehler war, kein Implementierungsfehler.

Nutzt `CustomData` aus backtrader.strategies.base, weil das der produktive
Feed-Pfad von backtrader.utils.backtest.backtest() ist.

Aufruf:  ~/.btq/bin/python dependencies/backtrader/indicators/test_rolling_window.py
"""
import os
import sys
import numpy as np
import polars as pl

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.normpath(os.path.join(_HERE, "..", "..", ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "dependencies"))
import backtrader as bt
from backtrader.strategies.base import CustomData
from backtrader.indicators.rolling_window import (RollingHighest, RollingLowest,
                                                  RollingMean, AnnualizedStdDev)

PANEL = os.path.join(_ROOT, ".daedalus", "research", "panel_1h.parquet")
BPY = 24 * 365
FAILS = []


def check(name, got, want, tol=1e-9):
    got = np.asarray(got, dtype=float)
    want = np.asarray(want, dtype=float)
    if got.shape != want.shape:
        FAILS.append(f"{name}: shape {got.shape} != {want.shape}")
        print(f"  [FAIL] {name:28s} shape {got.shape} != {want.shape}")
        return
    if not (np.isfinite(got) == np.isfinite(want)).all():
        og = int((np.isfinite(got) & ~np.isfinite(want)).sum())
        ow = int((np.isfinite(want) & ~np.isfinite(got)).sum())
        FAILS.append(f"{name}: NaN-Muster falsch (nur_got={og} nur_want={ow})")
        print(f"  [FAIL] {name:28s} NaN-Muster: nur_got={og} nur_want={ow}")
        return
    m = np.isfinite(got)
    d = float(np.abs(got[m] - want[m]).max()) if m.any() else 0.0
    scale = max(float(np.abs(want[m]).max()), 1e-12) if m.any() else 1.0
    rel = d / scale
    ok = rel <= tol
    if not ok:
        FAILS.append(f"{name}: max rel diff {rel:.3e}")
    print(f"  [{'OK  ' if ok else 'FAIL'}] {name:28s} n={int(m.sum()):6d} "
          f"max_abs={d:.3e} max_rel={rel:.3e}")


def ref_exclusive(arr, p, fn):
    """out[t] = f(arr[t-p:t]) -- aktueller Bar NICHT enthalten."""
    n = arr.size
    out = np.full(n, np.nan)
    if n > p:
        w = np.lib.stride_tricks.sliding_window_view(arr, p)[:n - p]
        with np.errstate(invalid="ignore"):
            out[p:] = fn(w, axis=-1)
    return out


def ref_inclusive(arr, p, fn):
    """out[t] = f(arr[t-p+1:t+1]) -- Fenster endet auf t."""
    n = arr.size
    out = np.full(n, np.nan)
    for t in range(p - 1, n):
        with np.errstate(invalid="ignore"):
            out[t] = fn(arr[t - p + 1:t + 1])
    return out


def ref_std(arr, p):
    """Stichproben-Stddev, NaN zaehlen nicht mit (ddof=1 ueber endliche Werte)."""
    n = arr.size
    out = np.full(n, np.nan)
    for t in range(p - 1, n):
        w = arr[t - p + 1:t + 1]
        w = w[np.isfinite(w)]
        if w.size > 2:
            out[t] = float(np.std(w, ddof=1))
    return out


def ref_mean(arr, p):
    n = arr.size
    out = np.full(n, np.nan)
    for t in range(p - 1, n):
        w = arr[t - p + 1:t + 1]
        w = w[np.isfinite(w)]
        if w.size:
            out[t] = float(np.mean(w))
    return out


DF = pl.read_parquet(PANEL).filter(pl.col("coin") == "BTC").drop("coin").sort("TimestampStart")
C = DF["Close"].to_numpy()
N = C.size


def run(ind_maker):
    class S(bt.Strategy):
        def __init__(self):
            self.ind = ind_maker(self.data)
    ce = bt.Cerebro(stdstats=False, runonce=True)
    ce.adddata(CustomData(dataname=DF))
    ce.addstrategy(S)
    ce.broker.set_cash(100_000.0)
    ce.run(preload=True)
    return np.asarray(ce.runstrats[0][0].ind.lines[0].array, dtype=float)


def main():
    print(f"Panel BTC: {N} Bars\n")
    print("--- Kanal: EXKLUSIV (Vorgabershift), aktueller Bar nicht enthalten")
    for p in (12, 48, 168, 720):
        hi = run(lambda d, p=p: RollingHighest(d, period=p))
        lo = run(lambda d, p=p: RollingLowest(d, period=p))
        check(f"RollingHighest p={p}", hi, ref_exclusive(C, p, np.nanmax))
        check(f"RollingLowest  p={p}", lo, ref_exclusive(C, p, np.nanmin))
        # Identitaet: hi[t] < C[t] genau dann, wenn C[t] ein neues p-Bar-Hoch ist.
        prevmax = ref_exclusive(C, p, np.nanmax)
        new_high = np.zeros(N, dtype=bool)
        new_high[p:] = C[p:] > prevmax[p:]
        gt = np.zeros(N, dtype=bool)
        gt[p:] = C[p:] > hi[p:]
        bad = int((new_high != gt).sum())
        print(f"         No-Lookahead p={p:3d}: {int(gt.sum()):5d} Ausbrueche, "
              f"Abweichungen zur Identitaet: {bad}")
        if bad:
            FAILS.append(f"RollingHighest p={p}: {bad} Bars verletzen die Ausbruchsidentitaet")

    class S(bt.Strategy):
        def __init__(self):
            self.ret = bt.indicators.PctChange(self.data, period=1)
            self.vol = AnnualizedStdDev(self.ret, period=168, bars_per_year=BPY)
            self.vref = RollingMean(self.vol, period=720)

    ce = bt.Cerebro(stdstats=False, runonce=True)
    ce.adddata(CustomData(dataname=DF))
    ce.addstrategy(S)
    ce.broker.set_cash(100_000.0)
    ce.run(preload=True)
    s = ce.runstrats[0][0]
    got_ret = np.asarray(s.ret.lines[0].array, dtype=float)
    got_vol = np.asarray(s.vol.lines[0].array, dtype=float)
    got_vref = np.asarray(s.vref.lines[0].array, dtype=float)

    ret_ref = np.full(N, np.nan)
    ret_ref[1:] = C[1:] / C[:-1] - 1.0
    print("\n--- Vol-Kette: INKLUSIV (Fenster endet auf t), annualisiert")
    check("PctChange", got_ret, ret_ref)
    check("AnnualizedStdDev p=168", got_vol, ref_std(ret_ref, 168) * np.sqrt(BPY), tol=1e-8)
    check("RollingMean p=720", got_vref, ref_mean(got_vol, 720), tol=1e-10)
    # Erster endlicher Wert ist Bar p-1: das Fenster arr[0:p] ist voll, auch
    # wenn arr[0] selbst NaN ist (kein Return fuer den ersten Bar). N = p-1 = 167
    # endliche Werte > 2, also gueltig. Erwartet sind N-(p-1) Werte.
    nf = int(np.isfinite(got_vol).sum())
    exp = N - 168 + 1
    print(f"         AnnualizedStdDev endliche Werte: {nf} / {N} (erwartet {exp})")
    if nf != exp:
        FAILS.append(f"AnnualizedStdDev finite {nf} != {exp}")
    med = float(np.nanmedian(got_vol))
    print(f"         annualisierte 7d-Vol BTC: Median {med:.1%}  (realistisch: 30-90%)")
    if not (0.15 < med < 1.5):
        FAILS.append(f"annualisierte Vol Median {med:.3f} unplausibel")

    print()
    if FAILS:
        print(f"FEHLER ({len(FAILS)}):")
        for f in FAILS:
            print("  -", f)
        sys.exit(1)
    print("ALLE INDIKATOR-CHECKS BESTANDEN")


if __name__ == "__main__":
    main()
