# Review: PLAN.md

## Findings

1. **High — The Massive polling interval may exceed the stated free-tier limit.**  
   §6 says the poller requests the union of watched and held tickers every 15 seconds, while also citing a five-calls-per-minute free tier. If the provider requires one request per ticker, polling ten default tickers would make about 40 calls per minute. Specify whether the API request batches symbols, and define a rate-limited polling strategy for both batched and per-ticker endpoints.

2. **High — Database initialization does not define what happens with an existing partial or outdated database.**  
   §4 and §7 describe creating tables and seeding when the database is missing, empty, or has missing tables, but also say there is no migration step. An existing database with some tables missing or an older schema can fall into an undefined state. Define supported startup behavior for partial databases and schema changes, including whether startup fails with a clear message or applies migrations.

3. **High — A missing Massive price can make a held position disappear from portfolio valuation.**  
   §6 says unknown Massive tickers have no price and are excluded from portfolio totals; §7 rejects trades when no cached price exists; §10 also excludes tickers without prices. But a previously valid holding can later have no price because the provider is stale or unavailable. Specify how the portfolio total and P&L should handle that case, and how the UI distinguishes an unavailable quote from a zero-valued position.

4. **Medium — Portfolio values can disagree between the API, snapshots, and the live UI.**  
   §8 says `/api/portfolio` returns total value, while §10 says the frontend recomputes live value from SSE and omits holdings without a live price. §7 snapshots are recorded every 30 seconds and after trades, but does not define how missing prices are valued or whether the snapshot calculation matches the API’s rules. Define one valuation rule and use it consistently across API responses, snapshots, and the client.

5. **Medium — Concurrent trades need a consistency rule.**  
   §7 defines cash and position validation, and §9 allows multiple actions in a chat response, but the plan does not say whether validation and updates run in a single database transaction or how concurrent requests are serialized. Two simultaneous buys could both pass the cash check before either deducts cash. Specify transaction boundaries and action ordering, including behavior when a chat response contains multiple trades.

6. **Medium — Chat persistence behavior on provider or processing errors is unclear.**  
   §9 describes storing messages after executing actions, but does not define what is saved when the provider fails, returns invalid structured output, or action processing raises an error. Specify whether the user’s message is retained, what assistant response is stored, and whether partially completed actions remain recorded.

7. **Low — Startup and reset can leave price-cache state inconsistent with database state.**  
   §7 says reset restores the seeded watchlist and clears positions; §6 says tracked tickers are derived from the watchlist and positions, and that cache removal resets the session baseline. Specify how `/api/reset` synchronizes the in-memory tracked set and cache with the reset database, and whether prices and baselines are cleared or retained.

## Overall

The plan gives useful implementation detail for the frontend, API shapes, trade validation, and SSE behavior. The main gaps are around external API request budgeting, recovery from database and quote failures, and consistency when multiple operations happen concurrently.