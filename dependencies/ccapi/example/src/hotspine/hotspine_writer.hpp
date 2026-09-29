#pragma once

#include <cstdint>
#include <string>
#include <vector>
#include <memory>
#include <mutex>
#include <atomic>

#include "hotspine_layout.hpp"
#include "market_data_types.h"

namespace HotSpine {

// HotSpine shared memory writer interface
class HotSpineWriter {
public:
    explicit HotSpineWriter(const std::string& shm_name = "/btquant_hotspine");
    ~HotSpineWriter();

    // Write trade data to HotSpine
    bool writeTrade(const MarketData::Trade& trade);
    
    // Write batch of trades to HotSpine (more efficient)
    bool writeTrades(const std::vector<MarketData::Trade>& trades);
    
    // Get statistics
    uint64_t getTradesWritten() const { return trades_written_; }
    uint64_t getWriteErrors() const { return write_errors_; }
    
    // Check if writer is healthy
    bool isHealthy() const;
    
    // Batching control
    void setBatchingEnabled(bool enabled) { batching_enabled_ = enabled; }
    void setBatchSize(size_t size) { batch_size_ = size; }
    void flushBatch();

    // Trades accepted into the batch but not yet in shared memory.
    size_t pendingBatchSize() const;

private:
    std::string shm_name_;
    int shm_fd_{-1};
    void* shm_ptr_{nullptr};
    size_t shm_size_{0};  // munmap needs the real length, not 0
    SharedMemoryHeader* header_{nullptr};
    HotTrade* trades_buffer_{nullptr};

    mutable std::atomic<uint64_t> trades_written_{0};
    mutable std::atomic<uint64_t> write_errors_{0};
    mutable std::mutex stats_mutex_;

    // For batching writes
    std::vector<MarketData::Trade> batch_buffer_;
    mutable std::mutex batch_mutex_;
    std::atomic<bool> batching_enabled_{true};
    std::atomic<size_t> batch_size_{100};

    bool attachToSharedMemory();
    bool detachFromSharedMemory();
    uint32_t getSymbolId(const std::string& exchange,
                        const std::string& symbol,
                        const std::string& market_type) const;

    // Both take batch_mutex_ themselves, or neither does. Never call one from
    // inside a batch_mutex_ critical section -- that self-deadlocks.
    bool writeOneToShm(const MarketData::Trade& trade);
    bool writeBatchToShm(std::vector<MarketData::Trade>& batch);

    static uint64_t getCurrentTimestampMicros();
};

} // namespace HotSpine