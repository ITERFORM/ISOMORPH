"""gate_ccxt_data.py — data-source gates: exact 1h grid, OHLC sane, volume plausible. Exit 0/1."""
import sys
sys.path.insert(0, 'dependencies')
import polars as pl
import numpy as np
from datetime import datetime

df = pl.read_parquet(".daedalus/btc_6m_ccxt.parquet")
n = len(df)

# 1h exact grid: all ts % 3600 == 0 and consecutive diff == 3600 s
dt = df["datetime"].to_list()
mod_bad = sum(1 for t in dt if t % 3600)
diffs = [dt[i+1]-dt[i] for i in range(n-1)]
bad_step = sum(1 for d in diffs if d != 3600)

# OHLC sanity per bar: low <= min(o,c), high >= max(o,c), positive prices, non-negative vol
o, h, l, c, v = (df[k].to_numpy() for k in ("open", "high", "low", "close", "volume"))
ohlc_bad = int(((l > np.minimum(o, c)) | (h < np.maximum(o, c))).sum()) + int(((o <= 0) | (c <= 0) | (l <= 0) | (h <= 0)).sum())
vol_neg = int((v < 0).sum())

# span check: ~6 months ending now-ish
first = datetime.utcfromtimestamp(dt[0]); last = datetime.utcfromtimestamp(dt[-1])
span_days = (dt[-1]-dt[0])/86400

checks = []
def gate(ok, msg):
    checks.append((ok, msg))

gate(n > 4200, f"bars={n} (>4200 expected ~180d*24=4320)")
gate(mod_bad == 0, f"ts%3600 all zero (mod_bad={mod_bad})")
gate(bad_step == 0, f"all consecutive diffs==3600 (bad_step={bad_step})")
gate(ohlc_bad == 0, f"OHLC containment + positive prices (bad={ohlc_bad})")
gate(vol_neg == 0, f"volume>=0 all (neg={vol_neg})")
print(f"span: {first} .. {last}  ({span_days:.1f} days)")

fail = [m for ok, m in checks if not ok]
if fail:
    print("FAIL:", *fail, sep='\n')
    sys.exit(1)
print("DATA OK")
