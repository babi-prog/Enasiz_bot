# Enasiz backend prototype

FastAPI + SQLite (WAL) backend prototype. **Demo money only (integer "mu", 1000 mu = 1 point). Mock gateway only. No real rails, no withdrawals.**

The production target is a single process that serves the built frontend `dist/` and the JSON API under `/api` from one origin. Local dev can still run Vite separately.

## Deploy (EthioDeploy Free dashboard settings)

Run these from the repository root. Use **one** uvicorn worker (single asyncio.Queue + single matcher worker; `--workers 1` is mandatory).

- **Build command**
  ```sh
  npm ci && npm run build && python -m pip install -r backend/requirements.txt
  ```
- **Start command**
  ```sh
  python backend/run.py
  ```
  `backend/run.py` binds `0.0.0.0` and reads the host-provided `PORT` (default `8000`), starting exactly one uvicorn worker. Equivalent direct command:
  ```sh
  python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
  ```
- **Deploy env vars** (see `.env.example`): `DB_PATH`, `BOT_TOKEN`, `JWT_SECRET`, `ADMIN_KEY`, `DEMO_DEPOSITS_ENABLED=false`, `SQLITE_SYNCHRONOUS=FULL`. Leave `CORS_ORIGINS` empty for the one-origin production deployment. `PORT` is supplied by the host and handled by `backend/run.py`.

### Ephemeral disk warning

EthioDeploy Free container disks are ephemeral: **every redeploy/restart wipes the SQLite file at `DB_PATH`**, so demo accounts, welcome grants, positions, orders and markets reset. This is accepted for the demo only. Seed markets again after each deploy.

### Seed after redeploy

Seeding is idempotent and safe to run after every redeploy. It creates the demo markets once and enables `mm_bot` quoting on them.

- Preferred while the server is running (also schedules `mm_bot` quotes immediately):
  ```sh
  curl -X POST https://<your-app>.ethiodeploy.app/api/admin/seed \
    -H "X-Admin-Key: $ADMIN_KEY"
  ```
- CLI, for example before starting the server (startup schedules quotes for all open markets):
  ```sh
  PYTHONPATH=backend python -m app.seed --db-path "$DB_PATH"
  ```
  From the `backend/` directory the same command is `python -m app.seed --db-path "$DB_PATH"`.
  Without `--db-path` it uses `DB_PATH` (or `enasiz.db`). It prints a JSON summary of created/existing market ids.

Both paths are idempotent: a second run returns the same markets with no new rows.

## Static frontend + API serving

- API routes are under `/api` (auth, markets, orders, portfolio, admin, optional demo/debug).
- `GET /health` stays at the root: no auth, no database write, returns `{status, db_path, sync_mode}`.
- If `<repo>/dist/` exists, FastAPI serves its files at `/` and falls back to `dist/index.html` for non-API GET routes (SPA deep links). API routes take precedence; unknown `/api/*` paths return JSON 404.
- If `dist/` is missing, the API still runs and `GET /` returns a clear JSON message telling you to run `npm run build` (local dev).
- One origin means browsers make same-origin requests to `/api`; production needs no CORS. `CORS_ORIGINS` is kept for localhost dev only.

## Local development (from repository root)

```sh
# terminal 1: API (single worker)
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --workers 1

# terminal 2: Vite dev server (proxies /api to 127.0.0.1:8000; see repo vite.config.ts)
npm run dev
```

To test the combined production shape locally:

```sh
npm run build
python backend/run.py   # http://127.0.0.1:8000/ (or PORT=...)
```

## Environment variables (see `.env.example`)

- `DB_PATH` - path to the single SQLite file (default `enasiz.db`). **Ephemeral disk warning:** on hosts without a persistent volume (e.g. EthioDeploy Free containers), the SQLite file and all demo accounts/positions/orders are wiped on every redeploy/restart. Demo accounts reset and markets must be re-seeded; accepted for demo only.
- `CORS_ORIGINS` - comma-separated exact allowed browser origins, no wildcards. Empty/unset defaults to localhost Vite dev/preview origins only (`http://localhost:5173`, `http://127.0.0.1:5173`, `http://localhost:4173`, `http://127.0.0.1:4173`). Production one-origin needs no CORS; leave it empty. Local dev with a separate Vite origin may list that exact localhost origin.
- `DEMO_DEPOSITS_ENABLED` - `false` (keep off); when `true` the optional demo deposit routes register under `/api/demo` (mock gateway only)
- `DEMO_WEBHOOK_SECRET` - shared secret for `X-Demo-Webhook-Secret` (only if demo deposits are enabled)
- `BOT_TOKEN` - Telegram bot token used for initData HMAC validation (env only)
- `JWT_SECRET` - HS256 signing secret (env only)
- `ADMIN_KEY` - admin key for `X-Admin-Key` (`/api/admin/*`, including seed)
- `DEBUG_METRICS` - `true` to expose `GET /api/debug/metrics` (default `false`)
- `SQLITE_SYNCHRONOUS` - SQLite `PRAGMA synchronous` mode: `FULL` (default; keep in production) or `NORMAL` (experiment only; may lose last committed transactions on OS crash/power loss)
- `MATCHER_WRITER_MODE` - matcher SQLite writer connection: `long-lived` (default; one reused connection owned by the single matcher worker, closed on shutdown) or `per-tx` (comparison experiment only; opens/closes a connection for every command)
- `DEMO_GATEWAY_DELAY_MS`, `DEMO_DEPOSIT_TTL_MS` - mock gateway timing only when demo deposits are enabled

## API surface

All API routes are under `/api` unless noted:

- Public: `GET /health`, `GET /api/markets`, `GET /api/markets/{id}`, `GET /api/markets/{id}/book`, `POST /api/auth/telegram`
- JWT Bearer: `POST /api/auth/renew`, `POST /api/markets/{id}/orders`, `POST /api/markets/{id}/orders/{order_id}/cancel`, `GET /api/me/portfolio`, `GET /api/me/positions`, `GET /api/me/balance`
- Admin (`X-Admin-Key`): `POST /api/admin/markets`, `POST /api/admin/markets/{id}/resolve`, `POST /api/admin/seed`
- Optional demo (`DEMO_DEPOSITS_ENABLED=true`): `POST /api/demo/deposit` (JWT), `POST /api/demo/webhook` (`X-Demo-Webhook-Secret`)
- Optional debug (`DEBUG_METRICS=true`): `GET /api/debug/metrics`

## Auth

Telegram WebApp `initData` is validated server-side (HMAC-SHA256 with
`HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)`, 24h max age) at `POST /api/auth/telegram`.
It returns an HS256 JWT valid for 15 minutes; `POST /api/auth/renew` renews a valid token.
Every user-scoped route requires `Authorization: Bearer <token>`; identity comes from the JWT
`sub` claim only, and a mismatched `account_id` in body or query returns 403.
`/api/auth/telegram` creates the account and posts the one-time 1,000,000 mu welcome grant.

## Test / lint (from `backend/`)

By default the suite runs against SQLite (`DATABASE_URL` is stripped by `tests/conftest.py`) and skips Postgres tests unless `TEST_DATABASE_URL` is set.

```powershell
.\.venv\Scripts\python.exe -m pytest -rs -q
.\.venv\Scripts\python.exe -m ruff check .
```

### Running Postgres tests locally (`TEST_DATABASE_URL`)

1. Create a local Postgres database (for example `createdb -h 127.0.0.1 -U postgres enasiz_test`).
2. Set `TEST_DATABASE_URL` in your shell session only (never write it into `.env` or repo files). `tests/conftest.py` refuses any non-localhost host (`localhost`, `127.0.0.1`, `::1` only) and runs each test inside its own temporary schema via `search_path`:

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres@127.0.0.1:5432/enasiz_test"
.\.venv\Scripts\python.exe -m pytest -rs -q
```

## Invariants checker

```powershell
.\.venv\Scripts\python.exe -m app.invariants path\to\enasiz.db
```

## Load and crash experiments

```powershell
.\.venv\Scripts\python.exe load\run_load.py
.\.venv\Scripts\python.exe load\crash_test.py
```

See `LOAD_REPORT.md` for measured results.
