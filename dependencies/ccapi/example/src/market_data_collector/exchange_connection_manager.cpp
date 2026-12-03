#include "exchange_connection_manager.h"

#include <map>
#include <iostream>

ExchangeConnectionManager::ExchangeConnectionManager(
    std::shared_ptr<MarketDataProcessor> processor)
    : session_options_(std::make_unique<ccapi::SessionOptions>()),
      session_configs_(std::make_unique<ccapi::SessionConfigs>()),
      processor_(std::move(processor)) {

    session_ = std::make_unique<ccapi::Session>(
        *session_options_, *session_configs_, processor_.get());
}

// Depth calibration per exchange: MARKET_DEPTH_MAX picks the channel in each
// CCAPI service (allowed sets differ: binance{5,10,20}, bybit{1,50,200},
// kucoin N>5→depth50(replace), bitget ≤15→books15(replace), gateio/huobi
// {5,10,20}, bitmart {5,20,50}…), CONFLATE forces snapshot cadence where the
// raw stream is tick-by-tick (okx: CONFLATE≥100 leaves the broken TBT branch
// and selects books-400 snapshots; huobi: batches mbp-refresh).
// Exchange-specific notes (verified live where marked):
//   binance depth20@100ms partial-snapshot  ✓counts const20
//   bybit   spot-50                          ✓counts const50
//   okx     books-400 @100ms                 ✓counts const20 (TBT delivered 0 msgs)
//   mexc/coinbase/whitebit                   empirical — histogram-verified after deploy
static std::string depthOptionsFor(const std::string& exchange) {
    static const std::map<std::string, std::string> kDepthCalib = {
        {"binance",  "MARKET_DEPTH_MAX=20"},
        {"bybit",    "MARKET_DEPTH_MAX=50"},
        {"okx",      "MARKET_DEPTH_MAX=20&CONFLATE_INTERVAL_MILLISECONDS=100"},
        {"gateio",   "MARKET_DEPTH_MAX=20"},
        {"kucoin",   "MARKET_DEPTH_MAX=50"},
        {"bitget",   "MARKET_DEPTH_MAX=15"},
        {"mexc",     "MARKET_DEPTH_MAX=20"},
        {"coinbase", "MARKET_DEPTH_MAX=20"},
        {"whitebit", "MARKET_DEPTH_MAX=20"},
        {"bitstamp", "MARKET_DEPTH_MAX=20"},
        {"huobi",    "MARKET_DEPTH_MAX=20&CONFLATE_INTERVAL_MILLISECONDS=250"},
    };
    auto it = kDepthCalib.find(exchange);
    return it != kDepthCalib.end() ? it->second : std::string("MARKET_DEPTH_MAX=20");
}

void ExchangeConnectionManager::subscribe(
    const std::vector<ExchangeConfig>& cfgs) {

    std::vector<ccapi::Subscription> subs;

    for (const auto& cfg : cfgs) {
        for (const auto& sym : cfg.symbols) {
            for (const auto& ch : cfg.channels) {
                // correlation id encodes exchange:symbol:market_type
                std::string cid =
                    cfg.exchange_name + ":" + sym + ":" + cfg.market_type;

                // Per-exchange depth calibration (see depthOptionsFor below):
                // CCAPI's MARKET_DEPTH_MAX default is "1" → binance would
                // subscribe BOOK_TICKER (best bid/ask only) — useless for
                // heatmap/DOM/footprint. Options format: KEY=VALUE per '&'.
                std::string options;
                if (ch == CCAPI_MARKET_DEPTH) {
                    options = depthOptionsFor(cfg.exchange_name);
                }

                ccapi::Subscription s(
                    cfg.exchange_name,  // exchange
                    sym,                // instrument
                    ch,                 // field ("TRADE", "MARKET_DEPTH", ...)
                    options,            // depth options (see above)
                    cid                 // correlationId
                );

                subs.push_back(std::move(s));
            }
        }
    }

    session_->subscribe(subs);
    std::cout << "Subscribed to " << subs.size() << " streams\n";
}


void ExchangeConnectionManager::start() {
    running_ = true;
    // ccapi manages its own threads internally.
}

void ExchangeConnectionManager::stop() {
    running_ = false;
    if (session_) {
        session_->stop();
    }
}
