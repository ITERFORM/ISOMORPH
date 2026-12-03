#!/usr/bin/env python3
"""
make_universe.py — liquid spot universe for the BTQuant market_data_collector.

Design rules:
  * Instrument IDs are taken VERBATIM from each exchange's public ticker REST
    response — no hand-written separator/case reconstruction (okx '-', gateio
    '_', huobi lowercase, kraken XBT aliases etc. cannot drift from reality).
  * Liquidity filter: 24h quote volume >= --floor-usd (default $10M) and
    top --top (default 40) per exchange → "all liquid spot, no dead junk".
  * Quote asset filter: ends with --quote (default USDT) per exchange, matched
    against the exchange's own quote token spelling.
  * Writes symbols atomically (backup .bak-<ts>) into datacollector/config.json
    under exchanges[].symbols; entries without a REST spec are left untouched.

Run:  python3 make_universe.py [--floor-usd 10e6] [--top 40] [--dry-run]
"""
import argparse
import json
import shutil
import sys
import time
import urllib.request

CONFIG_DEFAULT = "/home/alca/projects/PubBTQuant/dependencies/datacollector/config.json"
TIMEOUT = 15

def fetch_json(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "btquant-universe/1.0"})
    last = None
    for attempt in range(3):  # flaky resolver (intermittent NXDOMAIN seen live)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.load(r)
        except Exception as e:
            last = e
            time.sleep(0.8)
    raise last

def coinbase_usdt_stats(products):
    """USDT candidates from /products, volume from per-product /stats
    (volume_24h base * last = quote USD), paced for public rate limits."""
    usdt = [p["id"] for p in products if p.get("quote_currency") == "USDT"]
    rows = []
    for i, pid in enumerate(usdt):
        try:
            st = fetch_json(f"https://api.exchange.coinbase.com/products/{pid}/stats")
            rows.append((pid, float(st["volume"]) * float(st["last"])))
        except Exception:
            continue
        if i % 6 == 5:
            time.sleep(0.4)
    return rows

def norm_base(inst):
    """'BTC-USDT'/'btc_usdt'/'BTCUSDT' -> 'BTC' for cross-exchange consensus."""
    s = str(inst)
    for q in ("USDT", "usdt"):
        if s.endswith(q):
            s = s[: -len(q)]
            break
    return s.replace("-", "").replace("_", "").replace("/", "").upper()

# Per exchange: REST endpoint + extractor returning [(instrument_id, quote_volume_usd)]
# Instrument ids are whatever the exchange itself calls them.
SPEC = {
    "binance": dict(
        url="https://api.binance.com/api/v3/ticker/24hr",
        extract=lambda d: [(x["symbol"], float(x["quoteVolume"])) for x in d],
    ),
    "bybit": dict(
        url="https://api.bybit.com/v5/market/tickers?category=spot",
        extract=lambda d: [(x["symbol"], float(x["turnover24h"]))
                           for x in d["result"]["list"]],
    ),
    "okx": dict(
        url="https://www.okx.com/api/v5/market/tickers?instType=SPOT",
        extract=lambda d: [(x["instId"], float(x["volCcy24h"]))
                           for x in d["data"]],
    ),
    "gateio": dict(
        url="https://api.gateio.ws/api/v4/spot/tickers",
        extract=lambda d: [(x["currency_pair"], float(x["quote_volume"]))
                           for x in d],
    ),
    "kucoin": dict(
        url="https://api.kucoin.com/api/v1/market/allTickers",
        extract=lambda d: [(x["symbol"], float(x["volValue"]))
                           for x in d["data"]["ticker"]],
    ),
    "bitget": dict(
        url="https://api.bitget.com/api/v2/spot/market/tickers",
        # v2 renamed turnover: quoteVolume (legacy) or usdtVolume (v2 naming)
        extract=lambda d: [(x["symbol"],
                            float(x.get("quoteVolume") or x.get("usdtVolume") or 0))
                           for x in d["data"]],
    ),
    "bitmart": dict(
        url="https://api-cloud.bitmart.com/spot/quotation/v3/tickers",
        extract=lambda d: [(x["symbol"], float(x.get("quote_volume_24h", 0)) or
                            float(x.get("volume_24h", 0)) * float(x.get("last", 0)))
                           for x in d["data"]["symbols"]],
    ),
    "mexc": dict(
        url="https://api.mexc.com/api/v3/ticker/24hr",
        extract=lambda d: [(x["symbol"], float(x["quoteVolume"]))
                           for x in d if x.get("quoteVolume")],
    ),
    "kraken": dict(
        url="https://api.kraken.com/0/public/Ticker",
        # pair "XXBTZUSD" style: quote volume = close*vol; quote filter via suffix
        # heuristic: close price * vol = quote volume, pair must END with quote
        # currency as kraken spells it (e.g. "USDT").
        extract=lambda d: [(p, float(v["c"][0]) * float(v["v"][1]))
                           for p, v in d["result"].items() if p != "last"],
    ),
    "bitfinex": dict(
        url="https://api-pub.bitfinex.com/v2/tickers?symbols=ALL",
        extract=lambda d: [(s[1:], float(x[7])) for x in d
                           if isinstance(x, list) and len(x) > 7 and str(x[1]).startswith("t")],
    ),
    "coinbase": dict(
        url="https://api.exchange.coinbase.com/products",
        # /products carries NO volume fields; per-product /stats is slow
        # (Cloudflare CLOSE-WAIT storms measured live) — and irrelevant here:
        # coinbase's USDT books sit far below any liquid floor (measured
        # BTC-USDT ≈ $1.7M/24h vs $10M floor). Honest empty at this floor;
        # if the floor is lowered later, re-enable coinbase_usdt_stats.
        extract=lambda d: [],
    ),
    "cryptocom": dict(
        url="https://api.crypto.com/v2/public/get-tickers",
        extract=lambda d: [(x["i"], float(x.get("v") or 0) * float(x.get("k") or x.get("a") or 0))
                           for x in d["result"]["data"]],
    ),
    "whitebit": dict(
        url="https://whitebit.com/api/v4/public/ticker",
        extract=lambda d: [(s, float(v.get("quote_volume", 0)))
                           for s, v in d.items() if isinstance(v, dict)],
    ),
    "huobi": dict(
        url="https://api.huobi.pro/market/tickers",
        # huobi semantics: amount=base volume, vol=QUOTE volume (verified
        # live: btcusdt vol=171,066,092 ≈ $171M)
        extract=lambda d: [(x["symbol"], float(x["vol"]))
                           for x in d["data"]],
    ),
    "ascendex": dict(
        url="https://api.ascendex.com/api/pro/v1/market/tickers?accountGroup=1",
        extract=lambda d: [(x["symbol"], float(x.get("quoteVolume", 0)) or
                            float(x.get("volume", 0)) * float(x.get("lastPrice", 0)))
                           for x in d["data"]],
    ),
    "gemini": dict(
        url="https://api.gemini.com/v1/symbolsdetails",
        extract=lambda d: [(k.upper(), float(v.get("volume", {}).get("USD", 0)))
                           for k, v in d.items()],
    ),
    "bitstamp": dict(
        url="https://www.bitstamp.net/api/v2/ticker/",
        # /api/v2/tickers/ (plural) 404s; /ticker/ returns the list of all
        # tickers, each with its native pair name (keep spelling verbatim).
        extract=lambda d: [(t["pair"], float(t["volume"]) * float(t["vwap"]))
                           for t in d if "pair" in t and "volume" in t],
    ),
}

def universe_for(exchange, quote, floor_usd, top=0):
    spec = SPEC.get(exchange)
    if not spec:
        return None  # no REST spec → leave config untouched (e.g. ftx, deribit)
    try:
        data = fetch_json(spec["url"])
        rows = spec["extract"](data)
    except Exception as e:
        print(f"  ! {exchange}: fetch failed: {e}", file=sys.stderr)
        return []
    q = quote.upper()
    liquid = []
    for inst, vol in rows:
        u = str(inst).upper()
        # quote filter on the instrument's own spelling (USDT / USDT pair)
        if not u.endswith(q):
            continue
        if vol >= floor_usd:
            liquid.append((str(inst), vol))
    liquid.sort(key=lambda t: -t[1])
    print(f"  {exchange}: {len(liquid)} liquid >= ${floor_usd/1e6:.0f}M"
          + (f"  [Top: {liquid[0][0]} {liquid[0][1]/1e6:.0f}M …]"
             if liquid else "  (KEINE — Floor/Endpunkt prüfen)"))
    return [inst for inst, _ in liquid]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=CONFIG_DEFAULT)
    ap.add_argument("--quote", default="USDT")
    ap.add_argument("--floor-usd", type=float, default=10_000_000)
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    with open(args.config) as f:
        cfg = json.load(f)

    results = {}   # floor-filtered, UNcut — consensus runs before top-N so
                   # junk-volume inflation can't crowd real coins out of the cut
    for ex in cfg.get("exchanges", []):
        name = ex.get("name", "")
        syms = universe_for(name, args.quote, args.floor_usd, args.top)
        results[name] = syms

    # Consensus filter ("no dead junk"): keep a pair on exchange X only if its
    # base trades liquid on at least one anchor crypto venue. Kills tokenized
    # equities / wash-volume junk (live case: bitget RSOXLUSDT "3.2B") that
    # passes any single-venue volume floor.
    anchor_bases = set()
    for anchor in ("binance", "bybit", "okx", "gateio", "mexc"):
        for inst in results.get(anchor) or []:
            anchor_bases.add(norm_base(inst))
    print(f"  Konsens-Anker: {len(anchor_bases)} liquid Basen (binance/bybit/okx/gateio/mexc)")

    changed = 0
    for ex in cfg.get("exchanges", []):
        name = ex.get("name", "")
        syms = results.get(name)
        if syms is None:
            print(f"  {name}: ohne REST-Spec — config unverändert (tot/gezielt)")
            continue
        if not syms:
            print(f"  {name}: LEERES Ergebnis — symbols unverändert lassen", file=sys.stderr)
            continue
        if name not in ("binance", "bybit", "okx", "gateio", "mexc"):
            before = len(syms)
            syms = [s for s in syms if norm_base(s) in anchor_bases]
            if before != len(syms):
                print(f"  {name}: Konsens-Filter {before} -> {len(syms)} (Schrott entfernt)")
        # Top-N LAST: real coins win their slot instead of tokenized-stock junk
        if len(syms) > args.top:
            syms = syms[: args.top]
        if syms != ex.get("symbols"):
            ex["symbols"] = syms
            changed += 1

    if changed and not args.dry_run:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(args.config, f"{args.config}.bak-{stamp}")
        tmp = args.config + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cfg, f, indent=4)
            f.write("\n")
        import os
        os.replace(tmp, args.config)
        print(f"config aktualisiert ({changed} Exchange-Listen) — Backup .bak-{stamp}")
    else:
        print("keine Änderungen" + (" (dry-run)" if args.dry_run else ""))

if __name__ == "__main__":
    main()
