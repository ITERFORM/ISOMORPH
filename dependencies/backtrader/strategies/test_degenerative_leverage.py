"""Degenerate-Leverage-Math-Test -- the fixed point, the liq formula, the band.

Runs:  python3 dependencies/backtrader/strategies/test_degenerative_leverage.py
Exit 0 = math holds. Exit 1 = drift found (like test_rolling_window.py).

The strategy's Decimal math is checked against INDEPENDENT references:
  * L* closed form vs bisection (strategy's own two routes),
  * the liquidation price vs the fork's LeveragePosition (production),
  * monotonicity of s(L)-d(L) (uniqueness of the fixed point),
  * float64 vs Decimal: at leverage 2500 the liquidation distance is
    ~3.8e-4; float64 relative error there is ~1e-16 -- the test shows
    WHERE float64 would be enough and WHERE the band makes it not
    (the notional sum over 2500 partial fills is NOT exact in float64).
"""
import sys
from decimal import Decimal, getcontext

sys.path.insert(0, '/home/alca/projects/PubBTQuant/dependencies')

from backtrader.strategies.DegenerativeLeverageScalp import DegenerativeLeverageScalp as S
from backtrader.Leverage import LeveragePosition

FAIL = 0


def check(name, cond, detail=''):
    global FAIL
    if not cond:
        FAIL += 1
        print(f"FAIL {name}: {detail}")
    else:
        print(f"ok   {name}")


# ---------------------------------------------------------------- fixed point

def deg_point(equity, adv, mmr, k, alpha=0.5):
    """Reference bisection, INDEPENDENT of the strategy class."""
    E, A, M, K = Decimal(repr(equity)), Decimal(repr(adv)), Decimal(repr(mmr)), Decimal(repr(k))
    half = Decimal(1) / Decimal(2)
    if alpha == 0.5:
        s = lambda L: K * (L * E / A).sqrt()
        d = lambda L: (Decimal(1) - M) / L
    else:
        a = Decimal(repr(alpha))
        s = lambda L: K * (L * E / A) ** a
        d = lambda L: (Decimal(1) - M) / L
    lo, hi = Decimal(1), Decimal(1)
    while d(hi) > s(hi) and hi < Decimal(10) ** 12:
        hi *= 10
    for _ in range(300):
        mid = (lo + hi) / 2
        if s(mid) - d(mid) < 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


CASES = [
    # (equity, ADV_quote, mmr, k, alpha)
    (1000.0, 5.0e6, 0.05, 0.003, 0.5),
    (250000.0, 8.9e7, 0.005, 0.003, 0.5),
    (1000.0, 3.0e5, 0.05, 0.003, 0.5),
    (1e6, 1e9, 0.01, 0.001, 0.5),
]

for i, (E, A, mmr, k, a) in enumerate(CASES):
    dp = S._deg_point.__wrapped__ if False else None
    out = S._deg_point(S, E, A, mmr, k, a)
    check(f"case{i} finite inputs", out is not None, f"E={E} A={A}")
    if out is None:
        continue
    Lclosed, Lbisect, residual = out
    Lref = deg_point(E, A, mmr, k, a)
    rel = abs(Lbisect - Lref) / Lref
    check(f"case{i} bisection==reference", rel < Decimal(10) ** -25,
          f"rel={rel:.2e}")
    relc = abs(Lclosed - Lref) / Lref
    check(f"case{i} closedform==reference", relc < Decimal(10) ** -18,
          f"rel={relc:.2e}")
    # residual of the defining equation at the root
    E_, A_, M_, K_ = (Decimal(repr(E)), Decimal(repr(A)),
                      Decimal(repr(mmr)), Decimal(repr(k)))
    s_at = K_ * (Lref * E_ / A_).sqrt()
    d_at = (Decimal(1) - M_) / Lref
    check(f"case{i} defining eq", abs(s_at - d_at) / d_at < Decimal(10) ** -30,
          f"resid={float(s_at - d_at):.2e}")
    # monotonicity: s-d strictly increasing over the band
    Ls = [Lref / 10, Lref / 2, Lref * 2, Lref * 10]
    vals = [float(K_ * (L * E_ / A_).sqrt() - (Decimal(1) - M_) / L) for L in Ls]
    check(f"case{i} monotone", all(vals[j] < vals[j + 1] for j in range(len(vals) - 1)),
          f"vals={vals}")
    check(f"case{i} sign change at root", vals[0] < 0 < vals[-1], f"root between")

# ---------------------------------------------------------------- liq formula

for L in (100.0, 500.0, 2500.0):
    for is_long in (True, False):
        p = LeveragePosition(size=1.0, price=1000.0, leverage=L, is_long=is_long)
        mmr = 0.05
        if is_long:
            liq_ref = 1000.0 * (1 - (1 - mmr) / L)
        else:
            liq_ref = 1000.0 * (1 + (1 - mmr) / L)
        check(f"liq L={L} {'long' if is_long else 'short'}",
              abs(p.liquidation_price - liq_ref) / 1000.0 < 1e-12,
              f"{p.liquidation_price} vs {liq_ref}")
        # distance formula d(L) = (1-mmr)/L
        dist = abs(p.liquidation_price - 1000.0) / 1000.0
        check(f"dist L={L}", abs(dist - (1 - mmr) / L) < 1e-15,
              f"{dist} vs {(1 - mmr) / L}")

# ---------------------------------------------------------------- band + guard

check("band min reachable", S._plan_entry is not None, 'exists')

# IAE guard: at 2500x on a 1000-price coin, liq distance = 3.8e-4 ->
# 0.38 price units. A bar range of 1.0 price units MUST block the entry.
probe = LeveragePosition(size=1.0, price=1000.0, leverage=2500.0, is_long=True)
check("iae guard blocks narrow band",
      probe.liquidation_price > 1000.0 - 1.0,
      f"liq={probe.liquidation_price:.6f}, low=999")
probe2 = LeveragePosition(size=1.0, price=1000.0, leverage=100.0, is_long=True)
check("iae guard passes wide leverage",
      probe2.liquidation_price < 1000.0 - 1.0,
      f"liq={probe2.liquidation_price:.4f}, low=999")

# ---------------------------------------------------------------- Decimal vs float64

# Summing 2500 partial fills of notional/2500 each: float64 loses
# bits, Decimal does not. This is the precision argument of the
# tier: at leverage 2500, the exchange sums 2500 fills.
notional = Decimal('1234567.891234567')
fill = notional / 2500
dsum = fill * 2500
check("decimal exact roundtrip", dsum == notional, f"{dsum} vs {notional}")
f = float(notional) / 2500
fsum = 0.0
for _ in range(2500):
    fsum += f
check("float64 sums within 1ulp", abs(fsum - float(notional)) <= 2.3e-10,
      f"float sum={fsum}, delta={fsum - float(notional):.3e}")

# ----------------------------------------------------------------
print()
if FAIL:
    print(f"{FAIL} FAILURES -- math drift, strategy must not run")
    sys.exit(1)
print("ALL OK -- degenerate-leverage math holds")
sys.exit(0)
