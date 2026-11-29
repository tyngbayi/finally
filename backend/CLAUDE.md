# Backend — Developer Guide

## Project Setup

```bash
cd backend
uv sync --extra dev   # Install all dependencies including test/lint tools
```

## Market Data API

The market data subsystem lives in `app/market/`. Use these imports:

```python
from app.market import PriceCache, PriceUpdate, MarketDataSource, create_market_data_source
```

### Core Types

- **`PriceUpdate`** — Immutable dataclass: `ticker`, `price`, `previous_price`, `timestamp`, `session_baseline`, plus properties `change`, `change_percent`, `direction` ("up"/"down"/"flat"), `session_change`, `session_change_percent`, and `to_dict()` for JSON serialization.

  **Use `session_change_percent` for anything shown as a ticker's movement.** `change_percent` is tick-over-tick (vs. the price ~500ms earlier), so it is ±0.05% noise — never label it "Daily %". `session_change_percent` measures from the first price the cache saw for that ticker.

- **`PriceCache`** — Thread-safe in-memory store. Key methods:
  - `update(ticker, price, timestamp=None) -> PriceUpdate`
  - `get(ticker) -> PriceUpdate | None`
  - `get_price(ticker) -> float | None`
  - `get_all() -> dict[str, PriceUpdate]`
  - `remove(ticker)` — also drops the ticker's session baseline, so re-adding starts a fresh session
  - `version` property — monotonic counter, increments on every update (for SSE change detection)

  The first price recorded for a ticker becomes its session baseline, carried on every subsequent `PriceUpdate`.

- **`MarketDataSource`** — Abstract interface implemented by `SimulatorDataSource` and `MassiveDataSource`. Lifecycle: `start(tickers)` -> `add_ticker()` / `remove_ticker()` -> `stop()`.

- **`create_market_data_source(cache)`** — Factory. Returns `MassiveDataSource` if `MASSIVE_API_KEY` is set, otherwise `SimulatorDataSource`.

### SSE Streaming

```python
from app.market import create_stream_router

router = create_stream_router(price_cache)  # Returns FastAPI APIRouter
# Endpoint: GET /api/stream/prices (text/event-stream)
```

Each message is a full snapshot of all tracked tickers as one JSON object keyed by ticker (not one event per ticker), emitted only when the cache version changes. A `: keepalive` comment goes out every ~15s of silence so idle proxies don't drop the connection.

### Seed Data

Default tickers: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX. Seed prices and per-ticker volatility/drift params are in `app/market/seed_prices.py`.

## Running Tests

```bash
uv run --extra dev pytest -v              # All tests
uv run --extra dev pytest --cov=app       # With coverage
uv run --extra dev ruff check app/ tests/ # Lint
```

## Demo

```bash
uv run market_data_demo.py   # Live terminal dashboard with simulated prices
```
