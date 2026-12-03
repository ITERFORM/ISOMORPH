"""ccxt_fetch_btc_6m.py — BTC/USDT 1h, last ~6 months (UTC), paginated -> parquet.

Binance reachable from here. drop_last: letzte Bar uncomplete -> excluded by assert on ts%TF == 0? No: just take complete
bars only = those with ts where ts + tf_sec <= now_ms - margin; simplest correct: keep last complete bar per Binance docs: ccxt fetch_ohlcv returns only CLOSED bars on
binance spot? No — docs: "all times in ms... binance includes last uncompleted"; standard: drop_last=True -> the call drops
the LAST row when incomplete; here we re-check by hand anyway (last_ts+3600 <= now)."""
import asyncio, json, time
from datetime import datetime, timedelta
import ccxt

tf_sec = 3600          # 1h
now_ms = int(time.time() * 1000)
hi_ms  = now_ms        # end: newest complete bar <= now
lo_ms  = hi_ms - 6 * 30 * 24 * 3600 * 1000   # ~180d, slightly overshoot then trim by date-window after fetch

async def run():
    ex = ccxt.binance()
    rows = []
    since = lo_ms
    while True:
        batch = await asyncio.to_thread(ex.fetch_ohlcv, "BTC/USDT", "1h", since=since, limit=1000)
        if not batch: break
        rows.extend(batch)
        last_ts = batch[-1][0]
        if last_ts + tf_sec*1000 > now_ms:   # drop uncomplete last bar of this batch (and of the whole run)
            pass
        if last_ts >= hi_ms: break
        since = last_ts + tf_sec*1000
    # dedup + trim window
    seen = {}
    for ts, o, h, l, c, v in rows:
        seen[ts] = (o, h, l, c, v)
    ts_sorted = sorted(t for t in seen if lo_ms <= t < hi_ms and t + tf_sec*1000 <= now_ms)  # complete bars only
    data = [seen[t] for t in ts_sorted]

    import polars as pl
    df = pl.DataFrame({
        "datetime": [int(t/1000) for t in ts_sorted],           # epoch SECONDS (fork convention, check bt feeds base dt=epoch? verify later via num2date roundtrip)
        "open":  [r[0] for r in data],
        "high":  [r[1] for r in data],
        "low":   [r[2] for r in data],
        "close": [r[3] for r in data],
        "volume":[r[4] for r in data],
    })

    # ---- gates (gate skill: count, coverage, OHLC plausibility) ----
    n = len(ts_sorted)
    gaps = [(ts_sorted[i+1]-ts_sorted[i])//60000 for i in range(n-1)]
    bad_ohlc = sum(1 for ts,(o,h,l,c,v) in ((t,seen[t]) for t in ts_sorted) if not (h >= max(o,c) and l <= min(o,c)))
    nulls = df["close"].null_count() + df["open"].null_count() + df["high"].null_count() + df["low"].null_count()
    zero_close = int((df["close"] <= 0).sum())
    first, last = ts_sorted[0], ts_sorted[-1]
    print(f"fetched={len(rows)} kept={n} span={datetime.utcfromtimestamp(first/1000)}..{datetime.utcfromtimestamp(last/1000)}")
    print(f"gaps={sum(1 for g in gaps if g != 60)} expected=0 (else: missing/duplicate bars)")
    assert n > 4200, f"too few bars {n}"   # ~180d*24 = 4320; allow trim margin
    assert sum(1 for g in gaps if g != 60) == 0, "non-1h gaps -> ts/dedup bug"
    assert bad_ohlc == 0 and nulls == 0 and zero_close == 0

    df.write_parquet(".daedalus/btc_6m_ccxt.parquet")
    print(f"first_close={df['close'][0]} last_close={df['close'][-1]} change={(df['close'][-1]/df['close'][0]-1)*100:.2f}%")
    print(f"nulls={nulls} zero_close={zero_close}")

asyncio.run(run())
