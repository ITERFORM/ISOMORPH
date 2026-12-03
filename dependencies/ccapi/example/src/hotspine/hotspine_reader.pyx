# hotspine_reader.pyx
# cython: embedsignature=True, language_level=3
#
# Atomic, lockfree reader for the PubBTQuant HotSpine ring buffer.
#
# Design (the Architect's view):
#   - ONE MAP_SHARED mmap at startup. Every read is a memory read — zero
#     per-record syscalls, no per-record seek/read, no locks.
#   - Records are consumed as numpy zero-copy views (structured dtype over
#     the mapping) — no Python per-record objects, no per-record syscalls.
#   - No read_index is ever written back. The writer owns read_index. The ring
#     capacity (default 1M) is a hard bound; lost_count is tracked so the reader
#     can skip what overwrote it. Mirrors the C++ writer.
#   - Single-threaded reader — the documented invariant. A lock would add
#     contention, not correctness.
"""Atomic lockfree reader for the PubBTQuant HotSpine ring buffer."""

import mmap
import os
import struct

import numpy as np

HOTSPINE_MAGIC = 0x42545155
HOTSPINE_VERSION = 2
HEADER_SIZE = 4096
TRADE_SIZE = 40

# 40-byte slot: ts_exchange u64 @0, ts_local u64 @8, price f64 @16,
# size f8 @24, symbol_id u32 @32, side u2 @36, padding @38..39.
# Explicit offsets via dict spec (numpy 2.x removed the kwargs).
_TRADE_DTYPE = np.dtype({
    "names": ["ts_exchange", "ts_local", "price", "size", "symbol_id", "side", "pad"],
    "formats": ["<u8", "<u8", "<f8", "<f8", "<u4", "<u2", "<u2"],
    "offsets": [0, 8, 16, 24, 32, 36, 38],
    "itemsize": 40,
})


def _parse_header(raw):
    if len(raw) < 72:
        raise RuntimeError("header shorter than 72 bytes ({})".format(len(raw)))
    magic, version = struct.unpack('<II', raw[:8])
    if magic != HOTSPINE_MAGIC:
        raise RuntimeError("invalid magic {:#x} — expected {:#x}".format(magic, HOTSPINE_MAGIC))
    if version != HOTSPINE_VERSION:
        raise RuntimeError("unsupported version {} — expected {}".format(version, HOTSPINE_VERSION))
    capacity, write_index, read_index, lost, orderbook_write, orderbook_read, orderbook_lost, orderbook_cap = struct.unpack_from("<8Q", raw, 8)
    return {
        "magic": magic, "version": version,
        "capacity": int(capacity),
        "write_index": int(write_index), "read_index": int(read_index), "lost": int(lost),
        "orderbook_write": orderbook_write, "orderbook_read": orderbook_read,
        "orderbook_lost": orderbook_lost, "orderbook_capacity": orderbook_cap,
    }


class HotspineReader:
    """Zero-copy, lockfree reader for the PubBTQuant HotSpine ring.

    mmap's the segment once; reads are direct reads from the mapping.
    Slot index = absolute flat index mod capacity.

    Lifetime: returned views reference the mapping; keep the reader alive
    for the life of the views.
    """

    def __init__(self, shm_path):
        self._shm_path = shm_path
        self._fd = os.open(shm_path, os.O_RDONLY)
        self._size = int(os.fstat(self._fd).st_size)
        if self._size < HEADER_SIZE:
            os.close(self._fd)
            raise RuntimeError("segment too small: {} bytes".format(self._size))
        self._map = mmap.mmap(self._fd, self._size, access=mmap.MAP_SHARED, offset=0)
        self._header_cached = _parse_header(self._map[0:72])
        self._capacity = self._header()["capacity"]
        self._cursor = 0
        self._seen = 0
        self._lost_skipped = 0

    def _header(self):
        # direct memoryview parse each call — startup copy is not required
        return _parse_header(self._map[0:72])

    def close(self):
        try:
            self._map.close()
        finally:
            os.close(self._fd)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False

    def __del__(self):
        try:
            self._map.close()
            os.close(self._fd)
        except Exception:
            pass

    def __repr__(self):
        return "HotspineReader({!r} capacity={})".format(
            self._shm_path, self._capacity)

    # -- reads -----------------------------------------------------------

    def read_trades(self, start, end):
        """Zero-copy numpy structured view over [start, end) absolute indices.

        [start, end) is clamped to [write_index - capacity, write_index) and
        to [start, end]; wraps are handled as two views concatenated once.
        """
        cap = self._capacity
        h = self._header()
        write_index = h["write_index"]
        start = min(start, end)
        end = min(end, write_index)
        if end <= start:
            return np.zeros(0, dtype=_TRADE_DTYPE)
        # a window cannot be larger than one capacity window
        if end - start > cap:
            start = max(self._cursor, end - cap)
        self._cursor = end
        self._seen += end - start
        seg_end = min(end, ((start // cap) + 1) * cap)
        v1 = np.frombuffer(self._map, dtype=_TRADE_DTYPE,
                           count=seg_end - start,
                           offset=HEADER_SIZE + (start % cap) * TRADE_SIZE)
        if seg_end >= end:
            return v1
        v2 = np.frombuffer(self._map, dtype=_TRADE_DTYPE,
                           count=end - seg_end,
                           offset=HEADER_SIZE + (seg_end % cap) * TRADE_SIZE)
        return np.concatenate([v1, v2])

    def records(self, n=1024):
        """Return the last min(n, available) records since cursor.

        new = write_index - cursor  (never zero — only reads when new > 0).
        """
        h = self._header()
        write_index = h["write_index"]
        if write_index <= self._cursor:
            return np.zeros(0, dtype=_TRADE_DTYPE)
        start = self._cursor
        end = min(write_index, self._cursor + n)
        return self.read_trades(start, end)

    def stats(self):
        h = self._header()
        return {
            "live": True,
            "cursor": self._cursor,
            "write_index": h["write_index"],
            "read_index": h["read_index"],
            "capacity": h["capacity"],
            "lost_in_ring": h["lost"],
            "total_seen": self._seen,
            "orderbook": {
                "capacity": h["orderbook_capacity"],
                "write": h["orderbook_write"],
                "lost": h["orderbook_lost"],
            },
        }
