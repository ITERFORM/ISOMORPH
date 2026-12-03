#include "../../include/components/chart_manager.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <iostream>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "../../include/hotspine_data_bridge.hpp"
#include "../../include/market_data_processor.hpp"
#include "../../include/symbol_registry.hpp"
#include "imgui.h"

namespace BTQuant {

ChartManager::ChartManager(std::shared_ptr<HotSpineDataBridge> bridge,
                           std::shared_ptr<RenderEngine::MarketDataProcessor> processor)
    : bridge_(bridge), processor_(processor), next_chart_id_(0) {}

uint32_t ChartManager::create_chart(const std::string& symbol_name,
                                    const std::string& exchange_name, uint32_t symbol_id,
                                    RenderEngine::TimeFrame timeframe) {
  ChartInstance chart;
  chart.symbol_name = symbol_name;
  chart.exchange_name = exchange_name;
  chart.symbol_id = symbol_id;
  chart.timeframe = timeframe;
  chart.chart_id = next_chart_id_++;
  chart.visible = true;
  chart.minimized = false;

  int chart_count = static_cast<int>(charts_.size());
  int grid_cols = 2;
  float x_offset = static_cast<float>(chart_count % grid_cols) * 650.0f + 10.0f;
  float y_offset = static_cast<float>(chart_count / grid_cols) * 450.0f + 10.0f;
  chart.position = {x_offset, y_offset};

  charts_[chart.chart_id] = chart;
  return chart.chart_id;
}

void ChartManager::destroy_chart(uint32_t chart_id) { charts_.erase(chart_id); }

void ChartManager::toggle_chart_visibility(uint32_t chart_id) {
  auto it = charts_.find(chart_id);
  if (it != charts_.end()) {
    it->second.visible = !it->second.visible;
  }
}

void ChartManager::toggle_chart_minimization(uint32_t chart_id) {
  auto it = charts_.find(chart_id);
  if (it != charts_.end()) {
    it->second.minimized = !it->second.minimized;
  }
}

void ChartManager::update_chart_position(uint32_t chart_id, const ImVec2& position) {
  auto it = charts_.find(chart_id);
  if (it != charts_.end()) {
    it->second.position = position;
  }
}

void ChartManager::update_chart_size(uint32_t chart_id, const ImVec2& size) {
  auto it = charts_.find(chart_id);
  if (it != charts_.end()) {
    it->second.size = size;
  }
}

const std::unordered_map<uint32_t, ChartInstance>& ChartManager::get_charts() const {
  return charts_;
}

std::vector<ChartInstance> ChartManager::get_visible_charts() const {
  std::vector<ChartInstance> visible_charts;
  visible_charts.reserve(charts_.size());
  for (const auto& [id, chart] : charts_) {
    if (chart.visible) {
      visible_charts.push_back(chart);
    }
  }
  return visible_charts;
}

std::vector<ChartInstance> ChartManager::get_charts_for_symbol(
    const std::string& symbol_name) const {
  std::vector<ChartInstance> symbol_charts;
  for (const auto& [id, chart] : charts_) {
    if (chart.symbol_name == symbol_name) {
      symbol_charts.push_back(chart);
    }
  }
  return symbol_charts;
}

std::optional<uint32_t> ChartManager::getSymbolId(const std::string& symbol_name) const {
  std::lock_guard<std::mutex> lock(id_map_mutex_);

  // Name-only resolution is ambiguous across exchanges (OKX and KuCoin
  // both list "BTC-USDT"): the first registry match can be an exchange
  // that never streams, which starves the chart forever. Prefer an id
  // that is actually present in the live bridge feed.
  auto active_vec = bridge_->getActiveSymbols();
  std::unordered_set<uint32_t> active(active_vec.begin(), active_vec.end());

  auto it = symbol_id_map_.find(symbol_name);
  if (it != symbol_id_map_.end() && active.count(it->second)) {
    return it->second;  // fast path: cached and streaming
  }

  auto all_symbols = SymbolRegistry::instance().get_all_symbols();
  // Deterministic exchange priority among SAME-NAME actives: an
  // arbitrary pick (e.g. a thin Huobi "BTCUSDT") silently hijacks the
  // global symbol through the chart's change callback. Binance first.
  auto prio = [](const std::string& ex) -> int {
    // Case-insensitive (SHM table = lowercase "binance"/"bybit"/...).
    std::string e;
    e.reserve(ex.size());
    for (char c : ex) e += static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    if (e == "binance") return 4;
    if (e == "okx" || e == "bybit" || e == "bitget" ||
        e == "gateio" || e == "gate" || e == "gate.io") return 3;
    if (e == "htx" || e == "huobi" || e == "mexc" ||
        e == "kucoin" || e == "whitebit") return 2;
    return 1;
  };
  std::vector<std::pair<uint32_t, int>> matches;  // (id, exchange prio)
  for (const auto& info : all_symbols) {
    if (info.symbol == symbol_name) {
      matches.emplace_back(info.id, prio(info.exchange));
    }
  }
  if (matches.empty()) {
    if (it != symbol_id_map_.end()) return it->second;
    return std::nullopt;  // Unknown symbol
  }

  uint32_t best_id = 0;
  int best_prio = -1;
  for (const auto& [id, p] : matches) {
    if (active.count(id) && (p > best_prio ||
                             (p == best_prio && (best_id == 0 || id < best_id)))) {
      best_id = id;
      best_prio = p;
    }
  }
  if (best_id != 0) {
    symbol_id_map_[symbol_name] = best_id;
    return best_id;
  }

  if (it != symbol_id_map_.end()) return it->second;  // feed not up yet
  symbol_id_map_[symbol_name] = matches.front().first;
  return matches.front().first;
}

void ChartManager::update() {
  auto active_symbol_ids = bridge_->getActiveSymbols();
  std::unordered_set<uint32_t> active_set(active_symbol_ids.begin(),
                                           active_symbol_ids.end());

  for (uint32_t symbol_id : active_symbol_ids) {
    std::string symbol_str = bridge_->getSymbolName(symbol_id);

    bool has_chart = false;
    uint32_t chart_id = 0;
    for (auto& [id, chart] : charts_) {
      if (chart.symbol_name == symbol_str && chart.symbol_id == symbol_id) {
        has_chart = true;
        chart_id = id;
        break;
      }
    }

    if (!has_chart) {
      // The same name already exists under a dead exchange id (created
      // before the feed was up): retarget that chart to the live id
      // instead of starving it or forking a duplicate.
      for (auto& [id, chart] : charts_) {
        if (chart.symbol_name == symbol_str &&
            !active_set.count(chart.symbol_id)) {
          uint32_t old_id = chart.symbol_id;
          chart.symbol_id = symbol_id;
          chart.dates.clear();
          chart.opens.clear();
          chart.highs.clear();
          chart.lows.clear();
          chart.closes.clear();
          chart.volumes.clear();
          has_chart = true;
          chart_id = id;
          std::cout << std::format(
              "[CHART] retarget chart_id={} '{}' : {} -> live id {}\n",
              id, symbol_str, old_id, symbol_id);
          break;
        }
      }
    }

    if (!has_chart) {
      std::string exchange = "Unknown";
      auto info = SymbolRegistry::instance().get_symbol_info(symbol_id);
      if (info) {
        exchange = info->exchange;
      }

      chart_id = create_chart(symbol_str, exchange, symbol_id, RenderEngine::TimeFrame::TF_1SEC);
    }

    // POPULATE BUDGET: every whole-second tick flips the current candle of
    // ALL ~95 TF_1s charts at once — unbounded populate (getCandles full
    // copy + merge per symbol) then cost 5-11ms in a SINGLE frame (the
    // [USPIKE]/[SPIKE] upd spikes). Gate first (cheap getCurrentCandle),
    // drain at most kPopulatePerFrame heavy populates per frame; charts
    // left over re-qualify next frame (gate still open).
    {
      auto it2 = charts_.find(chart_id);
      if (it2 != charts_.end()) {
        auto cur =
            processor_->getCurrentCandle(it2->second.symbol_id, it2->second.timeframe);
        const bool needed =
            !cur || it2->second.dates.empty() ||
            cur->timestamp != it2->second.last_populate_ts;
        if (needed && pending_populate_.size() < 512) {
          pending_populate_.push_back(chart_id);
        }
      }
    }
  }
  // K=3: measured 0.67ms per heavy populate (10 → 6-7ms spikes still);
  // arrivals ~95/s at the second boundary vs service 3×60=180/s → keeps
  // up with burst ≤0.3s staleness (candle flips are 1s apart anyway).
  constexpr int kPopulatePerFrame = 3;
  for (int i = 0; i < kPopulatePerFrame && !pending_populate_.empty(); ++i) {
    const uint32_t cid = pending_populate_.front();
    pending_populate_.pop_front();
    populate_chart_data(cid);
  }
}

void ChartManager::populate_chart_data(uint32_t chart_id) {
  auto it = charts_.find(chart_id);
  if (it == charts_.end()) return;

  auto& chart = it->second;
  uint32_t symbol_id = chart.symbol_id;

  // GATE BEFORE THE COPY: the old order copied the ENTIRE candle vector
  // first and only then returned on "nothing new" — the skip optimization
  // was dead (95 × full copies/frame ≈ 1.5MB every frame).
  {
    auto cur = processor_->getCurrentCandle(symbol_id, chart.timeframe);
    if (cur && cur->timestamp == chart.last_populate_ts &&
        !chart.dates.empty()) {
      return;
    }
    if (cur) chart.last_populate_ts = cur->timestamp;
  }
  auto candles = processor_->getCandles(symbol_id, chart.timeframe);
  if (candles.empty()) {
    return;
  }

  // Incremental Update Logic: Only append or update the latest candle
  size_t start_idx = 0;
  if (chart.dates.empty()) {
    chart.dates.reserve(candles.size());
    chart.opens.reserve(candles.size());
    chart.highs.reserve(candles.size());
    chart.lows.reserve(candles.size());
    chart.closes.reserve(candles.size());
    chart.volumes.reserve(candles.size());

    for (const auto& candle : candles) {
      append_candle_to(chart, candle);
    }
  } else {
    double last_stored_ts = chart.dates.back();
    bool found_overlap = false;

    // Search from the end for the last matching candle
    for (int i = (int)candles.size() - 1; i >= 0; --i) {
      double candle_ts = static_cast<double>(candles[i].timestamp) / 1000000.0;
      // Precision-safe comparison for Unix timestamps in seconds (approx 1.7e9)
      // Double precision is sufficient for ~0.001s, but let's be robust (1ms =
      // 1e-3)
      if (std::abs(candle_ts - last_stored_ts) < 0.001) {
        // Update the last candle as it might still be aggregating
        append_candle_to(chart, candles[i]);
        start_idx = i + 1;
        found_overlap = true;
        break;
      }
    }

    if (!found_overlap) {
      // If we didn't find an overlap, it could be a gap or a reset.
      // APPEND if the new data is strictly after our last data.
      if (!candles.empty() &&
          (static_cast<double>(candles[0].timestamp) / 1000000.0 > last_stored_ts)) {
        start_idx = 0;  // Prepare to append everything from the new batch
      } else {
        // Real reset or backwards jump, clear and re-populate
        chart.dates.clear();
        chart.opens.clear();
        chart.highs.clear();
        chart.lows.clear();
        chart.closes.clear();
        chart.volumes.clear();
        chart.heat_cells.clear();  // candle indices are re-based
        chart.heat.clear();
        chart.last_populate_ts = 0;
        start_idx = 0;
      }
    }
  }

  // Append ONLY new candles (or all if reset/gap)
  for (size_t i = start_idx; i < candles.size(); ++i) {
    append_candle_to(chart, candles[i]);
  }

  // --- coinwise: liquidity heatmap bands, merged from the bridge ring ---
  // The ring only keeps the last ~90 s of depth, so cells are MERGED into
  // a persistent per-chart map on every rebuild (500 ms): history grows
  // with the session instead of dying with the ring window.
  {
    const auto now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now().time_since_epoch())
                            .count();
    int64_t& last_ms = heat_last_build_ms_[chart_id];
    if (static_cast<int64_t>(now_ms) - last_ms > 500) {
      last_ms = static_cast<int64_t>(now_ms);

      const double last_price =
          chart.closes.empty() ? 0.0 : static_cast<double>(chart.closes.back());
      double tick = 0.0;
      if (auto info = SymbolRegistry::instance().get_symbol_info(symbol_id)) {
        tick = info->tick_size;
      }
      if (tick <= 0.0) {  // registry without tick: price-magnitude heuristic
        tick = last_price >= 10000.0 ? 0.1 : last_price >= 100.0 ? 0.01
                                : last_price >= 1.0 ? 0.001 : 0.0001;
      }
      const double bucket =
          std::max(tick * 10.0, last_price * 0.00006);  // ~0.006 % ≈ thin bands
      chart.heat_bucket = static_cast<float>(bucket);
      const double dur_sec =
          RenderEngine::MarketDataProcessor::getTimeFrameDuration(
              chart.timeframe) /
          1e6;

      const auto books = bridge_->getBookBuffer();
      const uint64_t cap = books.size();
      if (cap > 0 && bucket > 0.0 && !chart.dates.empty()) {
        const uint64_t write = bridge_->bookWriteIndex();
        const uint64_t window = std::min<uint64_t>(write, cap);
        constexpr uint64_t kMinTs = 1704067200000000ULL;
        for (uint64_t n = 0; n < window; ++n) {
          const HotOrderbookSnapshot& snap = books[(write - 1 - n) % cap];
          if (snap.symbol_id != symbol_id) continue;
          uint64_t ts_us = snap.ts_exchange;
          if (ts_us < kMinTs) ts_us = snap.ts_local;
          if (ts_us < kMinTs) continue;
          const double ts = static_cast<double>(ts_us) / 1e6;
          auto uit =
              std::upper_bound(chart.dates.begin(), chart.dates.end(), ts);
          if (uit == chart.dates.begin()) continue;
          const size_t ci = static_cast<size_t>(
              std::distance(chart.dates.begin(), uit) - 1);
          if (ts - chart.dates[ci] > dur_sec) continue;

          const uint32_t max_lvl_b = static_cast<uint32_t>(
              std::tuple_size<decltype(snap.bids)>::value);
          const uint32_t max_lvl_a = static_cast<uint32_t>(
              std::tuple_size<decltype(snap.asks)>::value);
          const uint32_t nb =
              std::min<uint32_t>(static_cast<uint32_t>(snap.bids_count),
                                 max_lvl_b);
          const uint32_t na =
              std::min<uint32_t>(static_cast<uint32_t>(snap.asks_count),
                                 max_lvl_a);
          for (uint32_t k = 0; k < nb; ++k) {
            const double p = snap.bids[k].price;
            const double v = snap.bids[k].size;
            if (p <= 0.0 || v <= 0.0) continue;
            const uint32_t bk = static_cast<uint32_t>(p / bucket);
            const uint64_t key = (static_cast<uint64_t>(ci) << 32) | bk;
            float& cell = chart.heat_cells[key];
            cell = std::max(cell, static_cast<float>(v));
          }
          for (uint32_t k = 0; k < na; ++k) {
            const double p = snap.asks[k].price;
            const double v = snap.asks[k].size;
            if (p <= 0.0 || v <= 0.0) continue;
            const uint32_t bk = static_cast<uint32_t>(p / bucket);
            const uint64_t key = (static_cast<uint64_t>(ci) << 32) | bk;
            float& cell = chart.heat_cells[key];
            cell = std::max(cell, static_cast<float>(v));
          }
        }
      }

      // Normalization over ALL cells, then a stride-capped emit for render.
      chart.heat_max = 1e-12f;
      for (const auto& [k, sz] : chart.heat_cells) {
        chart.heat_max = std::max(chart.heat_max, sz);
      }
      chart.heat.clear();
      const uint64_t total = chart.heat_cells.size();
      const uint64_t stride = total > 12000 ? (total / 12000 + 1) : 1;
      chart.heat.reserve(total / stride + 1);
      uint64_t seen = 0;
      for (const auto& [key, sz] : chart.heat_cells) {
        if ((seen++ % stride) != 0) continue;
        const uint32_t ci = static_cast<uint32_t>(key >> 32);
        const uint32_t bk = static_cast<uint32_t>(key & 0xFFFFFFFFu);
        if (ci >= chart.dates.size()) continue;
        ChartInstance::HeatPoint hp;
        hp.candle = ci;
        hp.price = static_cast<float>((static_cast<double>(bk) + 0.5) * bucket);
        hp.size = sz;
        chart.heat.push_back(hp);
      }
    }
  }
}

void ChartManager::append_candle_to(ChartInstance& chart,
                                    const RenderEngine::OHLCVCandle& candle) {
  chart.dates.push_back(static_cast<double>(candle.timestamp) / 1000000.0);
  chart.opens.push_back(static_cast<float>(candle.open));
  chart.highs.push_back(static_cast<float>(candle.high));
  chart.lows.push_back(static_cast<float>(candle.low));
  chart.closes.push_back(static_cast<float>(candle.close));
  chart.volumes.push_back(static_cast<float>(candle.volume));
}

void ChartManager::update_all_chart_timeframes(RenderEngine::TimeFrame new_timeframe) {
  // Update the timeframe for all charts
  for (auto& [chart_id, chart] : charts_) {
    // Store the old timeframe to compare
    RenderEngine::TimeFrame old_timeframe = chart.timeframe;
    (void)old_timeframe;  // Suppress unused variable warning

    // Update the timeframe
    chart.timeframe = new_timeframe;

    // Clear the old chart data to force a reload with the new timeframe
    chart.dates.clear();
    chart.opens.clear();
    chart.highs.clear();
    chart.lows.clear();
    chart.closes.clear();
    chart.volumes.clear();
    chart.heat_cells.clear();
    chart.heat.clear();
    chart.last_populate_ts = 0;

    // Repopulate the chart data with the new timeframe
    populate_chart_data(chart_id);
  }
}

}  // namespace BTQuant
