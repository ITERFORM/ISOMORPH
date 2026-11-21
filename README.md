# ISOMORPH

**BY ITERFORM**

### Event-native market research & execution infrastructure.

**One market model. No simulation/live split-brain.**

ISOMORPH is a hybrid Python/C++ framework for systematic market research, strategy development, real-time market intelligence, backtesting, and live execution.

Its central design principle is consistency: historical research and live operation should speak the same market language. The same event model, the same analytical logic, and the same strategy architecture — without maintaining two disconnected worlds for simulation and production.

Python provides the research and strategy environment. C++ handles performance-sensitive market-data processing and detection. Shared-memory infrastructure connects the two, while SQL Server provides the persistent foundation for market data, analysis, and auditability.

ISOMORPH is built around a simple idea:

> **Markets produce events. Strategies consume events. Execution acts on them. The model should remain the same throughout.**

---

[![Python](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![C++](https://img.shields.io/badge/C%2B%2B-17%2B-red.svg)](https://en.cppreference.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Backtrader](https://img.shields.io/badge/Backtrader-Custom%20Framework-orange.svg)](https://www.backtrader.com/)

## Core Principles

**One market model**

Historical replay and live processing should operate on consistent event semantics. Backtests are not an alternate universe with conveniently different assumptions.

**Research without black boxes**

Indicators, transformations, signal generation, and risk calculations should be inspectable. Analytical transparency is a design requirement, not a dashboard feature.

**Performance where it matters**

Use Python where flexibility and iteration speed matter. Move performance-sensitive data paths and computational workloads into native C++.

**Data is infrastructure**

Market data is not disposable input. It is a first-class system component with persistent storage, precise timestamps, reproducibility, and audit trails.

**Execution is part of the model**

A profitable backtest is not sufficient. Liquidity, spread, order-book conditions, slippage, and execution quality must be considered when translating research into live operation.

---

## Architecture

ISOMORPH is organized into interconnected layers rather than isolated tools.

```mermaid
flowchart TD
    A["Exchange Market Feeds"] --> B["C++ Market Data Collectors"]
    B --> C["HotSpine Shared-Memory Pipeline"]
    C --> D["C++ Market Intelligence"]
    C --> E["Python Strategy Engine"]
    D --> E
    C --> F["BigBrainCentral / SQL Server"]
    F --> G["Historical Research & Event Replay"]
    G --> E
    E --> H["Execution & Order Management"]
    H --> I["Exchange Connectivity"]
    I --> A
    E --> J["Analytics & QuantStats"]
```

### 1. Market Data Infrastructure — C++

Native market-data collectors connect to exchange WebSocket feeds through CCAPI and related components.

Current integrations include:

- Binance
- OKX
- Bybit
- Coinbase
- Kraken

The ingestion layer is designed for concurrent market-data processing without relying on repeated REST polling in the hot path.

Actual exchange connection, subscription, and service limits still apply.

### 2. HotSpine — Shared-Memory Transport

HotSpine provides the low-overhead shared-memory data path between native components and the Python environment.

It is designed to minimize unnecessary serialization, copying, and coordination overhead when moving market events between processes.

The objective is straightforward: keep the hot path lean without sacrificing the accessibility of the broader research environment.

### 3. Market Intelligence — C++

The native detection engine evaluates market behavior across several independent signal categories.

Current detector concepts include:

| Detector | Research focus |
|---|---|
| Stop Hunt | Wick structures, liquidity sweeps, and stop-run-like behavior |
| Liquidity Imbalance | Order-book asymmetry and changing liquidity conditions |
| Large-Trade Lead/Lag | Large trade activity and cross-market reaction |
| Spread Arbitrage | Cross-exchange spread and pricing dislocations |
| Spoofing | Order-book behavior consistent with deceptive liquidity patterns |

These detectors produce analytical signals, not proof of intent or guaranteed trading opportunities.

The architecture is designed to support independent components, parallel processing, and future detector extensions.

### 4. Strategy & Research — Python

The Python layer provides the accessible environment for strategy development, experimentation, and systematic analysis.

It builds on a customized Backtrader framework and includes:

- Unified strategy scaffolding and order management
- Technical indicators and Ehlers-derived implementations
- Multi-timeframe and multi-source market analysis
- DCA and position-management utilities
- Strategy telemetry and diagnostics
- Historical backtesting and optimization
- Direct access to the HotSpine data pipeline

The goal is to keep strategy development expressive while maintaining a consistent relationship with the underlying market-data infrastructure.

### 5. Execution & Operations

Research does not end when a signal is generated.

The execution layer provides the operational foundation for moving from strategy logic to actual orders:

- Order and position management
- Live market connectivity
- Execution monitoring and telemetry
- Risk and liquidity-aware decision making
- Slippage and spread considerations
- Operational monitoring, alerting, and recovery

Backtest assumptions and live execution constraints should be explicit rather than silently diverging.

### 6. BigBrainCentral — Persistent Market Data

SQL Server acts as the persistent data foundation for market-data ingestion, historical research, and auditability.

The storage architecture is designed around:

- High-throughput ingestion
- Microsecond timestamp precision
- Structured market and order-book data
- Persistent historical records
- Reproducible research inputs
- Traceable analytical and execution history

The database is intended to be infrastructure, not merely a place to dump results.

---

## Key Capabilities

### Real-Time Market Intelligence

Analyze market behavior across multiple exchanges and data streams.

- Parallel C++ detection components
- Cross-exchange market observation
- Trade-flow and order-book analysis
- Liquidity and spread monitoring
- Extensible signal generation

### Research & Backtesting

Develop and evaluate strategies using a consistent market-data model.

- Customized Backtrader integration
- Historical market-data replay
- Technical and custom indicators
- Multi-timeframe research
- Strategy diagnostics and telemetry
- QuantStats performance analysis
- Parameter optimization with Optuna

### Execution Quality

Treat the quality of execution as part of strategy performance.

- Spread and liquidity awareness
- Order-book condition monitoring
- Slippage considerations
- Position and order management
- Live execution telemetry

### Transparency & Auditability

Every analytical result should have an explainable path back to its inputs.

- Indicator calculation visibility
- Traceable market-data pipelines
- Inspectable signal generation
- Strategy and execution telemetry
- Persistent historical records

---

## Quick Start

### Requirements

- Python 3.12+
- C++17-compatible compiler
- Linux (Ubuntu 20.04+, Arch Linux, or equivalent)
- 8 GB RAM minimum; 16 GB recommended
- GCC 7+ or Clang 5+ (a recent GCC version is recommended)
- SQL Server for the persistent market-data infrastructure

### Installation

Clone the repository, including its submodules:

```bash
git clone --recurse-submodules https://github.com/ItsXactlY/ISOMORPH.git
cd ISOMORPH
```

Run the installation process:

```bash
bash Installers/install_all.sh
```

The installation workflow coordinates the primary environment setup, including:

- Python environment and framework dependencies
- CCAPI C++ components
- Native market-data collector components
- Market intelligence and detector components
- HotSpine shared-memory setup
- SQL Server integration and native adapter compilation
- Database configuration and local secret handling

Some integrations and optional components may require additional configuration.

**Security:** Generated credentials and local configuration belong in local secret-management files. Never commit generated passwords, API keys, or exchange credentials.

### Your First Backtest

A minimal CCXT-based example:

```python
from backtrader import backtest
from backtrader.strategies.Vumanch_A import VuManchCipher_A
from backtrader.utils.ccxt_data import get_crypto_data

data = get_crypto_data(
    "BTC/USDT",
    "2024-01-01",
    "2024-01-31",
    "1h",
    "binance",
)

result = backtest(
    strategy=VuManchCipher_A,
    data=data,
    init_cash=10_000,
    quantstats=True,
    plot=True,
)
```

This example demonstrates the research and backtesting interface. Live execution requires the corresponding exchange and execution configuration.

### Real-Time Market Monitoring

Start the native market-data collector:

```bash
cd dependencies/ccapi/example/build/src/market_data_collector
./market_data_collector
```

In another terminal, launch the detector monitor:

```bash
cd tests/new/build
./manipulation_monitor
```

The exact components and configuration depend on the available build targets and exchange setup.

---

## Documentation

### Getting Started

- [Installation Guide](docs/installation.md)
- [Quick Start Guide](docs/quickstart.md)
- [Manipulation Detection Quick Start](tests/new/QUICKSTART.md)

### Strategy Development

- [Strategy Development](docs/user-guide/strategies.md)
- [Indicators Reference](docs/user-guide/indicators.md)
- [Data Sources](docs/user-guide/data-sources.md)
- [Backtesting](docs/user-guide/backtesting.md)

### Technical Reference

- [Architecture Overview](docs/technical/architecture.md)
- [Market Data Collection](dependencies/ccapi/example/src/market_data_collector/market_data_collector.md)
- [HotSpine](docs/technical/hotspine.md)
- [Manipulation Detectors](tests/new/ARCHITECTURE.md)
- [BigBrainCentral](docs/technical/bigbraincentral.md)
- [API Reference](docs/technical/api-reference.md)
- [Configuration](docs/technical/configuration.md)

### Additional Resources

- [Performance Dashboard](dependencies/dashboard/README.md)
- [Troubleshooting](docs/troubleshooting.md)
- [FAQ](docs/faq.md)

---

## Development

ISOMORPH combines Python and native C++ components. Development therefore involves both the research environment and the underlying infrastructure.

Clone the repository:

```bash
git clone https://github.com/ItsXactlY/ISOMORPH.git
cd ISOMORPH
```

Set up the development environment:

```bash
bash Installers/install.sh --dev
```

Run the Python test suite:

```bash
python -m pytest
```

### Contributing

Contributions are welcome, particularly in areas such as:

- Market-data ingestion and processing
- Shared-memory transport and performance
- Indicator implementations and verification
- Market microstructure research
- Execution quality and risk controls
- Testing, documentation, and reproducibility

For larger architectural changes, open an issue or discussion before submitting a pull request.

---

## Performance & Benchmarking

ISOMORPH is designed for high-throughput market-data workloads and performance-sensitive processing.

Meaningful performance numbers, however, require more than a headline throughput figure. They depend on hardware, exchange feeds, subscription depth, event distribution, instrumentation, and the measurement boundary.

Benchmarks should therefore include:

- Hardware and compiler configuration
- Number of exchanges and active symbols
- Event types and order-book depth
- Measurement methodology
- Throughput and latency distributions
- CPU and memory utilization

The project favors reproducible measurements over hardware-independent performance claims.

---

## Project Philosophy

ISOMORPH is not intended to be another collection of indicators wrapped around an exchange API.

It is an attempt to build a coherent market-research and execution environment in which data acquisition, event processing, strategy logic, historical replay, and operational execution belong to the same architecture.

A backtest should be a meaningful experiment on market events — not a simulation whose assumptions disappear the moment real orders enter the picture.

A signal should be inspectable.

An execution decision should be explainable.

A dataset should be reproducible.

And performance should be measured, not advertised.

---

## License

ISOMORPH is released under the [MIT License](LICENSE).

## Acknowledgements

ISOMORPH builds on and integrates several excellent open-source projects and technologies:

- [Backtrader](https://www.backtrader.com/) — Strategy and backtesting framework
- [CCAPI](https://github.com/crypto-chassis/ccapi) — Exchange connectivity and market-data infrastructure
- [QuantStats](https://github.com/ranaroussi/quantstats) — Portfolio and strategy analytics
- [Optuna](https://optuna.org/) — Hyperparameter optimization

---

**ISOMORPH — BY ITERFORM**

*One market model. No simulation/live split-brain.*

**Research the market. Understand the events. Respect execution.**
