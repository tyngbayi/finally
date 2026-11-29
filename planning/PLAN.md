# FinAlly — AI Trading Workstation

## Project Specification

## 1. Vision

FinAlly (Finance Ally) is a visually stunning AI-powered trading workstation that streams live market data, lets users trade a simulated portfolio, and integrates an LLM chat assistant that can analyze positions and execute trades on the user's behalf. It looks and feels like a modern Bloomberg terminal with an AI copilot.

This is the capstone project for an agentic AI coding course. It is built entirely by Coding Agents demonstrating how orchestrated AI agents can produce a production-quality full-stack application. Agents interact through files in `planning/`.

## 2. User Experience

### First Launch

The user runs a single Docker command (or a provided start script). A browser opens to `http://localhost:8000`. No login, no signup. They immediately see:

- A watchlist of 10 default tickers with live-updating prices in a grid
- $10,000 in virtual cash
- A dark, data-rich trading terminal aesthetic
- An AI chat panel ready to assist

### What the User Can Do

- **Watch prices stream** — prices flash green (uptick) or red (downtick) with subtle CSS animations that fade
- **View sparkline mini-charts** — price action beside each ticker in the watchlist, accumulated on the frontend from the SSE stream since page load (sparklines fill in progressively)
- **Click a ticker** to see a larger detailed chart in the main chart area
- **Buy and sell shares** — market orders only, instant fill at current price, no fees, no confirmation dialog
- **Monitor their portfolio** — a heatmap (treemap) showing positions sized by weight and colored by P&L, plus a P&L chart tracking total portfolio value over time
- **View a positions table** — ticker, quantity, average cost, current price, unrealized P&L, % change
- **Chat with the AI assistant** — ask about their portfolio, get analysis, and have the AI execute trades and manage the watchlist through natural language
- **Manage the watchlist** — add/remove tickers manually or via the AI chat

### Visual Design

- **Dark theme**: backgrounds around `#0d1117` or `#1a1a2e`, muted gray borders, no pure black
- **Price flash animations**: brief green/red background highlight on price change, fading over ~500ms via CSS transitions
- **Connection status indicator**: a small colored dot (green = connected, yellow = reconnecting, red = disconnected) visible in the header
- **Professional, data-dense layout**: inspired by Bloomberg/trading terminals — every pixel earns its place
- **Responsive but desktop-first**: optimized for wide screens, functional on tablet

### Color Scheme
- Accent Yellow: `#ecad0a`
- Blue Primary: `#209dd7`
- Purple Secondary: `#753991` (submit buttons)

## 3. Architecture Overview

### Single Container, Single Port

```
┌─────────────────────────────────────────────────┐
│  Docker Container (port 8000)                   │
│                                                 │
│  FastAPI (Python/uv)                            │
│  ├── /api/*          REST endpoints             │
│  ├── /api/stream/*   SSE streaming              │
│  └── /*              Static file serving         │
│                      (Next.js export)            │
│                                                 │
│  SQLite database (volume-mounted)               │
│  Background task: market data polling/sim        │
└─────────────────────────────────────────────────┘
```

- **Frontend**: Next.js with TypeScript, built as a static export (`output: 'export'`), served by FastAPI as static files
- **Backend**: FastAPI (Python), managed as a `uv` project
- **Database**: SQLite, single file at `db/finally.db`, volume-mounted for persistence
- **Real-time data**: Server-Sent Events (SSE) — simpler than WebSockets, one-way server→client push, works everywhere
- **AI integration**: LiteLLM → OpenRouter (Cerebras for fast inference), with structured outputs for trade execution
- **Market data**: Environment-variable driven — simulator by default, real data via Massive API if key provided

### Why These Choices

| Decision | Rationale |
|---|---|
| SSE over WebSockets | One-way push is all we need; simpler, no bidirectional complexity, universal browser support |
| Static Next.js export | Single origin, no CORS issues, one port, one container, simple deployment |
| SQLite over Postgres | No auth = no multi-user = no need for a database server; self-contained, zero config |
| Single Docker container | Students run one command; no docker-compose for production, no service orchestration |
| uv for Python | Fast, modern Python project management; reproducible lockfile; what students should learn |
| Market orders only | Eliminates order book, limit order logic, partial fills — dramatically simpler portfolio math |

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── db/                   # Schema definitions, seed data, migration logic
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   └── ...                   # Additional agent reference docs
├── scripts/
│   ├── start_mac.sh          # Launch Docker container (macOS/Linux)
│   ├── stop_mac.sh           # Stop Docker container (macOS/Linux)
│   ├── start_windows.ps1     # Launch Docker container (Windows PowerShell)
│   └── stop_windows.ps1      # Stop Docker container (Windows PowerShell)
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── db/                       # Bind-mounted into the container (SQLite file lives here at runtime)
│   └── .gitkeep              # Directory exists in repo; finally.db is gitignored
├── Dockerfile                # Multi-stage build (Node → Python)
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

There is no root `docker-compose.yml`. The `scripts/` start/stop scripts are the only supported way to launch the app; `test/docker-compose.test.yml` exists solely to add a Playwright container for E2E runs.

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/db/`** contains schema SQL definitions and seed logic. The database is initialized in the FastAPI `lifespan` startup handler — creating tables and seeding default data if the SQLite file doesn't exist or is empty — **before** the market data task starts, since that task needs the seeded watchlist to know which tickers to track. There is no first-request initialization path.
- **`db/`** at the top level is bind-mounted to `/app/db` in the container. The SQLite file (`db/finally.db`) is created here by the backend, is visible on the host for inspection with `sqlite3`, and persists across container restarts. Deleting it resets the app to a fresh seeded state.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (e.g., `docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.
- **`scripts/`** contains start/stop scripts that wrap Docker commands.

---

## 5. Environment Variables

```bash
# Required: OpenRouter API key for LLM chat functionality
OPENROUTER_API_KEY=OPENROUTER_API_KEY

# Optional: Massive (Polygon.io) API key for real market data
# If not set, the built-in market simulator is used (recommended for most users)
MASSIVE_API_KEY=

# Optional: Set to "true" for deterministic mock LLM responses (testing)
LLM_MOCK=true
```

### Behavior

- If `MASSIVE_API_KEY` is set and non-empty → backend uses Massive REST API for market data
- If `MASSIVE_API_KEY` is absent or empty → backend uses the built-in market simulator
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses and never calls OpenRouter
- The backend reads `.env` from the project root (mounted into the container or read via docker `--env-file`)

### Current Development Track

Development targets the **simulator + mock LLM** configuration: `MASSIVE_API_KEY` empty and `LLM_MOCK=true`. `OPENROUTER_API_KEY` is present in `.env` so live LLM calls can be enabled by flipping `LLM_MOCK=false`, but the default path — and the one all tests and demos must work under — is fully offline and deterministic.

`OPENROUTER_API_KEY` is only required when `LLM_MOCK=false`. A missing or invalid key must **never** prevent startup: the app boots normally, market data streams, trading works, and only `/api/chat` returns a clear error explaining that no key is configured.

---

## 6. Market Data

### Two Implementations, One Interface

Both the simulator and the Massive client implement the same abstract interface. The backend selects which to use based on the environment variable. All downstream code (SSE streaming, price cache, frontend) is agnostic to the source.

### Simulator (Default)

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Updates at ~500ms intervals
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.)
- Runs as an in-process background task — no external dependencies
- **Unknown tickers are supported by design**: a ticker with no entry in `SEED_PRICES` is assigned a random starting price between $50 and $300 and default GBM params (sigma 0.25, mu 0.05). This is intended behavior — it lets the user and the AI add arbitrary symbols and have them behave plausibly. Tickers are normalized on input (trimmed, uppercased) and must match `^[A-Z.]{1,5}$`; anything else is rejected with 400.

### Massive API (Optional)

- REST API polling (not WebSocket) — simpler, works on all tiers
- Polls for the union of all watched tickers on a configurable interval
- Free tier (5 calls/min): poll every 15 seconds
- Paid tiers: poll every 2-15 seconds depending on tier
- Parses REST response into the same format as the simulator
- **Unknown tickers return no price at all** (unlike the simulator, which invents one). Such a ticker stays on the watchlist showing `—` for its price. If it is also held, the position is valued at book cost rather than dropped from the portfolio total — see "Portfolio Valuation" in §7.
- **Outside market hours** (overnight, weekends, holidays) prices are stale or absent, so the UI will appear frozen — no flashes, flat sparklines. This is expected. The simulator is the default precisely because it always produces motion, and is the configuration used for development, demos, and tests.

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- The cache holds the latest price, previous price, and timestamp for each ticker
- SSE streams read from this cache and push updates to connected clients
- This architecture supports future multi-user scenarios without changes to the data layer

### Tracked Ticker Set

The set of tracked tickers is the **union of the watchlist and all tickers with a non-zero position**. This matters because removing a ticker from the watchlist stops tracking it, which would otherwise leave an open position with no price — breaking its valuation and the portfolio total.

- Removing a watchlist ticker only calls `remove_ticker()` if the position is zero; otherwise the ticker stays tracked but stops being displayed in the watchlist panel
- Trading a ticker that isn't on the watchlist is allowed and **auto-adds it to the watchlist**, so every holding is always visible
- Closing a position for a ticker no longer on the watchlist untracks it

### Session Baseline and Change %

`PriceUpdate.change_percent` is tick-over-tick (vs. the price ~500ms earlier), which is ±0.05% noise — it is **not** a daily move and must not be labelled as one.

For the "change %" column in the watchlist and positions table, `PriceCache` records each ticker's **first observed price as its session baseline** and exposes `session_baseline`, `session_change`, and `session_change_percent` on every `PriceUpdate`. Removing a ticker from the cache drops its baseline, so re-adding it starts a fresh session rather than measuring against a stale one. The baseline also resets when the process restarts.

The UI should label this "Change" or "Session %" — not "Daily %" — because it measures movement since the server started, not since the market open.

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- Each message is a **full snapshot of every tracked ticker as a single JSON object keyed by ticker** — not one event per ticker:

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 190.50, "previous_price": 190.42, "timestamp": 1764374400.0, "change": 0.08, "change_percent": 0.042, "direction": "up", "session_baseline": 190.00, "session_change": 0.50, "session_change_percent": 0.2632}, "GOOGL": {...}}
```

- No event name is used, so the client listens on the default `message` event
- A `retry: 1000` directive is sent first, so the browser auto-reconnects after ~1s on drop
- The stream is **change-gated**: the generator polls every 500ms but only emits when the price cache version has changed. In simulator mode that is ~every 500ms; in Massive mode it may be every 15s.
- A `: keepalive` comment is emitted every ~15s when no price change has occurred, so idle proxies don't drop the connection and the client's connection indicator stays accurate
- Client handles reconnection automatically (EventSource has built-in retry)

---

## 7. Database

### SQLite with Startup Initialization

The backend checks for the SQLite database in the FastAPI `lifespan` startup handler. If the file doesn't exist or tables are missing, it creates the schema and seeds default data. This happens **before** the market data background task starts, because that task reads the watchlist to decide which tickers to track. This means:

- No separate migration step
- No manual database setup
- A fresh `db/` directory starts with a clean, seeded database automatically
- Exactly one initialization path — there is no lazy first-request check to keep in sync

### Schema

All tables include a `user_id` column defaulting to `"default"`. This is hardcoded for now (single-user) but enables future multi-user support without schema migration.

**user_profile** — User state (cash balance)
- `id` TEXT PRIMARY KEY (default: `"default"`)
- `cash_balance` REAL (default: `10000.0`)

**watchlist** — Tickers the user is watching
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `added_at` TEXT (ISO timestamp)
- PRIMARY KEY `(user_id, ticker)`

**positions** — Current holdings (one row per ticker per user)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `quantity` REAL (fractional shares supported)
- `avg_cost` REAL
- `updated_at` TEXT (ISO timestamp)
- PRIMARY KEY `(user_id, ticker)`

`watchlist` and `positions` use a composite primary key rather than a surrogate UUID: `(user_id, ticker)` is the real identity, no endpoint addresses these rows by UUID, and it makes trade upserts a clean `ON CONFLICT(user_id, ticker) DO UPDATE`. The append-only log tables below keep UUID primary keys, since they have no natural key.

**trades** — Trade history (append-only log)
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `side` TEXT (`"buy"` or `"sell"`)
- `quantity` REAL (fractional shares supported)
- `price` REAL
- `executed_at` TEXT (ISO timestamp)

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded every 30 seconds by a background task, and immediately after each trade execution.
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `total_value` REAL
- `recorded_at` TEXT (ISO timestamp)

The 30-second task **skips the write when there are no open positions**, since a flat line through an idle period adds rows without adding information to the P&L chart. Post-trade snapshots are always written.

**chat_messages** — Conversation history with LLM
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `role` TEXT (`"user"` or `"assistant"`)
- `content` TEXT
- `actions` TEXT (JSON — trades executed, watchlist changes made; null for user messages)
- `created_at` TEXT (ISO timestamp)

The `actions` JSON is what the chat panel renders as inline confirmations, so its shape is fixed:

```json
{
  "trades": [
    {"ticker": "AAPL", "side": "buy", "quantity": 10, "price": 190.50, "status": "filled"},
    {"ticker": "NVDA", "side": "buy", "quantity": 99, "status": "rejected", "error": "Insufficient cash: need $79,200.00, have $8,100.00"}
  ],
  "watchlist_changes": [
    {"ticker": "PYPL", "action": "add", "status": "applied"}
  ]
}
```

Every attempted action appears with a `status` of `filled`/`applied` or `rejected`, so the UI can show failures as well as successes.

When the chat turn itself failed rather than an individual action, `actions` instead holds a single error key, and the UI renders the message in an error style (see "Failure Handling" in §9):

```json
{"error": "The assistant returned a response that could not be parsed. Please try again."}
```

### Trade Execution Rules

- **Fill price** comes from the in-memory price cache at the moment of execution. If the cache has no price for the ticker (startup race, or an unknown ticker under Massive), the trade is **rejected** — never filled at 0.
- **Buys** require `quantity * price <= cash_balance`. **Sells** require `quantity <= position quantity`. No shorting, no margin, no negative cash.
- **Quantity** must be a finite number `>= 0.0001`. Zero, negative, and non-numeric values are rejected.
- **`avg_cost`** is recalculated on buys as a weighted average, and left **unchanged** on sells.
- **Float residue**: because `quantity` is REAL, selling a full position can leave a value like `1e-15`. If the remaining quantity is `< 1e-9` after a sell, delete the position row entirely rather than leaving a ghost position that renders as `0.00`.
- **Only unrealized P&L is tracked.** There is no realized-P&L column or endpoint; it is derivable from the `trades` log if ever needed. Everywhere this spec says "P&L" it means unrealized P&L on open positions.

### Portfolio Valuation — One Rule, Three Consumers

Portfolio value is computed in three places — `/api/portfolio`, the 30-second snapshot task, and the client-side live recalculation in §10 — so the rule is defined once here and all three must follow it exactly. The backend implements it as a **single shared function**; the frontend mirrors it.

```
position_value = quantity × (live price if known else avg_cost)
total_value    = cash_balance + Σ position_value
```

- **Every open position is always included.** A position is never dropped from the total because its price is unknown — silently excluding it makes the portfolio appear to shrink, which is indistinguishable from a real loss and would be written permanently into `portfolio_snapshots`.
- **Fallback is `avg_cost`** (book value) when no price has ever been seen for the ticker — a cold start before the first poll, or an unknown ticker under Massive. Book value is the most honest available estimate: it is what the user actually paid.
- **A stale price is not a missing price.** The price cache has no TTL, so once a ticker has a price it keeps it until the ticker is untracked. A provider outage therefore leaves the last known price in place rather than falling back.
- **Positions valued at book are flagged**, not hidden: `/api/portfolio` marks them `"valuation": "book"` so the UI can distinguish "we don't have a quote" from "this position is worth nothing". Positions with a live price are marked `"valuation": "live"`.
- **Unrealized P&L is only meaningful for live-valued positions.** A book-valued position has a P&L of exactly 0 by construction; the UI shows `—` for its P&L rather than a misleading $0.00 gain.

This supersedes any earlier phrasing about excluding unpriced tickers from totals: unpriced tickers are excluded from the *watchlist price display*, never from *portfolio valuation*.

### Default Seed Data

- One user profile: `id="default"`, `cash_balance=10000.0`
- Ten watchlist entries: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX

---

## 8. API Endpoints

### Market Data
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/stream/prices` | SSE stream of live price updates |

### Portfolio
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/portfolio` | Current positions, cash balance, total value, unrealized P&L |
| POST | `/api/portfolio/trade` | Execute a trade: `{ticker, quantity, side}` |
| GET | `/api/portfolio/history` | Portfolio value snapshots over time (for P&L chart). `?limit=` (default 500, newest first) |

`/api/portfolio` is **not** polled. The frontend fetches it on load and re-fetches after each trade; between those points the header total and position values are recomputed client-side from SSE prices (see §10).

### Watchlist
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/watchlist` | Current watchlist tickers with latest prices |
| POST | `/api/watchlist` | Add a ticker: `{ticker}`. Rejected with 400 if the watchlist is already at the cap |
| DELETE | `/api/watchlist/{ticker}` | Remove a ticker |

**The watchlist is capped at 25 tickers.** Nothing else bounds it, and §9 instructs the assistant to manage the watchlist proactively, so without a cap it can grow without limit. Three things degrade as it does: the Massive snapshot call takes the ticker list as a query parameter and will eventually exceed practical URL limits; the SSE stream re-sends a full snapshot of every tracked ticker as often as every 500ms; and the watchlist panel stops being readable. 25 is comfortably above the 10 defaults and well below any of those limits.

The cap applies to the watchlist only — it never blocks a trade, and a position auto-added to the watchlist (§6) may exceed it, since the alternative is an invisible holding. The cap is stated in the system prompt (§9) so the assistant explains it instead of retrying a rejected add.

### Chat
| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/chat` | Send a message, receive complete JSON response (message + executed actions) |
| GET | `/api/chat/history` | Full conversation history, oldest first — rehydrates the chat panel on page load |
| DELETE | `/api/chat/history` | Clear the conversation |

### System
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check (for Docker/deployment) |
| GET | `/api/state` | Combined initial hydration: watchlist, positions, cash, total value, portfolio history, chat history |
| POST | `/api/reset` | Restore the demo: $10,000 cash, no positions, cleared trades/snapshots/chat, default watchlist reseeded |

**`GET /api/state`** exists so page load is a single request instead of four interleaved ones that can render an inconsistent snapshot. It returns the same payloads as the granular endpoints, which remain available for targeted refresh after mutations.

**`POST /api/reset`** matters because `db/finally.db` persists by design: one bad demo (the AI putting all $10k into one ticker) would otherwise be permanent without deleting the file. It reuses the first-run seed logic, and makes each E2E test independent of execution order.

Reset touches **both** the database and in-memory state, in that order, or the two drift apart — the tracked ticker set is derived from the watchlist and positions (§6), both of which reset changes:

1. Reset the database (cash, positions, trades, snapshots, chat, default watchlist)
2. Recompute the tracked set from the now-default watchlist
3. `remove_ticker()` for every ticker no longer tracked — this also drops its cached price and session baseline
4. `add_ticker()` for any default ticker not currently tracked

**Retained tickers keep their price and session baseline.** Prices are market state, not user state: resetting the portfolio should not fake a discontinuity in the market. A reset that zeroed baselines would also make every ticker's change % jump to 0.00% and the sparklines flatten, which reads as a data glitch rather than a portfolio reset.

### Error Responses

All endpoints return errors as HTTP **4xx with a JSON body** `{"detail": "<human-readable message>"}` — FastAPI's default `HTTPException` shape. Validation failures that a user can act on (insufficient cash, insufficient shares, no price available, invalid ticker, invalid quantity) use **400**; unknown resources use **404**. The `detail` string is written to be displayed directly in the UI.

Trades requested by the LLM are the one exception: a chat request never fails as a whole because an individual trade was rejected. `POST /api/chat` returns **200** with per-action `status` and `error` fields (see the `actions` shape in §7), so a batch is **best-effort** — valid trades execute, invalid ones are reported, and the assistant can explain what happened.

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. **Persists the user's message immediately**, before doing anything else, so the user's turn survives any later failure
2. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
3. Loads the **most recent 20 messages** from the `chat_messages` table (bounded so the prompt can't grow until it exceeds the context window; the full history is still available to the UI via `GET /api/chat/history`)
4. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
5. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
6. Parses the complete structured JSON response
7. Auto-executes any trades or watchlist changes specified in the response, in the order given
8. Stores the assistant message and the actual outcome of every attempted action in `chat_messages`
9. Returns the complete JSON response to the frontend (no token-by-token streaming — Cerebras inference is fast enough that a loading indicator is sufficient)

### Failure Handling

Steps 5-7 can fail — the provider can be unavailable, the structured output can be malformed, or an action can raise. In every case the conversation must stay coherent, because the chat panel rehydrates from `chat_messages` on reload and a half-written turn would be permanent.

- **The user's message is always kept** (step 1). It is never rolled back on failure, so the user never loses what they typed.
- **A failed turn still gets an assistant message.** The backend stores one with user-facing explanatory text and `actions` set to `{"error": "<reason>"}`. The UI renders any message whose `actions.error` is present in an error style. The response is HTTP **200** in the normal shape — the request succeeded, the LLM call inside it did not.
- **Executed actions are never rolled back.** Trades are real balance changes, so if the third trade in a batch raises, the first two stay executed and `actions` records exactly what happened — `filled` for those two, `rejected` with the error for the third. A chat turn is not atomic: actions are applied in order and completed ones stand.
- **No automatic retry** on malformed structured output. The error is stored and shown, and the user can resend. Retrying silently would double-execute any trades that did succeed before the parse failed.
- Under `LLM_MOCK=true` none of these paths trigger, which is exactly why they need specifying rather than discovering in production.

### Structured Output Schema

The LLM is instructed to respond with JSON matching this schema:

```json
{
  "message": "Your conversational response to the user",
  "trades": [
    {"ticker": "AAPL", "side": "buy", "quantity": 10}
  ],
  "watchlist_changes": [
    {"ticker": "PYPL", "action": "add"}
  ]
}
```

- `message` (required): The conversational text shown to the user
- `trades` (optional): Array of trades to auto-execute. Each trade goes through the same validation as manual trades (sufficient cash for buys, sufficient shares for sells)
- `watchlist_changes` (optional): Array of watchlist modifications

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:
- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

If a trade fails validation (e.g., insufficient cash), the error is included in the chat response so the LLM can inform the user.

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Manage the watchlist proactively, within the 25-ticker cap (§8) — the prompt states the cap and the current count so the assistant removes something or explains the limit instead of issuing an add that will be rejected
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic mock responses instead of calling OpenRouter. This enables:
- Fast, free, reproducible E2E tests
- Development without an API key
- CI/CD pipelines

**This is the default development and test configuration** (see §5), so the mock must exercise the full action pipeline, not just return text. Its behavior is keyword-driven and deterministic:

| User message matches | Mock returns |
|---|---|
| `buy <qty> <ticker>` (case-insensitive) | `message` confirming the purchase + one `trades` entry `{ticker, side: "buy", quantity}` |
| `sell <qty> <ticker>` | `message` confirming the sale + one `trades` entry with `side: "sell"` |
| `watch <ticker>` / `add <ticker>` | `message` + one `watchlist_changes` entry with `action: "add"` |
| `unwatch <ticker>` / `remove <ticker>` | `message` + one `watchlist_changes` entry with `action: "remove"` |
| anything else | A fixed portfolio-analysis `message` with no actions |

Mock-returned trades go through **the same validation and execution path as real ones**, so an unaffordable mocked buy is rejected exactly like a live one — which is what makes the error-path E2E tests meaningful.

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), session change % (vs. the session baseline from §6 — labelled "Change", not "Daily"), and a sparkline mini-chart (accumulated from SSE since page load)
- **Main chart area** — larger chart for the currently selected ticker, price over time, drawn from the same shared price-history store as the sparklines. Clicking a ticker in the watchlist selects it here.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by P&L (green = profit, red = loss)
- **P&L chart** — line chart showing total portfolio value over time, using data from `portfolio_snapshots`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill.
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history, loading indicator while waiting for LLM response. Trade executions and watchlist changes shown inline as confirmations.
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`. Each message is a full snapshot keyed by ticker (see §6) — parse it as one object, not one event per ticker.
- **Recharts is the single charting library.** It covers all three chart types needed — sparkline, line chart, and treemap — whereas Lightweight Charts has no treemap and would force a second dependency. At 10 tickers and ~2 updates/sec, SVG rendering is not a bottleneck. Sparklines may be hand-rolled SVG polylines if Recharts feels heavy for them.
- **One shared price-history store** feeds both the watchlist sparklines and the main chart: a bounded in-memory ring buffer of the last ~240 points per ticker, accumulated from SSE since page load. There is no backend price-history endpoint — charts start empty and fill in progressively, and reset on refresh. This is intentional; do not build two separate stores.
- **Live portfolio value is computed client-side**: positions and cash come from `/api/portfolio` (on load and after trades), and the total is recalculated locally on each SSE message. Do not poll `/api/portfolio` on a timer. The client must apply **exactly** the valuation rule in §7, including the `avg_cost` fallback for positions with no live price — if it uses a different rule, the header total will disagree with the API and with the P&L chart.
- **Connection indicator** maps directly off `EventSource.readyState`, since `onerror` fires for both transient and terminal failures: `OPEN` → green, `CONNECTING` → yellow, `CLOSED` → red.
- Price flash effect: on receiving a new price, briefly apply a CSS class with background color transition, then remove it
- A ticker with no price yet (or none available from Massive) renders as `—` rather than `0.00` in the watchlist and positions table, and its P&L cell shows `—`; it is still counted in portfolio totals at book value (§7)
- All API calls go to the same origin (`/api/*`) — no CORS configuration needed
- Tailwind CSS for styling with a custom dark theme

---

## 11. Docker & Deployment

### Multi-Stage Dockerfile

```
Stage 1: Node 20 slim
  - Copy frontend/
  - npm install && npm run build (produces static export)

Stage 2: Python 3.12 slim
  - Install uv
  - Copy backend/
  - uv sync (install Python dependencies from lockfile)
  - Copy frontend build output into a static/ directory
  - Expose port 8000
  - CMD: uvicorn serving FastAPI app
```

FastAPI serves the static frontend files and all API routes on port 8000.

### Database Persistence

The SQLite database persists via a **bind mount** of the project's `db/` directory:

```bash
docker run -v "$(pwd)/db:/app/db" -p 8000:8000 --env-file .env finally
```

The backend writes `finally.db` to `/app/db`, which appears on the host as `db/finally.db`. A bind mount is used rather than a named Docker volume so the database is visible and inspectable in the project directory (`sqlite3 db/finally.db`), and so resetting the app is just deleting a file — no `docker volume` commands to learn. `POST /api/reset` is the in-app equivalent.

### Start/Stop Scripts

**`scripts/start_mac.sh`** (macOS/Linux):
- Builds the Docker image if not already built (or if `--build` flag passed)
- Runs the container with the volume mount, port mapping, and `.env` file
- Prints the URL to access the app
- Optionally opens the browser

**`scripts/stop_mac.sh`** (macOS/Linux):
- Stops and removes the running container
- Does NOT remove the volume (data persists)

**`scripts/start_windows.ps1`** / **`scripts/stop_windows.ps1`**: PowerShell equivalents for Windows.

All scripts should be idempotent — safe to run multiple times.

### Optional Cloud Deployment

The container is designed to deploy to AWS App Runner, Render, or any container platform. A Terraform configuration for App Runner may be provided in a `deploy/` directory as a stretch goal, but is not part of the core build.

---

## 12. Testing Strategy

### Unit Tests (within `frontend/` and `backend/`)

**Backend (pytest)**:
- Market data: simulator generates valid prices, GBM math is correct, Massive API response parsing works, both implementations conform to the abstract interface
- Portfolio: trade execution logic, P&L calculations, edge cases (selling more than owned, buying with insufficient cash, selling at a loss)
- LLM: structured output parsing handles all valid schemas, graceful handling of malformed responses, trade validation within chat flow
- Chat failure handling: user message persists when the provider raises, a failed turn stores an assistant message with `actions.error`, and a mid-batch failure leaves earlier trades executed and recorded
- Portfolio valuation: the shared valuation function is covered directly — a position with no price falls back to `avg_cost` and is flagged `"valuation": "book"`, is never dropped from the total, and `/api/portfolio` and the snapshot task agree on the same number for the same state
- Watchlist cap: the 26th add is rejected with 400, and a trade on an unwatched ticker still auto-adds past the cap
- Reset: clears DB state and reconciles the tracked ticker set, dropping baselines for untracked tickers while retaining them for tickers still on the default watchlist
- API routes: correct status codes, response shapes, error handling

**Frontend (React Testing Library or similar)**:
- Component rendering with mock data
- Price flash animation triggers correctly on price changes
- Watchlist CRUD operations
- Portfolio display calculations
- Chat message rendering and loading state

### E2E Tests (in `test/`)

**Infrastructure**: A separate `docker-compose.test.yml` in `test/` that spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image.

**Environment**: Tests run with `LLM_MOCK=true` and no `MASSIVE_API_KEY` — the same configuration as development (§5), so tests exercise the path that is actually built.

**Isolation**: Each test calls `POST /api/reset` in setup, so tests are independent of execution order and of whatever state a previous demo left in `db/finally.db`.

**Key Scenarios**:
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears, portfolio updates
- Sell shares: cash increases, position updates or disappears
- Portfolio visualization: heatmap renders with correct colors, P&L chart has data points
- AI chat (mocked): send `buy 5 AAPL`, verify the response renders and the trade appears inline as filled, and that the position and cash update
- AI chat error path (mocked): send a buy larger than available cash, verify the action renders as rejected with the reason and no position is created
- Chat history survives reload: send a message, refresh, verify it rehydrates from `GET /api/chat/history`
- Reset: trade, call `POST /api/reset`, verify cash returns to $10,000 and positions are empty
- SSE resilience: disconnect and verify reconnection, including the connection indicator transitioning yellow then green

