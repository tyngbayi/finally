# Market Data Backend — Detailed Design

Implementation design for the FinAlly market data subsystem: the unified source interface, the shared price cache, the GBM simulator, the Massive (Polygon.io) REST client, the SSE stream, and how the rest of the backend drives them (tracked ticker set, startup, reset, trades, valuation).

**Contract:** `planning/PLAN.md` §6 (Market Data), plus the parts of §7, §8 and §12 that read or change market state.
**Code location:** `backend/app/market/`
**Supersedes:** `planning/archive/MARKET_DATA_DESIGN.md`. That version predates the session baseline, the SSE keepalive, ticker validation, the tracked-set rule and reset reconciliation. It also contains the Massive timestamp bug described in §9.1.

---

## 0. Status and Deltas

Most of this design is already implemented and tested (see `MARKET_DATA_SUMMARY.md`). This document describes the **target** state. Each section marks its status:

- **[built]**: matches the code in `backend/app/market/` today
- **[change]**: the code exists but must change, for the reason given
- **[new]**: does not exist yet

| # | Item | Status | Why |
|---|------|--------|-----|
| D1 | Massive client reads `last_trade.timestamp`, which does not exist on the SDK's `LastTrade` model. Every snapshot hits `AttributeError` and is skipped, so **Massive mode currently caches no prices at all**. | **[change] — bug** | Verified against `massive` `LastTrade` (fields: `sip_timestamp`, `participant_timestamp`, … in **nanoseconds**). The unit tests mock snapshots with `MagicMock`, which accepts any attribute, so they hide the bug. See §9.1. |
| D2 | Massive poll in flight can write a ticker back into the cache after `remove_ticker()` | [change] | Race between the thread-pool fetch and removal. See §9.4. |
| D3 | Massive has no backoff after failures; a bad key logs an error every 15s forever | [change] | §9.5 |
| D4 | `stream.py` registers the route on a module-level `APIRouter`, so calling `create_stream_router()` twice registers `/prices` twice | [change] | Open item from the archived review (3.6). See §11. |
| D5 | Ticker normalization and validation (`^[A-Z.]{1,5}$`) | [new] | PLAN §6. A single helper shared by every entry point. See §6. |
| D6 | `TickerTracker`: reconciles the source's ticker set with *watchlist ∪ open positions* | [new] | PLAN §6 "Tracked Ticker Set" and §8 reset steps 2-4. Noted as outstanding in `MARKET_DATA_SUMMARY.md`. See §12. |
| D7 | FastAPI lifespan wiring, trade fill-price lookup, shared valuation function | [new] | Consumers of this layer. Their market-data-facing parts are specified here (§13-§14). |
| D8 | `MASSIVE_POLL_INTERVAL` env var | [new] | Lets paid tiers poll faster without a code change. See §16. |

---

## 1. Requirements Traceability

| PLAN.md requirement | Where it is satisfied |
|---|---|
| Two implementations, one interface; env-selected | `interface.py`, `factory.py` (§5, §10) |
| GBM, ~500ms, correlated, random 2-5% events, realistic seeds | `simulator.py`, `seed_prices.py` (§7, §8) |
| Unknown tickers: simulator invents a $50-$300 price with sigma 0.25, mu 0.05 | `GBMSimulator._add_ticker_internal` (§8) |
| Tickers trimmed, uppercased, matched against `^[A-Z.]{1,5}$`, otherwise 400 | `tickers.normalize_ticker` (§6) |
| Massive: REST polling, batched snapshot, 15s free-tier interval | `massive_client.py` (§9) |
| Massive: unknown ticker → no price, stays on the watchlist | §9.3: nothing is written to the cache |
| Shared cache: latest price, previous price, timestamp | `cache.py` (§4) |
| Session baseline plus `session_change` / `session_change_percent`; dropped on removal | `PriceCache` + `PriceUpdate` (§3, §4) |
| Cache has no TTL (a stale price is not a missing price) | §4: entries are only removed by `remove()` |
| Tracked set = watchlist ∪ non-zero positions | `TickerTracker.sync()` (§12) |
| SSE: full snapshot keyed by ticker, `retry: 1000`, change-gated, 15s keepalive | `stream.py` (§11) |
| DB initialized **before** the market task starts | Lifespan (§13) |
| Reset: DB first, then recompute the tracked set, remove the extras, add the missing; retained tickers keep their baseline | `TickerTracker.sync()` called from `/api/reset` (§12.4) |
| Trade fill price from cache; reject if missing, never fill at 0 | `get_fill_price()` (§14.1) |
| Valuation: live price else `avg_cost`, flagged `live`/`book` | `value_portfolio()` (§14.2) |

---

## 2. Architecture

```
                         ┌───────────────────────────────┐
  MASSIVE_API_KEY ──────▶│ create_market_data_source()   │
                         └──────────────┬────────────────┘
                                        │ returns one of
                 ┌──────────────────────┴───────────────────────┐
                 ▼                                              ▼
     SimulatorDataSource                               MassiveDataSource
     (GBMSimulator, 500ms task)                        (REST snapshot poll, 15s task)
                 │  cache.update()                              │ cache.update()
                 └──────────────────────┬───────────────────────┘
                                        ▼
                              ┌───────────────────┐
                              │    PriceCache     │  latest price, previous price,
                              │  (thread-safe)    │  timestamp, session baseline, version
                              └─────────┬─────────┘
            ┌───────────────────────────┼─────────────────────────────┐
            ▼                           ▼                             ▼
   SSE /api/stream/prices      Trade execution               value_portfolio()
   (version-gated snapshot)    (fill price; reject if None)  (/api/portfolio, snapshot task)

   TickerTracker ── add_ticker()/remove_ticker() ──▶ active source
        ▲
        └── watchlist routes, trade execution, /api/reset, startup
            (pass in: watchlist ∪ open positions, computed from the DB)
```

Rules that hold throughout:

1. **Producers write only to the cache; consumers read only from the cache.** Nothing downstream asks a source for a price.
2. **Exactly one producer** runs per process, selected once at startup.
3. **The market layer knows nothing about SQLite.** The tracked set is computed by the caller from the DB and handed to `TickerTracker.sync()`. This keeps `app/market/` testable without a database.
4. **All tickers inside the market layer are already normalized.** Validation happens at the boundary (§6). Sources still `strip().upper()` defensively, because doing so costs nothing.

### File Structure

```
backend/app/market/
  __init__.py        # public re-exports                                   [change: add new names]
  models.py          # PriceUpdate                                         [built]
  cache.py           # PriceCache                                          [built]
  interface.py       # MarketDataSource ABC                                [built]
  tickers.py         # normalize_ticker, InvalidTickerError, TICKER_RE     [new]
  seed_prices.py     # SEED_PRICES, TICKER_PARAMS, correlations            [built]
  simulator.py       # GBMSimulator + SimulatorDataSource                  [built]
  massive_client.py  # MassiveDataSource                                   [change: D1-D3, D8]
  factory.py         # create_market_data_source                           [change: D8]
  stream.py          # create_stream_router (SSE)                          [change: D4]
  tracker.py         # TickerTracker                                       [new]
```

`__init__.py` target:

```python
"""Market data subsystem for FinAlly."""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate
from .stream import create_stream_router
from .tickers import InvalidTickerError, normalize_ticker
from .tracker import TickerTracker

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "create_market_data_source",
    "create_stream_router",
    "InvalidTickerError",
    "normalize_ticker",
    "TickerTracker",
]
```

---

## 3. Data Model — `models.py` [built]

`PriceUpdate` is the only type that leaves the market layer. It is immutable, and every derived value is computed on access, so a stored update can never disagree with itself.

```python
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    session_baseline: float | None = None                 # first price seen this session

    @property
    def change(self) -> float:
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Tick-over-tick (~500ms). NOT a daily move. Never label it 'Daily %'."""
        if self.previous_price == 0:
            return 0.0
        return round((self.price - self.previous_price) / self.previous_price * 100, 4)

    @property
    def session_change(self) -> float:
        if not self.session_baseline:
            return 0.0
        return round(self.price - self.session_baseline, 4)

    @property
    def session_change_percent(self) -> float:
        """What the UI shows as 'Change' / 'Session %'."""
        if not self.session_baseline:
            return 0.0
        return round((self.price - self.session_baseline) / self.session_baseline * 100, 4)

    @property
    def direction(self) -> str:
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "timestamp": self.timestamp,
            "change": self.change,
            "change_percent": self.change_percent,
            "direction": self.direction,
            "session_baseline": self.session_baseline,
            "session_change": self.session_change,
            "session_change_percent": self.session_change_percent,
        }
```

Example (`to_dict()`, as it appears on the wire):

```json
{
  "ticker": "AAPL", "price": 190.5, "previous_price": 190.42, "timestamp": 1764374400.0,
  "change": 0.08, "change_percent": 0.042, "direction": "up",
  "session_baseline": 190.0, "session_change": 0.5, "session_change_percent": 0.2632
}
```

`to_dict()` is also the per-ticker shape for `GET /api/watchlist` entries, so the REST and SSE payloads for a ticker are identical.

---

## 4. Price Cache — `cache.py` [built]

```python
from __future__ import annotations

import time
from threading import Lock

from .models import PriceUpdate


class PriceCache:
    """Thread-safe latest-price store. One writer (the active source), many readers."""

    def __init__(self) -> None:
        self._prices: dict[str, PriceUpdate] = {}
        self._baselines: dict[str, float] = {}
        self._lock = Lock()
        self._version: int = 0

    def update(self, ticker: str, price: float, timestamp: float | None = None) -> PriceUpdate:
        with self._lock:
            ts = timestamp or time.time()
            prev = self._prices.get(ticker)
            previous_price = prev.price if prev else price
            baseline = self._baselines.setdefault(ticker, round(price, 2))
            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=round(previous_price, 2),
                timestamp=ts,
                session_baseline=baseline,
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def get(self, ticker: str) -> PriceUpdate | None:
        with self._lock:
            return self._prices.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        update = self.get(ticker)
        return update.price if update else None

    def get_all(self) -> dict[str, PriceUpdate]:
        with self._lock:
            return dict(self._prices)

    def remove(self, ticker: str) -> None:
        """Drop price AND session baseline. Re-adding starts a fresh session."""
        with self._lock:
            self._prices.pop(ticker, None)
            self._baselines.pop(ticker, None)

    @property
    def version(self) -> int:
        return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: str) -> bool:
        with self._lock:
            return ticker in self._prices
```

Semantics that downstream code relies on:

| Behaviour | Consequence |
|---|---|
| First `update()` for a ticker sets `previous_price == price` (`direction="flat"`) and fixes the baseline | No spurious flash on first appearance; Session % starts at 0.00% |
| **No TTL.** Entries leave only through `remove()` | A Massive outage leaves the last known price in place. That is a stale price, not a missing one, so valuation keeps using it (PLAN §7) |
| `remove()` drops the baseline | Re-adding a ticker starts a new session; reset keeps baselines for retained tickers simply by not removing them |
| `version` bumps on every write, even when the price is unchanged | SSE emits a fresh snapshot after each Massive poll, which is cheap and keeps timestamps current |
| `Lock`, not `asyncio.Lock` | The Massive fetch runs in a worker thread (`asyncio.to_thread`). Writes happen on the loop today, but the lock makes the class safe either way |
| `version` is read without the lock | Atomic under the GIL. If the project moves to free-threaded Python, take the lock here |

---

## 5. Abstract Interface — `interface.py` [built]

```python
from abc import ABC, abstractmethod


class MarketDataSource(ABC):
    """Producers push into a shared PriceCache on their own schedule.

    Contract (both implementations, verified by a shared conformance test in §17):
      * start() is called exactly once, before add/remove.
      * add_ticker / remove_ticker are idempotent.
      * remove_ticker also removes the ticker from the PriceCache (price + baseline).
      * get_tickers() returns the set being produced, in insertion order.
      * stop() is idempotent; after it returns, the source never writes to the cache.
      * Inputs are expected to be normalized (§6); sources strip/upper defensively.
    """

    @abstractmethod
    async def start(self, tickers: list[str]) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None: ...

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None: ...

    @abstractmethod
    def get_tickers(self) -> list[str]: ...
```

Differences between the two implementations that callers must know about:

| | Simulator | Massive |
|---|---|---|
| Price available after `add_ticker()` | **Immediately**: the seed price is written to the cache during the call | **On the next poll**, up to `poll_interval` later; never, for an unknown symbol |
| Price available after `start()` | Immediately (seeds written) | After the first poll, which `start()` awaits. Can be empty if that poll fails |
| Unknown symbol | Invented price ($50-$300) | No cache entry at all |
| Update cadence | 500ms | 15s by default (§16) |

---

## 6. Ticker Normalization — `tickers.py` [new]

One function, used by **every** entry point that accepts a ticker: `POST /api/watchlist`, `DELETE /api/watchlist/{ticker}`, `POST /api/portfolio/trade`, and LLM-issued trades and watchlist changes. Putting it in the market layer means there is exactly one definition of a valid symbol.

```python
"""Ticker normalization and validation (PLAN.md §6)."""

from __future__ import annotations

import re

TICKER_RE = re.compile(r"^[A-Z.]{1,5}$")


class InvalidTickerError(ValueError):
    """Raised for input that is not a valid ticker. Message is UI-displayable."""


def normalize_ticker(raw: object) -> str:
    """Trim and uppercase, then validate against ^[A-Z.]{1,5}$.

    >>> normalize_ticker("  aapl ")
    'AAPL'
    >>> normalize_ticker("brk.b")
    'BRK.B'
    >>> normalize_ticker("GOOGLE1")
    Traceback (most recent call last):
    InvalidTickerError: Invalid ticker 'GOOGLE1': use 1-5 letters (A-Z), optionally with '.'
    """
    if not isinstance(raw, str):
        raise InvalidTickerError("Ticker must be a string")
    ticker = raw.strip().upper()
    if not TICKER_RE.fullmatch(ticker):
        shown = raw.strip()[:20] or "(empty)"
        raise InvalidTickerError(
            f"Invalid ticker '{shown}': use 1-5 letters (A-Z), optionally with '.'"
        )
    return ticker
```

Mapping to HTTP 400 (in the API layer; PLAN §8 error shape):

```python
from fastapi import HTTPException
from app.market import InvalidTickerError, normalize_ticker

def ticker_or_400(raw: object) -> str:
    try:
        return normalize_ticker(raw)
    except InvalidTickerError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
```

In the chat flow, the same `InvalidTickerError` becomes a per-action `{"status": "rejected", "error": str(e)}` rather than an HTTP error (PLAN §8, "Trades requested by the LLM").

---

## 7. Seed Prices & Parameters — `seed_prices.py` [built]

```python
SEED_PRICES: dict[str, float] = {
    "AAPL": 190.00, "GOOGL": 175.00, "MSFT": 420.00, "AMZN": 185.00, "TSLA": 250.00,
    "NVDA": 800.00, "META": 500.00, "JPM": 195.00, "V": 280.00, "NFLX": 600.00,
}

# sigma: annualized volatility; mu: annualized drift
TICKER_PARAMS: dict[str, dict[str, float]] = {
    "AAPL": {"sigma": 0.22, "mu": 0.05},
    "GOOGL": {"sigma": 0.25, "mu": 0.05},
    "MSFT": {"sigma": 0.20, "mu": 0.05},
    "AMZN": {"sigma": 0.28, "mu": 0.05},
    "TSLA": {"sigma": 0.50, "mu": 0.03},   # high vol
    "NVDA": {"sigma": 0.40, "mu": 0.08},   # high vol, strong drift
    "META": {"sigma": 0.30, "mu": 0.05},
    "JPM":  {"sigma": 0.18, "mu": 0.04},   # low vol (bank)
    "V":    {"sigma": 0.17, "mu": 0.04},   # low vol (payments)
    "NFLX": {"sigma": 0.35, "mu": 0.05},
}

DEFAULT_PARAMS: dict[str, float] = {"sigma": 0.25, "mu": 0.05}   # PLAN §6 unknown tickers

CORRELATION_GROUPS: dict[str, set[str]] = {
    "tech": {"AAPL", "GOOGL", "MSFT", "AMZN", "META", "NVDA", "NFLX"},
    "finance": {"JPM", "V"},
}
INTRA_TECH_CORR = 0.6
INTRA_FINANCE_CORR = 0.5
CROSS_GROUP_CORR = 0.3    # cross-sector and unknown tickers
TSLA_CORR = 0.3           # TSLA vs anything
```

The default watchlist seed in `backend/db/` must use the same 10 symbols, so every default ticker starts at a realistic price.

---

## 8. GBM Simulator — `simulator.py` [built]

### 8.1 Math

Per tick, for each ticker *i*:

```
S_i(t+dt) = S_i(t) · exp( (μ_i − σ_i²/2)·dt + σ_i·√dt·Z_i )
Z = L · ε,   ε ~ N(0, I),   L = cholesky(C)
dt = 0.5 s / (252 · 6.5 · 3600 s) ≈ 8.48e-8 trading-years
```

- GBM is multiplicative, so prices can never reach zero or go negative.
- For AAPL (σ=0.22) the per-tick standard deviation is σ·√dt ≈ 0.0064%, about 1.2¢ at $190. Sub-cent noise accumulates into a visible but plausible path.
- `C` is the pairwise correlation matrix from §7. With every off-diagonal entry in [0.3, 0.6] and a block structure, it is positive definite for any ticker set, so `np.linalg.cholesky` succeeds. A test with 25+ mixed tickers guards this (§17).
- **Events:** each ticker has p = 0.001 per tick of an extra ×(1 ± U(2%, 5%)) shock. At 10 tickers × 2 ticks/s that is about one event every 50s somewhere on the board.

### 8.2 Code

```python
class GBMSimulator:
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR

    def __init__(self, tickers: list[str], dt: float = DEFAULT_DT,
                 event_probability: float = 0.001) -> None:
        self._dt = dt
        self._event_prob = event_probability
        self._tickers: list[str] = []
        self._prices: dict[str, float] = {}
        self._params: dict[str, dict[str, float]] = {}
        self._cholesky: np.ndarray | None = None
        for t in tickers:
            self._add_ticker_internal(t)
        self._rebuild_cholesky()          # once, not per ticker

    def step(self) -> dict[str, float]:
        n = len(self._tickers)
        if n == 0:
            return {}
        z = np.random.standard_normal(n)
        if self._cholesky is not None:
            z = self._cholesky @ z
        out: dict[str, float] = {}
        for i, t in enumerate(self._tickers):
            mu, sigma = self._params[t]["mu"], self._params[t]["sigma"]
            self._prices[t] *= math.exp((mu - 0.5 * sigma**2) * self._dt
                                        + sigma * math.sqrt(self._dt) * z[i])
            if random.random() < self._event_prob:
                self._prices[t] *= 1 + random.uniform(0.02, 0.05) * random.choice([-1, 1])
            out[t] = round(self._prices[t], 2)
        return out

    def add_ticker(self, ticker: str) -> None:
        if ticker in self._prices:
            return
        self._add_ticker_internal(ticker)
        self._rebuild_cholesky()

    def remove_ticker(self, ticker: str) -> None:
        if ticker not in self._prices:
            return
        self._tickers.remove(ticker)
        del self._prices[ticker], self._params[ticker]
        self._rebuild_cholesky()

    def get_price(self, ticker: str) -> float | None:
        return self._prices.get(ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    def _add_ticker_internal(self, ticker: str) -> None:
        if ticker in self._prices:
            return
        self._tickers.append(ticker)
        # PLAN §6: unknown tickers get a random $50-$300 start and default params
        self._prices[ticker] = SEED_PRICES.get(ticker, random.uniform(50.0, 300.0))
        self._params[ticker] = TICKER_PARAMS.get(ticker, dict(DEFAULT_PARAMS))

    def _rebuild_cholesky(self) -> None:
        n = len(self._tickers)
        if n <= 1:
            self._cholesky = None
            return
        corr = np.eye(n)
        for i in range(n):
            for j in range(i + 1, n):
                corr[i, j] = corr[j, i] = self._pairwise_correlation(
                    self._tickers[i], self._tickers[j])
        self._cholesky = np.linalg.cholesky(corr)

    @staticmethod
    def _pairwise_correlation(t1: str, t2: str) -> float:
        if "TSLA" in (t1, t2):
            return TSLA_CORR
        tech, fin = CORRELATION_GROUPS["tech"], CORRELATION_GROUPS["finance"]
        if t1 in tech and t2 in tech:
            return INTRA_TECH_CORR
        if t1 in fin and t2 in fin:
            return INTRA_FINANCE_CORR
        return CROSS_GROUP_CORR
```

Cholesky rebuild cost is O(n³) on add/remove, with n ≤ ~30 (25-ticker watchlist cap plus a few held off-watchlist tickers): microseconds.

### 8.3 `SimulatorDataSource`

```python
class SimulatorDataSource(MarketDataSource):
    def __init__(self, price_cache: PriceCache, update_interval: float = 0.5,
                 event_probability: float = 0.001) -> None:
        self._cache = price_cache
        self._interval = update_interval
        self._event_prob = event_probability
        self._sim: GBMSimulator | None = None
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        self._sim = GBMSimulator(tickers=tickers, event_probability=self._event_prob)
        for t in tickers:                       # seed cache → SSE has data on first poll
            price = self._sim.get_price(t)
            if price is not None:
                self._cache.update(ticker=t, price=price)
        self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def add_ticker(self, ticker: str) -> None:
        if self._sim:
            self._sim.add_ticker(ticker)
            price = self._sim.get_price(ticker)
            # Write only if this is a genuinely new ticker for the cache, so that a
            # duplicate add does not overwrite previous_price with the current price.
            if price is not None and ticker not in self._cache:
                self._cache.update(ticker=ticker, price=price)

    async def remove_ticker(self, ticker: str) -> None:
        if self._sim:
            self._sim.remove_ticker(ticker)
        self._cache.remove(ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers() if self._sim else []

    async def _run_loop(self) -> None:
        while True:
            try:
                if self._sim:
                    for t, p in self._sim.step().items():
                        self._cache.update(ticker=t, price=p)
            except Exception:
                logger.exception("Simulator step failed")   # never let the loop die
            await asyncio.sleep(self._interval)
```

Note the small `[change]` in `add_ticker`: the `ticker not in self._cache` guard. Today a duplicate add re-writes the current price, which flattens that tick's `direction`. It is harmless, but `TickerTracker.ensure()` (§12) will call `add_ticker` for already-tracked tickers far more often than today, so the guard is worth adding.

**Concurrency:** `step()`, `add_ticker()` and `remove_ticker()` all run synchronously on the event loop with no `await` in between, so the simulator needs no lock.

---

## 9. Massive API Client — `massive_client.py` [change]

### 9.1 The SDK response model (why D1 is a bug)

`RESTClient.get_snapshot_all(market_type=STOCKS, tickers=[...])` calls `GET /v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT,...` and returns `list[TickerSnapshot]`. These are the relevant fields, taken from `massive/rest/models/snapshot.py` and `trades.py`:

```python
class TickerSnapshot:
    ticker: str | None
    last_trade: LastTrade | None       # from "lastTrade"
    min: MinuteSnapshot | None         # from "min"   (latest minute bar)
    day: Agg | None                    # from "day"   (today so far; zeroed after midnight ET)
    prev_day: Agg | None               # from "prevDay"
    todays_change_percent: float | None
    updated: int | None                # nanoseconds

class LastTrade:
    price: float | None                # "p"
    sip_timestamp: int | None          # "t"  ← NANOSECONDS
    participant_timestamp: int | None  # "y"  ← nanoseconds
    size: float | None                 # "s"
    # there is NO `timestamp` attribute

class Agg:            close: float | None   # "c"  (also open/high/low/volume/vwap/timestamp)
class MinuteSnapshot: close: float | None   # "c"
```

Raw response (abridged) and how it maps:

```json
{
  "status": "OK",
  "tickers": [
    {
      "ticker": "AAPL",
      "lastTrade": {"p": 190.53, "s": 100, "t": 1764374399812345678, "x": 4},
      "min":       {"c": 190.50, "o": 190.41, "t": 1764374340000},
      "day":       {"c": 190.50, "o": 188.90, "h": 191.10, "l": 188.40, "v": 41234567},
      "prevDay":   {"c": 189.12},
      "todaysChangePerc": 0.74,
      "updated": 1764374399812345678
    }
  ]
}
```

→ `cache.update("AAPL", 190.53, timestamp=1764374399.812345678)`

The current code does `snap.last_trade.timestamp / 1000`. On a real `LastTrade` that raises `AttributeError`, which the per-snapshot `except (AttributeError, TypeError)` catches, so every ticker is logged as "Skipping snapshot" and **nothing is cached**. Reproduced locally with `TickerSnapshot.from_dict(...)`. The unit tests pass only because `MagicMock` invents `.timestamp`. §17.3 replaces those mocks with real SDK models.

### 9.2 Price extraction

```python
def _ns_to_seconds(ns: int | None) -> float | None:
    return ns / 1e9 if ns else None


def extract_price(snap) -> tuple[float, float | None] | None:
    """Best available (price, unix_seconds) from a TickerSnapshot, or None.

    Order of preference:
      1. last_trade.price: the real last print (includes extended hours)
      2. min.close:        latest minute bar, if the plan lacks trade data
      3. day.close:        today's running close (0/absent between midnight ET and the open)
      4. prev_day.close:   yesterday's close; lets known symbols show a price on
                           weekends/holidays instead of '—'
    A non-positive or missing value at a level falls through to the next one.
    Returns None if no level has a usable price. The caller writes nothing, and the
    ticker shows '—' (PLAN §6 "Unknown tickers return no price at all").
    """
    ts = _ns_to_seconds(getattr(snap.last_trade, "sip_timestamp", None)) \
        or _ns_to_seconds(snap.updated)
    candidates = (
        getattr(snap.last_trade, "price", None),
        getattr(snap.min, "close", None),
        getattr(snap.day, "close", None),
        getattr(snap.prev_day, "close", None),
    )
    for price in candidates:
        if isinstance(price, (int, float)) and price > 0:
            return float(price), ts
    return None
```

`getattr(None, "price", None)` returns `None`, so missing sub-objects need no special-casing. If `ts` is `None`, the cache stamps `time.time()`.

### 9.3 Unknown tickers

Massive simply omits symbols it does not know from `tickers[]`. The client writes nothing for them, so `cache.get("ZZZZ")` stays `None`, and:

- the watchlist shows `—` (the frontend renders a missing ticker as `—`)
- a trade in it is rejected: "No price available for ZZZZ" (§14.1)
- it stays in the source's ticker list and is re-requested on every poll. That is harmless, because it shares the one batched request.

### 9.4 Implementation

```python
"""Massive (Polygon.io) REST poller."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.exceptions import AuthError, BadResponse
from massive.rest.models import SnapshotMarketType

from .cache import PriceCache
from .interface import MarketDataSource

logger = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 300.0


class MassiveDataSource(MarketDataSource):
    """Polls the multi-ticker snapshot endpoint: ONE request per cycle, regardless
    of ticker count. Free tier is 5 req/min, so the 15s default is 4 req/min."""

    def __init__(self, api_key: str, price_cache: PriceCache,
                 poll_interval: float = 15.0) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._client: RESTClient | None = None
        self._consecutive_failures = 0

    # --- lifecycle -------------------------------------------------------

    async def start(self, tickers: list[str]) -> None:
        self._client = RESTClient(api_key=self._api_key)
        self._tickers = [t.strip().upper() for t in dict.fromkeys(tickers)]
        await self._poll_once()                       # cache populated before serving
        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info("Massive poller started: %d tickers, %.1fs interval",
                    len(self._tickers), self._interval)

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._client = None

    # --- ticker set ------------------------------------------------------

    async def add_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        if ticker not in self._tickers:
            self._tickers.append(ticker)              # priced on next poll

    async def remove_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- polling ---------------------------------------------------------

    def _next_delay(self) -> float:
        """Normal interval; exponential backoff after consecutive failures."""
        if self._consecutive_failures == 0:
            return self._interval
        return min(self._interval * 2 ** self._consecutive_failures, MAX_BACKOFF_SECONDS)

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self._next_delay())
            await self._poll_once()

    async def _poll_once(self) -> None:
        if not self._tickers or not self._client:
            return
        requested = list(self._tickers)               # snapshot: list may change mid-fetch
        try:
            snapshots = await asyncio.to_thread(self._fetch_snapshots, requested)
        except AuthError as e:
            self._record_failure(f"authentication failed (check MASSIVE_API_KEY): {e}")
            return
        except BadResponse as e:                      # 403 plan lacks endpoint, 429 after retries, ...
            self._record_failure(f"bad response: {e}")
            return
        except Exception as e:                        # network, DNS, JSON
            self._record_failure(f"{type(e).__name__}: {e}")
            return

        # D2: drop anything removed while the request was in flight, so a removed
        # ticker (and its baseline) is never resurrected by a late write.
        active = set(self._tickers)
        written = 0
        for snap in snapshots:
            ticker = (snap.ticker or "").upper()
            if ticker not in active:
                continue
            extracted = extract_price(snap)
            if extracted is None:
                logger.debug("Massive: no usable price for %s", ticker)
                continue
            price, ts = extracted
            self._cache.update(ticker=ticker, price=price, timestamp=ts)
            written += 1

        if self._consecutive_failures:
            logger.info("Massive poll recovered after %d failure(s)", self._consecutive_failures)
        self._consecutive_failures = 0
        logger.debug("Massive poll: priced %d/%d tickers", written, len(requested))

    def _record_failure(self, reason: str) -> None:
        self._consecutive_failures += 1
        log = logger.error if self._consecutive_failures in (1, 5) else logger.debug
        log("Massive poll failed (%d in a row, next try in %.0fs): %s",
            self._consecutive_failures, self._next_delay(), reason)

    def _fetch_snapshots(self, tickers: list[str]) -> list:
        """Blocking SDK call; runs in a worker thread."""
        return self._client.get_snapshot_all(
            market_type=SnapshotMarketType.STOCKS,
            tickers=tickers,
        )
```

Notes:

- **Failure leaves prices in place.** The cache has no TTL, so during an outage the UI keeps showing the last prices (frozen, no flashes) and valuation keeps using them. That is the PLAN §7 "stale is not missing" rule.
- **Backoff sequence** at a 15s interval: 30, 60, 120, 240, then 300s cap. It resets on the first success. Logging is at ERROR on the 1st and 5th consecutive failure and DEBUG otherwise, so a bad key does not flood the log.
- **The SDK already retries** 429/5xx (urllib3 `Retry`, 3 attempts) inside a single call; the backoff above covers failures that outlast those retries.
- **`start()` never raises** on a failed first poll. The app must boot even with a bad key (the same principle PLAN §5 applies to the LLM key).
- **URL length:** 25 watchlist tickers plus a few held ones is under ~200 characters of query string, far below any limit. The PLAN §8 cap exists partly for this.
- **Plan coverage:** if the account's plan does not include snapshots, every poll fails with `BadResponse` (403). This surfaces as the logged error above and `—` prices in the UI. It is an account issue, not a code path to handle further.

---

## 10. Factory — `factory.py` [change: D8]

```python
import logging
import os

from .cache import PriceCache
from .interface import MarketDataSource
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)

DEFAULT_MASSIVE_POLL_INTERVAL = 15.0
MIN_MASSIVE_POLL_INTERVAL = 2.0


def _poll_interval_from_env() -> float:
    raw = os.environ.get("MASSIVE_POLL_INTERVAL", "").strip()
    if not raw:
        return DEFAULT_MASSIVE_POLL_INTERVAL
    try:
        return max(float(raw), MIN_MASSIVE_POLL_INTERVAL)
    except ValueError:
        logger.warning("Ignoring invalid MASSIVE_POLL_INTERVAL=%r", raw)
        return DEFAULT_MASSIVE_POLL_INTERVAL


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """MASSIVE_API_KEY set and non-empty → Massive; otherwise → simulator. Unstarted."""
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()
    if api_key:
        interval = _poll_interval_from_env()
        logger.info("Market data source: Massive API (poll every %.1fs)", interval)
        return MassiveDataSource(api_key=api_key, price_cache=price_cache,
                                 poll_interval=interval)
    logger.info("Market data source: GBM simulator")
    return SimulatorDataSource(price_cache=price_cache)
```

---

## 11. SSE Streaming — `stream.py` [change: D4]

### 11.1 Wire format (PLAN §6)

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 190.5, ...}, "GOOGL": {...}, ...}

data: {"AAPL": {...}, ...}

: keepalive

```

- The first frame is `retry: 1000` (browser reconnects after ~1s).
- Every data frame is a **full snapshot of every tracked ticker**, keyed by ticker, with no `event:` name, so the client listens on `message`.
- The stream is change-gated on `PriceCache.version`, which it checks every 500ms.
- It sends `: keepalive` after 15s with nothing sent.
- **Tracked, not just watched:** a held ticker that was removed from the watchlist is still in the snapshot. That is what lets the frontend value it live. The watchlist panel filters by its own watchlist; positions and the heatmap use the full snapshot.

### 11.2 Code

The only change from today is moving `APIRouter(...)` **inside** the factory, so each call returns an independent router (D4).

```python
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)


def create_stream_router(price_cache: PriceCache) -> APIRouter:
    router = APIRouter(prefix="/api/stream", tags=["streaming"])   # D4: per call

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        return StreamingResponse(
            _generate_events(price_cache, request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router


async def _generate_events(
    price_cache: PriceCache,
    request: Request,
    interval: float = 0.5,
    keepalive_interval: float = 15.0,
) -> AsyncGenerator[str, None]:
    yield "retry: 1000\n\n"
    last_version = -1
    last_sent = time.monotonic()
    try:
        while True:
            if await request.is_disconnected():
                break
            version = price_cache.version
            if version != last_version:
                last_version = version
                prices = price_cache.get_all()
                if prices:
                    payload = json.dumps({t: u.to_dict() for t, u in prices.items()})
                    last_sent = time.monotonic()
                    yield f"data: {payload}\n\n"
            elif time.monotonic() - last_sent >= keepalive_interval:
                last_sent = time.monotonic()
                yield ": keepalive\n\n"
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("SSE stream cancelled")
```

Payload size: about 330 bytes per ticker × 30 tickers ≈ 10 KB, twice a second, per client. That is fine on localhost and a single-user app.

### 11.3 Frontend consumption (reference)

```ts
const es = new EventSource("/api/stream/prices");
es.onmessage = (e) => {
  const snapshot: Record<string, PriceUpdate> = JSON.parse(e.data);
  priceStore.applySnapshot(snapshot);         // one object per message, not per ticker
};
// Connection dot: es.readyState → OPEN=green, CONNECTING=yellow, CLOSED=red
```

---

## 12. Tracked Ticker Set — `tracker.py` [new]

### 12.1 Rule (PLAN §6)

```
tracked = watchlist(user) ∪ { ticker | position(user, ticker).quantity > 0 }
```

The rule has to be enforced at every mutation that can change either side. Rather than scatter "should I call `remove_ticker`?" checks across routes, every such mutation ends by recomputing the desired set from the DB and calling **one** reconciliation method. It is idempotent and the cost is trivial (one SQL query, a set diff).

### 12.2 Code

```python
"""Keeps the active MarketDataSource's ticker set equal to the desired tracked set."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

from .interface import MarketDataSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TrackerDiff:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


class TickerTracker:
    """Single place that calls add_ticker/remove_ticker on the source.

    The market layer does not know about the DB: callers compute the desired set
    (watchlist ∪ open positions) and pass it in. Mutations are serialized with an
    asyncio.Lock so two concurrent requests can't interleave a diff.
    """

    def __init__(self, source: MarketDataSource) -> None:
        self._source = source
        self._lock = asyncio.Lock()

    async def ensure(self, ticker: str) -> bool:
        """Start tracking one ticker if not already tracked. Returns True if added.

        Used on the add path (watchlist add, trade on an unwatched ticker), where
        a full sync is unnecessary.
        """
        async with self._lock:
            if ticker in self._source.get_tickers():
                return False
            await self._source.add_ticker(ticker)
            logger.info("Tracking %s", ticker)
            return True

    async def sync(self, desired: Iterable[str]) -> TrackerDiff:
        """Make the source's set equal `desired`.

        Retained tickers are untouched, so they keep their cached price and session
        baseline (PLAN §8 reset). Removed tickers lose both (via remove_ticker →
        cache.remove).
        """
        target = {t.strip().upper() for t in desired}
        async with self._lock:
            current = set(self._source.get_tickers())
            removed = sorted(current - target)
            added = sorted(target - current)
            for t in removed:
                await self._source.remove_ticker(t)
            for t in added:
                await self._source.add_ticker(t)
        if added or removed:
            logger.info("Tracker sync: +%s -%s", added, removed)
        return TrackerDiff(added=added, removed=removed)
```

### 12.3 Desired-set query (DB layer, reference)

```python
def load_tracked_tickers(conn: sqlite3.Connection, user_id: str = "default") -> set[str]:
    rows = conn.execute(
        """
        SELECT ticker FROM watchlist WHERE user_id = ?
        UNION
        SELECT ticker FROM positions WHERE user_id = ? AND quantity > 0
        """,
        (user_id, user_id),
    ).fetchall()
    return {r[0] for r in rows}
```

(Position rows with quantity < 1e-9 are deleted on sell, per PLAN §7, so `quantity > 0` is exact.)

### 12.4 Call sites

| Event | DB change first | Then |
|---|---|---|
| Startup (lifespan) | `init_db()` (create + seed if needed) | `source.start(sorted(load_tracked_tickers(conn)))` |
| `POST /api/watchlist` | insert row (after cap check) | `await tracker.ensure(ticker)` |
| `DELETE /api/watchlist/{t}` | delete row | `await tracker.sync(load_tracked_tickers(conn))`: removes `t` **only if not held** |
| Trade (buy, any ticker) | auto-add to watchlist if missing, then upsert position | `await tracker.ensure(ticker)` (already done before pricing, see §14.1) |
| Trade (sell that closes position) | delete position row | `await tracker.sync(load_tracked_tickers(conn))`: untracks if not on watchlist |
| `POST /api/reset` | reset DB (PLAN §8 step 1) | `await tracker.sync(load_tracked_tickers(conn))` (steps 2-4) |
| LLM actions | same as the matching manual route | same |

Example: watchlist delete with an open position.

```python
@router.delete("/api/watchlist/{ticker}")
async def remove_from_watchlist(ticker: str, request: Request):
    ticker = ticker_or_400(ticker)
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM watchlist WHERE user_id='default' AND ticker=?", (ticker,))
        if cur.rowcount == 0:
            raise HTTPException(404, detail=f"{ticker} is not on your watchlist")
        desired = load_tracked_tickers(conn)
    await request.app.state.tracker.sync(desired)   # keeps it if held
    return {"ticker": ticker, "removed": True}
```

Reset reconciliation, worked through. Before the reset: watchlist = defaults − NFLX + PYPL, positions = {NVDA: 3, COIN: 2} (COIN not watched).

```
desired after DB reset  = {AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX}
current (source)        = {AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, PYPL, COIN}
removed = [COIN, PYPL]  → cache.remove: price + baseline gone
added   = [NFLX]        → simulator: seed price, fresh baseline; Massive: next poll
retained (9)            → price and session baseline untouched; sparklines continue
```

---

## 13. FastAPI Lifespan Integration [new]

Order matters: the **DB is initialized before the source starts** (PLAN §4/§7), because the initial ticker set comes from the seeded watchlist.

```python
# backend/app/main.py (market-data-relevant parts)
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import get_conn, init_db, load_tracked_tickers
from app.market import PriceCache, TickerTracker, create_market_data_source, create_stream_router


def create_app() -> FastAPI:
    price_cache = PriceCache()   # no I/O; exists before lifespan so the SSE router can bind it

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()                                            # 1. schema + seed
        with get_conn() as conn:
            initial = sorted(load_tracked_tickers(conn))     # 2. watchlist ∪ positions
        source = create_market_data_source(price_cache)
        await source.start(initial)                          # 3. producer running
        app.state.market_source = source
        app.state.tracker = TickerTracker(source)
        snapshot_task = asyncio.create_task(portfolio_snapshot_loop(app))  # 30s, §7
        try:
            yield
        finally:
            snapshot_task.cancel()
            await asyncio.gather(snapshot_task, return_exceptions=True)
            await source.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.price_cache = price_cache
    app.include_router(create_stream_router(price_cache))
    # ... other API routers, then static files mounted last ...
    return app


app = create_app()
```

Dependencies for route handlers:

```python
from fastapi import Request
from app.market import PriceCache, TickerTracker

def get_price_cache(request: Request) -> PriceCache:
    return request.app.state.price_cache

def get_tracker(request: Request) -> TickerTracker:
    return request.app.state.tracker
```

---

## 14. Consumers of the Cache [new]

These belong to the portfolio layer, but their contract with the market layer is defined here so both sides agree.

### 14.1 Trade fill price

```python
class NoPriceError(Exception):
    pass


async def get_fill_price(ticker: str, cache: PriceCache, tracker: TickerTracker) -> float:
    """Price at the moment of execution. Never 0, never invented by the trade path.

    A trade on an untracked ticker first starts tracking it. Under the simulator,
    add_ticker seeds the cache synchronously, so the price exists on the next line.
    Under Massive, it appears only after the next poll, so the trade is rejected
    with a message the user can act on.
    """
    price = cache.get_price(ticker)
    if price is None:
        await tracker.ensure(ticker)
        price = cache.get_price(ticker)
    if price is None or price <= 0:
        raise NoPriceError(
            f"No price available for {ticker} yet. "
            "If you just added it, wait a few seconds and try again."
        )
    return price
```

`NoPriceError` → HTTP 400 for manual trades, or `{"status": "rejected", "error": ...}` for LLM trades. If the trade is then rejected for another reason (cash, quantity) and the ticker is neither watched nor held, the caller runs `tracker.sync(load_tracked_tickers(conn))` to untrack it again. Successful buys auto-add the ticker to the watchlist (PLAN §6), so it stays tracked.

### 14.2 Shared valuation function (PLAN §7: one rule, three consumers)

```python
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class PositionValue:
    ticker: str
    quantity: float
    avg_cost: float
    current_price: float | None        # None → UI renders '—'
    market_value: float
    unrealized_pnl: float | None       # None for book-valued positions
    unrealized_pnl_percent: float | None
    session_change_percent: float | None
    valuation: Literal["live", "book"]


@dataclass(frozen=True)
class PortfolioValuation:
    cash_balance: float
    positions: list[PositionValue]
    total_value: float


def value_portfolio(cash: float, positions: list[dict], cache: PriceCache) -> PortfolioValuation:
    """position_value = quantity × (live price if known else avg_cost). Never drops a position."""
    out: list[PositionValue] = []
    for p in positions:
        update = cache.get(p["ticker"])
        qty, cost = p["quantity"], p["avg_cost"]
        if update is not None:
            mv = qty * update.price
            pnl = mv - qty * cost
            out.append(PositionValue(
                p["ticker"], qty, cost, update.price, mv, pnl,
                (pnl / (qty * cost) * 100) if cost else None,
                update.session_change_percent, "live"))
        else:
            out.append(PositionValue(
                p["ticker"], qty, cost, None, qty * cost, None, None, None, "book"))
    total = cash + sum(v.market_value for v in out)
    return PortfolioValuation(cash_balance=cash, positions=out, total_value=round(total, 2))
```

`/api/portfolio` and the 30-second snapshot task both call this function. The frontend mirrors it exactly, using the SSE snapshot in place of `cache`.

---

## 15. Error Handling & Edge Cases

| Situation | Behaviour |
|---|---|
| Invalid ticker (`"googl1"`, `""`, `123`) | `InvalidTickerError` → 400 / rejected action. Never reaches the source |
| Simulator: unknown symbol (`"ZZZZ"`) | Tracked with a random $50-$300 price, σ=0.25, μ=0.05 |
| Massive: unknown symbol | Tracked, never priced, shows `—`; trades rejected "No price available" |
| Massive: bad key / plan lacks snapshots | App boots; polls fail with logged error and backoff; prices `—`; trades rejected |
| Massive: outage after prices were seen | Last prices persist (no TTL); valuation uses them; UI looks frozen |
| Massive: outside market hours | `last_trade` still holds the last print, so prices are static. `prev_day.close` covers symbols with no trade today |
| Remove ticker during in-flight Massive poll | Late results filtered against current set (D2) |
| Remove watched ticker that is held | `sync()` keeps it tracked; SSE still includes it; positions stay live-valued |
| Close position in unwatched ticker | `sync()` untracks; price + baseline dropped |
| Re-add a previously removed ticker | Fresh session baseline (Session % restarts at 0.00%) |
| Reset | Retained tickers keep price/baseline; extras dropped; missing defaults added |
| Simulator step raises | Logged with traceback; loop continues next tick |
| SSE client disconnects | Generator exits on next `is_disconnected()` check (≤500ms) |
| Cache empty (e.g. Massive first poll failed) | SSE sends only `retry` + keepalives until the first price; client stays green (OPEN) |
| `add_ticker` before `start()` | Unsupported by contract (§5). Lifespan guarantees `start()` precedes any request |

---

## 16. Configuration

| Variable | Default | Effect |
|---|---|---|
| `MASSIVE_API_KEY` | empty | Non-empty → Massive source; empty/absent → simulator |
| `MASSIVE_POLL_INTERVAL` | `15` | Seconds between Massive polls; floor 2. Free tier needs ≥ 12 (5 req/min). Ignored by the simulator |

Code-level constants (not env): simulator tick 0.5s, event probability 0.001, SSE poll 0.5s, SSE keepalive 15s, Massive backoff cap 300s.

`.env.example` addition:

```bash
# Optional: seconds between Massive polls (free tier: keep >= 12). Default 15.
MASSIVE_POLL_INTERVAL=
```

---

## 17. Testing

Existing suite: 91 tests in `backend/tests/market/`. Additions and changes are listed below.

### 17.1 Ticker normalization (`test_tickers.py`, new)

```python
import pytest
from app.market import InvalidTickerError, normalize_ticker

@pytest.mark.parametrize("raw,expected", [
    ("aapl", "AAPL"), ("  msft ", "MSFT"), ("brk.b", "BRK.B"), ("V", "V"),
])
def test_normalizes(raw, expected):
    assert normalize_ticker(raw) == expected

@pytest.mark.parametrize("raw", ["", "   ", "GOOGLE", "AB1", "A-B", "ÄAPL", None, 42])
def test_rejects(raw):
    with pytest.raises(InvalidTickerError):
        normalize_ticker(raw)
```

### 17.2 Interface conformance (both sources, new)

```python
import pytest
from unittest.mock import MagicMock
from app.market import PriceCache
from app.market.simulator import SimulatorDataSource
from app.market.massive_client import MassiveDataSource

def _sim(cache):
    return SimulatorDataSource(cache, update_interval=60)

def _massive(cache):
    src = MassiveDataSource("test-key", cache, poll_interval=60)
    src._fetch_snapshots = MagicMock(return_value=[])
    return src

@pytest.fixture(params=[_sim, _massive], ids=["simulator", "massive"])
async def source(request, monkeypatch):
    monkeypatch.setattr("app.market.massive_client.RESTClient", MagicMock())
    cache = PriceCache()
    src = request.param(cache)
    await src.start(["AAPL", "MSFT"])
    yield src, cache
    await src.stop()

async def test_add_is_idempotent(source):
    src, _ = source
    await src.add_ticker("TSLA"); await src.add_ticker("TSLA")
    assert src.get_tickers().count("TSLA") == 1

async def test_remove_drops_cache_entry_and_baseline(source):
    src, cache = source
    cache.update("AAPL", 100.0)
    await src.remove_ticker("AAPL")
    assert "AAPL" not in src.get_tickers() and cache.get("AAPL") is None
    cache.update("AAPL", 120.0)
    assert cache.get("AAPL").session_baseline == 120.0

async def test_stop_is_idempotent(source):
    src, _ = source
    await src.stop(); await src.stop()
```

### 17.3 Massive with real SDK models (replaces `MagicMock` snapshots, catches D1)

```python
from massive.rest.models import TickerSnapshot
from app.market.massive_client import extract_price

def snap(ticker, **parts):
    return TickerSnapshot.from_dict({"ticker": ticker, **parts})

def test_uses_last_trade_with_nanosecond_timestamp():
    s = snap("AAPL", lastTrade={"p": 190.53, "t": 1_764_374_399_812_345_678})
    price, ts = extract_price(s)
    assert price == 190.53
    assert ts == pytest.approx(1_764_374_399.812345678)

def test_falls_back_to_prev_day_close_when_no_trade_data():
    s = snap("AAPL", day={"c": 0}, prevDay={"c": 189.12})
    assert extract_price(s)[0] == 189.12

def test_returns_none_when_no_price_anywhere():
    assert extract_price(snap("ZZZZ")) is None

async def test_poll_writes_real_snapshot_to_cache():
    cache = PriceCache()
    src = MassiveDataSource("k", cache)
    src._client = MagicMock()
    src._tickers = ["AAPL"]
    src._fetch_snapshots = lambda tickers: [snap("AAPL", lastTrade={"p": 190.5, "t": 1})]
    await src._poll_once()
    assert cache.get_price("AAPL") == 190.5     # fails on current code (D1)

async def test_inflight_removal_not_resurrected():
    cache = PriceCache()
    src = MassiveDataSource("k", cache)
    src._client = MagicMock()
    src._tickers = ["AAPL", "MSFT"]
    def fetch(tickers):
        src._tickers = ["MSFT"]                  # simulate remove_ticker mid-request
        return [snap("AAPL", lastTrade={"p": 1.0}), snap("MSFT", lastTrade={"p": 2.0})]
    src._fetch_snapshots = fetch
    await src._poll_once()
    assert cache.get("AAPL") is None and cache.get_price("MSFT") == 2.0

async def test_backoff_grows_and_resets():
    src = MassiveDataSource("k", PriceCache(), poll_interval=15)
    src._client = MagicMock(); src._tickers = ["AAPL"]
    src._fetch_snapshots = MagicMock(side_effect=RuntimeError("boom"))
    await src._poll_once(); await src._poll_once()
    assert src._next_delay() == 60
    src._fetch_snapshots = MagicMock(return_value=[])
    await src._poll_once()
    assert src._next_delay() == 15
```

### 17.4 Tracker and reset reconciliation (`test_tracker.py`, new; PLAN §12 "Reset")

```python
async def test_sync_keeps_retained_baselines_and_drops_extras():
    cache = PriceCache()
    src = SimulatorDataSource(cache, update_interval=60)
    await src.start(["AAPL", "PYPL"])
    tracker = TickerTracker(src)
    cache.update("AAPL", 200.0)                                  # move off seed
    baseline_before = cache.get("AAPL").session_baseline

    diff = await tracker.sync({"AAPL", "NFLX"})

    assert diff.removed == ["PYPL"] and diff.added == ["NFLX"]
    assert cache.get("PYPL") is None
    assert cache.get("AAPL").session_baseline == baseline_before
    assert cache.get_price("NFLX") == 600.0                      # seeded immediately
    await src.stop()

async def test_sync_is_idempotent():
    ...  # second identical sync → TrackerDiff([], [])

async def test_held_ticker_survives_watchlist_removal(db_conn, app_state):
    ...  # API-level: buy NVDA, DELETE /api/watchlist/NVDA → still in source + SSE snapshot
```

### 17.5 Other additions

- **Simulator, many tickers:** start with all 10 defaults plus 20 unknown symbols; assert Cholesky succeeds and 100 steps produce only positive prices.
- **SSE router factory:** `create_stream_router(cache)` twice → each router has exactly one `/api/stream/prices` route (D4).
- **SSE through HTTP:** `httpx.AsyncClient(transport=ASGITransport(app))`, read the first two frames, and assert `retry: 1000` followed by a `data:` frame whose JSON is keyed by ticker.
- **Startup ordering:** with a fresh temp DB, after lifespan startup `source.get_tickers()` equals the 10 seeded watchlist tickers.

---

## 18. Implementation Checklist

In order. Each step leaves the suite green.

1. **D1** Add `extract_price()` to `massive_client.py`. Use it in `_poll_once`. Replace `MagicMock` snapshots in `test_massive.py` with `TickerSnapshot.from_dict(...)` (§17.3).
2. **D2/D3** In `_poll_once`: snapshot `requested`, filter against the current set, `_next_delay()` backoff, typed exception handling; `_fetch_snapshots(tickers)` takes its list as an argument.
3. **D8** `MASSIVE_POLL_INTERVAL` in `factory.py`; add it to `.env.example`.
4. **D4** Move `APIRouter(...)` inside `create_stream_router`.
5. **D5** Add `tickers.py` and its tests; export it from `__init__.py`.
6. Add the `ticker not in self._cache` guard to `SimulatorDataSource.add_ticker` (§8.3).
7. **D6** Add `tracker.py` and its tests; export it.
8. Add the conformance tests (§17.2) and the many-ticker simulator test.
9. **D7** (with the API/DB agent): lifespan wiring (§13), `load_tracked_tickers`, `get_fill_price`, `value_portfolio`, and `tracker` calls at every call site in §12.4.
10. Update `MARKET_DATA_SUMMARY.md` and `backend/CLAUDE.md`: Massive fix, new public names, tracker usage.
