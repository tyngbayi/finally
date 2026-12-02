# Market Data Code Review

Scope: the market data subsystem in `backend/app/market/` (`interface`, `models`, `cache`, `simulator`, `massive_client`, `stream`, `factory`, `seed_prices`). It is the only part of the platform built so far, per `CLAUDE.md`. I also read `tests/market/test_stream.py` and `tests/market/test_massive.py`.

Not covered:
- I did not read the other test files or `market_data_demo.py` in detail.
- I did not run the test suite or ruff. `uv` is not installed in the review environment, so the claims about tests below come from reading them, not running them.

## Summary

The subsystem is small and clearly structured, and it largely matches PLAN.md §6. The abstract interface, shared cache, version-gated SSE, session baselines and keepalive are all in place, and the code is readable. The recent Massive fixes (the literal `"stocks"` market type, real vendor dataclasses in tests) are good.

The problems that matter are at the edges, where the spec's guarantees depend on the market layer:
- bad prices can reach the cache;
- removed tickers are not communicated to clients;
- `remove_ticker` races with an in-flight Massive poll.

| # | Severity | Area | Issue |
|---|----------|------|-------|
| 1 | High | cache | Prices are rounded to 2 dp and never validated, so sub-$1 prices become 0 and NaN/≤0 prices are accepted |
| 2 | High | massive | `remove_ticker` races with an in-flight poll and resurrects the ticker in the cache |
| 3 | High | stream/cache | Ticker removal is never signalled to SSE clients |
| 4 | Medium | stream | `create_stream_router` mutates a module-level router, so a second call registers a duplicate route |
| 5 | Medium | massive | `_tickers` is shared between the event loop and the worker thread without a copy |
| 6 | Medium | simulator | Tickers are not normalized, unlike Massive; a failed Cholesky rebuild would freeze all prices |
| 7 | Medium | massive | The first poll blocks startup, and there is no backoff or error classification |
| 8 | Medium | factory | The poll interval is not configurable, although PLAN.md says it is |
| 9 | Low | simulator | Default volatility per tick is so small that prices look nearly static |
| 10 | Low | various | Smaller correctness and hygiene items (see below) |

## High severity

### 1. Cache accepts invalid prices and rounds away precision
`backend/app/market/cache.py:35-40`

`update()` stores `round(price, 2)` and applies no validation.
- **Sub-dollar prices.** Under Massive, a stock trading at `0.004` is stored as `0.0`. The baseline is also `0.0`. PLAN.md §7 says a trade is never filled at 0 and a missing price must be rejected. A cached `0.0` is a "known" price, so `get_price()` returns `0.0` and the trade layer will fill at 0 unless it adds its own check.
- **Non-finite or non-positive input.** NaN, inf, zero and negative prices are accepted. NaN also makes `json.dumps` in `stream.py:88` emit `NaN`, which is invalid JSON. `EventSource` clients then fail to parse every snapshot until the bad price is replaced.

Suggested fix:
- Reject non-finite and `<= 0` prices in `update()` (log and return the existing value, or raise).
- Round only for display, or use 4 dp. The simulator already rounds in `step()`.
- Add tests for each case.

### 2. Massive: `remove_ticker` races with an in-flight poll
`backend/app/market/massive_client.py:95-99, 112-137`

`_poll_once` awaits `asyncio.to_thread(...)` and then writes every returned snapshot to the cache. If `remove_ticker("X")` runs during that await, it removes `X` from `_tickers` and the cache. The poll then completes and calls `cache.update("X", ...)`, which re-creates the cache entry and a new baseline.
- The removed ticker streams to clients and stays priceable.
- It also has a stale baseline. The cache is never cleaned up for it, because the source no longer tracks it.

The same code also writes any ticker the API returns, whether or not it was requested.

Suggested fix: after the fetch, filter snapshots to `set(self._tickers)` as it stands at write time. No lock is needed, since this runs on the event loop. The simulator is not affected: `step()` is synchronous, so no await sits between the step and the cache write.

### 3. Removals never reach SSE clients
`backend/app/market/cache.py:63-71`, `backend/app/market/stream.py:81-90`

- `PriceCache.remove()` does not bump `_version`.
- The stream skips emission when `prices` is empty (`if prices:`).

Consequences:
- Under Massive (updates about every 15s), a removed ticker stays in the client's last snapshot for up to 15s, until some other ticker changes.
- If the last tracked ticker is removed, an empty snapshot is never sent, and the client keeps showing it indefinitely.
- The client has no way to tell "ticker removed" from "ticker unchanged" unless it replaces its state with each full snapshot. PLAN.md §10 does not say whether it should.

Suggested fix:
- Bump the version in `remove()`.
- Emit `data: {}` for an empty cache.
- Document that the snapshot is authoritative and clients should drop absent tickers. The same applies to `reset`.

## Medium severity

### 4. `create_stream_router` reuses a module-level `router`
`backend/app/market/stream.py:18, 21-49`

`router = APIRouter(...)` is created at import time, and the factory adds `@router.get("/prices")` to it on every call. A second call, for example from a test app fixture or an app reload, registers a duplicate route on the same router. The first registered route wins, so it keeps serving from the first cache. That makes the "no globals" claim in the docstring false.

Fix: construct the `APIRouter` inside the factory.

### 5. Massive: `_tickers` is shared with the worker thread
`backend/app/market/massive_client.py:146-149`

`_fetch_snapshots` runs in a thread and passes `self._tickers` itself to the client. Meanwhile `add_ticker` does `.append` on the event loop. Passing a snapshot copy, `list(self._tickers)`, makes this race-free.

Related:
- The 25-ticker watchlist cap is soft. Auto-added holdings can exceed it, so the snapshot request URL can still grow.
- No test exercises the real `get_snapshot_all` signature or how it serializes the `tickers` list. The tests only assert on a `MagicMock` call. This is an integration risk that cannot be seen from the unit tests.

### 6. Simulator: normalization and failure atomicity
`backend/app/market/simulator.py:120-125, 146-152, 154-172`

- **Normalization.** `MassiveDataSource` upper-cases and strips tickers, but `SimulatorDataSource` does not. If a caller passes `"aapl"`, the simulator treats it as an unknown ticker with a random price and default params. PLAN.md §6 puts normalization at the input boundary, but the two implementations should behave the same under the shared interface. Normalize in both, or document the precondition.
- **Failed rebuild.** `add_ticker` appends the ticker and then calls `_rebuild_cholesky()`. If the rebuild raised (the matrix is positive definite today, but this is not asserted), `_cholesky` would keep the old size. Every `step()` would then raise `IndexError` or a shape error, which `_run_loop` catches and logs every 500ms. All prices would freeze. Build the new state first and commit it only on success, or add a test that asserts positive-definiteness for mixed groups plus many unknown tickers.
- **Shared params.** `TICKER_PARAMS.get(ticker, dict(DEFAULT_PARAMS))` returns the shared module-level dict for known tickers. This is harmless unless something mutates it. Copy it.
- **Global RNG.** `np.random` and `random` use global state, so simulation tests cannot be made deterministic without patching. Injecting a `numpy.random.Generator` and a `random.Random` would help.

### 7. Massive: startup blocking and error handling
`backend/app/market/massive_client.py:64-76, 139-142`

- `start()` awaits the first poll. A slow or hung network call delays FastAPI lifespan startup. PLAN.md §5 says a missing or bad key must never prevent startup. A bad key is caught, but a network timeout is not bounded. Put a timeout on the first poll, or run it as a task.
- All failures are logged with `logger.error("... %s", e)`, with no traceback. A 401 repeats forever every 15s. A 429 is retried at the same cadence. There is no backoff and no distinction between auth, rate-limit and transient errors.
- A new ticker waits up to a full interval for its first price (15s on the free tier). The UI shows `—` until then. This is acceptable but should be documented, since the rate limit rules out an immediate poll.

### 8. Poll interval is not configurable
`backend/app/market/factory.py:28`

PLAN.md §6 says Massive polling is on a configurable interval, with 2-15s for paid tiers. The factory hard-codes the 15s default and reads no env var. Add something like `MASSIVE_POLL_INTERVAL`, with validation.

## Low severity and observations

### 9. Simulator volatility is very low per tick
`backend/app/market/simulator.py:41-48`

The 500ms `dt` of about 8.5e-8 of a trading year gives AAPL a per-tick sigma of about 0.0064%, about 1.2 cents on $190. Over a 10-minute demo the standard deviation is about 0.2%. Prices round to cents, so many ticks are flat. The random events (about one per 50s across ten tickers) supply nearly all the visible motion. This is statistically correct GBM, but the demo may look dull. Consider a time-scaling factor so a demo "day" passes in minutes. The docstring's "sub-cent moves" is also slightly off for higher-priced tickers.

### 10. Smaller items
- `cache.py:32`: `timestamp or time.time()` treats a timestamp of `0` as missing. Use `is None`.
- `cache.py:76`: `version` is read without the lock. This is fine under CPython, but the file claims thread-safety.
- `cache.py:35`: the baseline is rounded to 2 dp (see #1).
- `stream.py:96-97`: `except asyncio.CancelledError` swallows the cancellation. Re-raise it, or just rely on `finally` for logging.
- `stream.py:87-90`: each client re-serializes the full snapshot every time. The payload could be cached per version when several clients are connected.
- `stream.py:44`: `Connection: keep-alive` is a hop-by-hop header and is unnecessary.
- `simulator.py:232-240`: after `stop()`, `_sim` is retained, so a later `add_ticker` still writes to the cache. That contradicts the interface docstring ("After stop(), the source will not write to the cache again").
- `simulator.py:219-230`: calling `start()` twice creates two loop tasks. The interface calls it undefined, but a guard is cheap.
- `factory.py` and `massive_client.py:8`: `massive` is imported unconditionally even when the simulator is selected. A lazy import would let simulator-only environments start without the dependency.
- `interface.py`: `remove_ticker` is documented as also clearing the cache, and both implementations do that. The abstract class could enforce this with a template method.
- `models.py`: the `if not self.session_baseline` checks conflate `None` and `0.0`. That is fine after fix #1, but be explicit.

## Tests

- `test_stream.py` drives the generator directly with a fake request. That is good, and it is deterministic and fast. The router factory, the response headers and the real `StreamingResponse` path are not covered, and neither is the duplicate-router problem (#4).
- `test_massive.py` uses the real vendor dataclasses, which is the right choice after the earlier missing-field bug. Gaps:
  - no remove-during-poll test (#2);
  - no test on the `tickers` argument passed to the client;
  - no test of the logging or backoff behaviour.
- Missing across the suite:
  - NaN, zero, negative and sub-dollar prices in the cache (#1);
  - removal visibility in the SSE stream (#3);
  - simulator normalization (#6).
- Run `uv run --extra dev pytest --cov=app` and `ruff check` before merging any fixes. I could not run them here.

## Recommended order of work

1. Validate prices in `PriceCache.update` and stop rounding to 2 dp (#1).
2. Filter Massive snapshots to currently tracked tickers, and copy the ticker list for the thread (#2, #5).
3. Bump the version on `remove()` and emit empty snapshots (#3).
4. Build the router inside the factory (#4).
5. Normalize tickers in the simulator, and make the Cholesky rebuild atomic (#6).
6. Add a poll-interval env var, a startup timeout and error backoff (#7, #8).
7. Everything else, as time allows.
