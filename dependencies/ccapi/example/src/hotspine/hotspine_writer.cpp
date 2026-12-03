#include "hotspine_writer.hpp"
#include "hotspine_layout.hpp"

#include <sys/mman.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <cstring>
#include <iostream>
#include <chrono>
#include <functional>
#include <sstream>

namespace HotSpine {

// Simple symbol ID generator (in production, use a proper symbol mapping)
uint32_t generateSymbolId(const std::string& exchange,
                                const std::string& symbol,
                                const std::string& market_type) {
    std::stringstream ss;
    ss << exchange << ":" << symbol << ":" << market_type;
    std::string key = ss.str();
    
    // Simple hash function for symbol ID
    uint32_t hash = 5381;
    for (char c : key) {
        hash = ((hash << 5) + hash) + c; // hash * 33 + c
    }
    return hash;
}

HotSpineWriter::HotSpineWriter(const std::string& shm_name)
    : shm_name_(shm_name) {
    if (!attachToSharedMemory()) {
        std::cerr << "HotSpineWriter: Failed to attach to shared memory: " << shm_name << std::endl;
    }
}

HotSpineWriter::~HotSpineWriter() {
    // A partial batch would be silently lost otherwise -- writeTrade() only buffers.
    flushBatch();
    detachFromSharedMemory();
}

bool HotSpineWriter::attachToSharedMemory() {
    // Try to open existing shared memory, or create if it doesn't exist
    shm_fd_ = shm_open(shm_name_.c_str(), O_RDWR | O_CREAT, 0666);
    if (shm_fd_ == -1) {
        std::cerr << "HotSpineWriter: shm_open failed: " << strerror(errno) << std::endl;
        return false;
    }
    
    // Try to get size of existing shared memory
    struct stat st;
    bool needs_init = false;
    if (fstat(shm_fd_, &st) == -1) {
        // Shared memory doesn't exist or can't be stat'd, we'll create it
        needs_init = true;
    } else if (st.st_size == 0) {
        // Shared memory exists but is empty, we'll initialize it
        needs_init = true;
    }
    
    size_t shm_size;
    const size_t required_size = HotSpine::calculateSharedMemorySize(
        HotSpine::DEFAULT_CAPACITY, HotSpine::DEFAULT_ORDERBOOK_CAPACITY);
    if (needs_init) {
        // Calculate required size
        shm_size = required_size;
        
        // Set size of shared memory
        if (ftruncate(shm_fd_, shm_size) == -1) {
            std::cerr << "HotSpineWriter: ftruncate failed: " << strerror(errno) << std::endl;
            close(shm_fd_);
            shm_fd_ = -1;
            return false;
        }
    } else {
        shm_size = st.st_size;
        // Grow an existing segment to make room for the book ring. The trade
        // ring offset (HEADER_SIZE) never moves, so already-mapped consumers
        // (doorbell/cython/backtrader) keep working on their old length —
        // they only read header + trades, both below the old size.
        if (shm_size < required_size) {
            if (ftruncate(shm_fd_, required_size) == -1) {
                std::cerr << "HotSpineWriter: ftruncate(grow) failed: "
                          << strerror(errno) << std::endl;
                close(shm_fd_);
                shm_fd_ = -1;
                return false;
            }
            shm_size = required_size;
            std::cout << "HotSpineWriter: grew segment to " << shm_size
                      << " bytes (orderbook ring enabled)" << std::endl;
        }
    }
    
    // Map shared memory
    shm_size_ = shm_size;
    shm_ptr_ = mmap(nullptr, shm_size, PROT_READ | PROT_WRITE, MAP_SHARED, shm_fd_, 0);
    if (shm_ptr_ == MAP_FAILED) {
        std::cerr << "HotSpineWriter: mmap failed: " << strerror(errno) << std::endl;
        close(shm_fd_);
        shm_fd_ = -1;
        return false;
    }
    
    // Initialize pointers
    header_ = static_cast<HotSpine::SharedMemoryHeader*>(shm_ptr_);
    // The reader puts the trade ring at HEADER_SIZE, not at sizeof(header).
    trades_buffer_ = reinterpret_cast<HotSpine::HotTrade*>(static_cast<char*>(shm_ptr_) +
                                                          HotSpine::HEADER_SIZE);

    // Initialize or validate header
    if (needs_init) {
        // Initialize header
        header_->magic = HotSpine::HOTSPINE_MAGIC;
        header_->version = static_cast<uint32_t>(HotSpine::HOTSPINE_VERSION);
        header_->capacity = HotSpine::DEFAULT_CAPACITY;
        header_->write_index = 0;
        header_->read_index = 0;
        header_->lost_count = 0;
        header_->orderbook_write_index = 0;
        header_->orderbook_read_index = 0;
        header_->orderbook_lost_count = 0;
        header_->orderbook_capacity = HotSpine::DEFAULT_ORDERBOOK_CAPACITY;
        std::memset(header_->padding, 0, sizeof(header_->padding));
        
        std::cout << "HotSpineWriter: Created and initialized shared memory: " << shm_name_
                  << " (capacity: " << header_->capacity << " trades)" << std::endl;
    } else {
        // Validate header
        if (header_->magic != HotSpine::HOTSPINE_MAGIC) {
            std::cerr << "HotSpineWriter: Invalid magic 0x" << std::hex << header_->magic
                      << std::dec << " (expected 0x" << std::hex << HotSpine::HOTSPINE_MAGIC << std::dec
                      << ")" << std::endl;
            detachFromSharedMemory();
            return false;
        }
        if (header_->version != HotSpine::HOTSPINE_VERSION) {
            std::cerr << "HotSpineWriter: Invalid shared memory version: " << header_->version
                      << " (expected: " << HotSpine::HOTSPINE_VERSION << ")" << std::endl;
            detachFromSharedMemory();
            return false;
        }
        
        // lost_count is the writer's own counter and it outlives the process through
        // the shm file. Inheriting it would make isHealthy() fail forever after one
        // run overflowed the ring, with no way to recover.
        __atomic_store_n(&header_->lost_count, 0, __ATOMIC_RELEASE);

        // Segment from before the book ring (or ring just grown above):
        // activate it. Indices are already 0 from the original init; readers
        // see capacity flip 0 → DEFAULT and start consuming.
        if (header_->orderbook_capacity == 0) {
            header_->orderbook_capacity = HotSpine::DEFAULT_ORDERBOOK_CAPACITY;
        }

        std::cout << "HotSpineWriter: Successfully attached to shared memory: " << shm_name_
                  << " (capacity: " << header_->capacity << " trades)" << std::endl;
    }

    // AFTER header init/validation: capacity is final, so the book ring
    // offset (HEADER + trades) is stable. Computing this earlier would read a
    // zeroed capacity on a fresh segment and point into the trade ring.
    books_buffer_ = reinterpret_cast<HotOrderbookSnapshot*>(
        static_cast<char*>(shm_ptr_) + HotSpine::HEADER_SIZE +
        header_->capacity * sizeof(HotTrade));

    return true;
}

bool HotSpineWriter::detachFromSharedMemory() {
    if (shm_ptr_ != nullptr && shm_ptr_ != MAP_FAILED) {
        // munmap(shm_ptr_, 0) returns EINVAL and leaks the mapping.
        if (munmap(shm_ptr_, shm_size_) == -1) {
            std::cerr << "HotSpineWriter: munmap failed: " << strerror(errno) << std::endl;
            return false;
        }
        shm_ptr_ = nullptr;
        header_ = nullptr;
        trades_buffer_ = nullptr;
        books_buffer_ = nullptr;
        shm_size_ = 0;
    }
    
    if (shm_fd_ != -1) {
        close(shm_fd_);
        shm_fd_ = -1;
    }
    
    return true;
}

uint64_t HotSpineWriter::getCurrentTimestampMicros() {
    using namespace std::chrono;
    return duration_cast<microseconds>(system_clock::now().time_since_epoch()).count();
}

uint32_t HotSpineWriter::getSymbolId(const std::string& exchange, 
                                     const std::string& symbol,
                                     const std::string& market_type) const {
    return generateSymbolId(exchange, symbol, market_type);
}

bool HotSpineWriter::writeOrderBook(const std::string& exchange, const std::string& symbol,
                                    const std::string& market_type, uint64_t ts_exchange,
                                    const HotOrderbookLevel* bids, size_t nbids,
                                    const HotOrderbookLevel* asks, size_t nasks) {
    if (header_ == nullptr || books_buffer_ == nullptr ||
        header_->orderbook_capacity == 0 || (nbids == 0 && nasks == 0)) {
        return false;
    }

    const uint64_t cap = header_->orderbook_capacity;
    // ABSOLUTE monotonic index (bridge: while (last < write), slot = idx % cap).
    const uint64_t write_idx = __atomic_load_n(&header_->orderbook_write_index, __ATOMIC_RELAXED);
    HotOrderbookSnapshot& slot = books_buffer_[write_idx % cap];

    slot.ts_exchange = ts_exchange;
    slot.ts_local = getCurrentTimestampMicros();
    slot.symbol_id = getSymbolId(exchange, symbol, market_type);
    slot.bids_count = static_cast<uint8_t>(
        nbids < HotSpine::HOTSPINE_MAX_BOOK_LEVELS ? nbids : HotSpine::HOTSPINE_MAX_BOOK_LEVELS);
    slot.asks_count = static_cast<uint8_t>(
        nasks < HotSpine::HOTSPINE_MAX_BOOK_LEVELS ? nasks : HotSpine::HOTSPINE_MAX_BOOK_LEVELS);

    for (uint8_t i = 0; i < slot.bids_count; ++i) slot.bids[i] = bids[i];
    for (uint8_t i = 0; i < slot.asks_count; ++i) slot.asks[i] = asks[i];
    for (uint8_t i = slot.bids_count; i < HotSpine::HOTSPINE_MAX_BOOK_LEVELS; ++i)
        slot.bids[i] = HotOrderbookLevel{0.0, 0.0};
    for (uint8_t i = slot.asks_count; i < HotSpine::HOTSPINE_MAX_BOOK_LEVELS; ++i)
        slot.asks[i] = HotOrderbookLevel{0.0, 0.0};

    // Informational lost counter: reader lapped by more than the full ring
    // (the bridge resyncs itself on lap — see its catch-up block).
    const uint64_t read_idx = __atomic_load_n(&header_->orderbook_read_index, __ATOMIC_ACQUIRE);
    if (write_idx + 1 > read_idx && write_idx + 1 - read_idx > cap) {
        __atomic_fetch_add(&header_->orderbook_lost_count, 1, __ATOMIC_RELAXED);
    }

    // Publish AFTER the slot is fully written (release pairs the reader's acquire).
    __atomic_store_n(&header_->orderbook_write_index, write_idx + 1, __ATOMIC_RELEASE);
    return true;
}

bool HotSpineWriter::isHealthy() const {
    if (shm_ptr_ == nullptr || header_ == nullptr) {
        return false;
    }
    
    // Check if we're losing too many trades
    if (header_->lost_count > 1000) {
        return false;
    }
    
    return true;
}

bool HotSpineWriter::writeTrade(const MarketData::Trade& trade) {
    if (!isHealthy()) {
        write_errors_++;
        return false;
    }

    if (!batching_enabled_) {
        return writeOneToShm(trade);
    }

    // Batched: buffer the trade, and hand a full batch off to the writer *outside*
    // the critical section. The old code called flushBatch() while still holding
    // batch_mutex_, and flushBatch() locks it again -- a self-deadlock on the 100th
    // trade.
    std::vector<MarketData::Trade> full_batch;
    {
        std::lock_guard<std::mutex> lock(batch_mutex_);
        batch_buffer_.push_back(trade);
        if (batch_buffer_.size() >= batch_size_) {
            full_batch.swap(batch_buffer_);
        }
    }

    // trades_written_ is bumped in writeBatchToShm() only, so a trade is counted
    // once it is actually in shared memory, not once when it is buffered.
    if (!full_batch.empty()) {
        writeBatchToShm(full_batch);
    }
    return true;
}

size_t HotSpineWriter::pendingBatchSize() const {
    std::lock_guard<std::mutex> lock(batch_mutex_);
    return batch_buffer_.size();
}

void HotSpineWriter::flushBatch() {
    std::vector<MarketData::Trade> batch;
    {
        std::lock_guard<std::mutex> lock(batch_mutex_);
        batch.swap(batch_buffer_);
    }
    if (!batch.empty()) {
        writeBatchToShm(batch);
    }
}

bool HotSpineWriter::writeOneToShm(const MarketData::Trade& trade) {
    HotSpine::HotTrade hot_trade;
    hot_trade.ts_exchange = static_cast<uint64_t>(trade.timestamp_us);
    hot_trade.ts_local = getCurrentTimestampMicros();
    hot_trade.price = trade.price;
    hot_trade.size = trade.quantity;
    hot_trade.symbol_id = getSymbolId(trade.exchange, trade.symbol, trade.market_type);
    hot_trade.side = (trade.side == "buy") ? 0 : 1;
    std::memset(hot_trade.padding, 0, sizeof(hot_trade.padding));

    const uint64_t write_index = __atomic_load_n(&header_->write_index, __ATOMIC_ACQUIRE);
    const uint64_t read_index = __atomic_load_n(&header_->read_index, __ATOMIC_ACQUIRE);
    const uint64_t next_write_index = (write_index + 1) % header_->capacity;

    if (next_write_index == read_index) {
        header_->lost_count++;  // ring full: one slot is always kept free
        write_errors_++;
        return false;
    }

    trades_buffer_[write_index] = hot_trade;
    // Release: the trade payload must be visible before the index that publishes it.
    __atomic_store_n(&header_->write_index, next_write_index, __ATOMIC_RELEASE);
    trades_written_++;
    return true;
}

bool HotSpineWriter::writeBatchToShm(std::vector<MarketData::Trade>& batch) {
    if (!isHealthy() || batch.empty()) {
        return false;
    }

    uint64_t current_write_index = __atomic_load_n(&header_->write_index, __ATOMIC_ACQUIRE);
    const uint64_t read_index = __atomic_load_n(&header_->read_index, __ATOMIC_ACQUIRE);
    const uint64_t required_space = batch.size();

    // Same "one free slot" rule as writeOneToShm().
    const uint64_t available_space = (read_index > current_write_index)
        ? (read_index - current_write_index - 1)
        : (header_->capacity - current_write_index + read_index - 1);

    if (available_space < required_space) {
        header_->lost_count += batch.size();
        write_errors_ += batch.size();
        return false;
    }

    for (const auto& trade : batch) {
        HotSpine::HotTrade hot_trade;
        hot_trade.ts_exchange = static_cast<uint64_t>(trade.timestamp_us);
        hot_trade.ts_local = getCurrentTimestampMicros();
        hot_trade.price = trade.price;
        hot_trade.size = trade.quantity;
        hot_trade.symbol_id = getSymbolId(trade.exchange, trade.symbol, trade.market_type);
        hot_trade.side = (trade.side == "buy") ? 0 : 1;
        std::memset(hot_trade.padding, 0, sizeof(hot_trade.padding));

        trades_buffer_[current_write_index] = hot_trade;
        current_write_index = (current_write_index + 1) % header_->capacity;
    }

    __atomic_store_n(&header_->write_index, current_write_index, __ATOMIC_RELEASE);
    trades_written_ += batch.size();
    return true;
}

bool HotSpineWriter::writeTrades(const std::vector<MarketData::Trade>& trades) {
    if (!isHealthy()) {
        write_errors_++;
        return false;
    }

    bool all_success = true;
    for (const auto& trade : trades) {
        if (!writeTrade(trade)) {
            all_success = false;
        }
    }

    return all_success;
}

}  // namespace HotSpine
