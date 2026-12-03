#!/usr/bin/env python3
"""
verify_depth.py — per-exchange orderbook depth histogram from the HotSpine ring.

Verdict per exchange:
  CONST  = bids_count identical across snapshots → snapshot/replace semantics,
           safe for the BTQ consumer (clear+refill) → depth feed LIVE.
  VARIES = incremental deltas arrived → consumer would mis-render (replace
           semantics assume full snapshots) → demote that venue to TRADE-only.
  SILENT = no snapshots at all → subscription dead → prune or fix channel.

Usage: python3 verify_depth.py [--samples 1500]
"""
import argparse
import collections
import json
import struct
import time

PATH = "/dev/shm/btquant_hotspine"
HDR, TRADE, SLOT = 4096, 40, 2112
SYMFILE = "/dev/shm/btquant_symbols.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=1500)
    ap.add_argument("--capacity", type=int, default=1_000_000)
    args = ap.parse_args()

    syms = {}
    try:
        for e in json.load(open(SYMFILE)):
            syms[e["id"]] = f"{e['exchange']}:{e['symbol']}"
    except Exception as exc:
        print(f"symbol map unreadable: {exc}")

    off = HDR + args.capacity * TRADE
    with open(PATH, "rb") as f:
        f.seek(40)
        obw, obr, oblost, obcap = struct.unpack("<4Q", f.read(32))
        n = min(obw, args.samples)
        start = obw - n
        f.seek(off + (start % obcap) * SLOT)
        buf = f.read(n * SLOT)

    per = collections.defaultdict(collections.Counter)
    empty = 0
    for i in range(n):
        s = buf[i * SLOT:(i + 1) * SLOT]
        _, _, sym = struct.unpack_from("<QQI", s, 0)
        bc, ac = struct.unpack_from("<BB", s, 20)
        per[sym][bc] += 1
        if bc == 0 and ac == 0:
            empty += 1

    by_ex = collections.defaultdict(collections.Counter)
    for sym, counter in per.items():
        name = syms.get(sym, f"?{sym}")
        ex = name.split(":", 1)[0]
        for bc, cnt in counter.items():
            by_ex[ex][bc] += cnt

    print(f"ring: ob_w={obw} ob_r={obr} backlog={obw-obr} lost={oblost} cap={obcap} "
          f"| {n} samples, {empty} empty")
    print(f"{'exchange':12} {'verdict':8} bids_count distribution")
    ok = True
    for ex in sorted(by_ex):
        dist = dict(sorted(by_ex[ex].items()))
        if len(dist) == 1 and 0 not in dist:
            verdict = "CONST ✓"
        elif len(dist) == 1 and 0 in dist:
            verdict = "SILENT ✗"
            ok = False
        else:
            verdict = "VARIES ✗"
            ok = False
        print(f"{ex:12} {verdict:8} {dist}")
    print("ALL SNAPSHOT-SAFE ✓" if ok else "ACTION: see verdicts (demote/prune venues marked ✗)")


if __name__ == "__main__":
    main()
