#pragma once

#include <cstdint>
#include <cstddef>

namespace HotSpine {

// Magic number for HotSpine shared memory (0x42545155 = "BTQU" little endian).
// The reader in dependencies/BTQ_Render_Engine/src/data/hotspine_data_bridge.cpp
// refuses the segment outright if the first 4 bytes are not this value.
constexpr uint32_t HOTSPINE_MAGIC = 0x42545155;

// Shared memory layout constants
constexpr uint64_t HOTSPINE_VERSION = 2;
constexpr uint64_t DEFAULT_CAPACITY = 1000000;           // 1 million trades
// 100k book snapshots for the FULL exchange universe (11 venues, ~150-200
// liquid pairs ≈ 800-1200 snaps/s). Slot = 2112 B → ~211 MB ring
// (shm total ≈ 251 MB; RAM available ~19 GB). Window ≈ 100k/rate →
// 80-125 s at the full universe, >10 min at today's 3-exchange rate —
// plenty for live heatmap/DOM/footprint (long-term history is accumulated
// app-side in OrderbookSnapshotManager).
constexpr uint64_t DEFAULT_ORDERBOOK_CAPACITY = 100000;
// Levels kept per side (bids/asks). u8 counts; best-N after sorting at the
// writer. Fixed size keeps the slot stride constant — this is THE single
// contract (the old 24 B stub / 20×2 ctypes / 200×2 bridge disagreed).
constexpr uint8_t HOTSPINE_MAX_BOOK_LEVELS = 64;
constexpr size_t HEADER_SIZE = 4096;                    // 4KB for header

// Shared memory header structure
struct SharedMemoryHeader {
    uint32_t magic;                   // HOTSPINE_MAGIC, reader validates this
    uint32_t version;                 // HOTSPINE_VERSION
    uint64_t capacity;                // Number of trade slots
    uint64_t write_index;             // Next slot to write
    uint64_t read_index;              // Next slot to read (reader owns this)
    uint64_t lost_count;              // Trades dropped on overflow

    // Orderbook ring. The writer leaves orderbook_capacity at 0 until it
    // publishes orderbooks; the reader skips the ring while the write index is 0.
    uint64_t orderbook_write_index;
    uint64_t orderbook_read_index;
    uint64_t orderbook_lost_count;
    uint64_t orderbook_capacity;

    uint8_t padding[8];
};
static_assert(sizeof(SharedMemoryHeader) <= HEADER_SIZE, "header must fit inside HEADER_SIZE");

// Trade data structure (must match between writer and reader)
struct HotTrade {
    uint64_t ts_exchange;  // exchange timestamp in microseconds
    uint64_t ts_local;     // local receive timestamp in microseconds
    double price;
    double size;
    uint32_t symbol_id;    // symbol ID (hash or mapping)
    uint8_t side;          // 0=buy, 1=sell
    uint8_t padding[3];
};
static_assert(sizeof(HotTrade) == 40, "reader indexes trades at 40 bytes per slot");

// One orderbook snapshot = fixed 2112 B slot (alignas 64 for cache lines).
// MUST match BTQ_Render_Engine/include/hotspine_data_bridge.hpp (the live
// consumer) and backtrader/hotspine/reader.py (ctypes mirror) exactly.
struct HotOrderbookLevel {
    double price;
    double size;
};

struct alignas(64) HotOrderbookSnapshot {
    uint64_t ts_exchange;
    uint64_t ts_local;
    uint32_t symbol_id;
    uint8_t bids_count;
    uint8_t asks_count;
    uint8_t padding[2];
    HotOrderbookLevel bids[HOTSPINE_MAX_BOOK_LEVELS];
    HotOrderbookLevel asks[HOTSPINE_MAX_BOOK_LEVELS];
};
static_assert(sizeof(HotOrderbookSnapshot) == 2112,
              "slot stride must match bridge (alignas 64 of 24+64*16*2=2072)");

// The reader places the trade ring at HEADER_SIZE and the orderbook ring directly
// behind it, so every offset here is absolute from the start of the segment.
static inline size_t calculateSharedMemorySize(uint64_t capacity,
                                              uint64_t orderbook_capacity = 0) {
    return HEADER_SIZE + (capacity * sizeof(HotTrade)) +
           (orderbook_capacity * sizeof(HotOrderbookSnapshot));
}

}  // namespace HotSpine
