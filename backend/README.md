# Enasiz backend prototype

Standalone FastAPI + SQLite (WAL) backend prototype. **Demo money only (integer "mu", 1000 mu = 1 point). Mock gateway only. No real rails, no withdrawals.**

## Setup (PowerShell, from `backend/`)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env   # then fill in local values
```

Environment variables (see `.env.example`):

- `DB_PATH` - path to the single SQLite file (default `enasiz.db`). **Ephemeral disk warning:**
  on hosts without a persistent volume (e.g. free/container deploys), the SQLite file and all
  demo accounts/positions/orders are wiped on every redeploy/restart. Mount a persistent disk
  or accept an ephemeral demo database.
- `CORS_ORIGINS` - comma-separated exact allowed browser origins, no wildcards. Unset/empty
  defaults to localhost Vite dev/preview origins only (`http://localhost:5173`,
  `http://127.0.0.1:5173`, `http://localhost:4173`, `http://127.0.0.1:4173`). Production
  must set the exact EthioDeploy origin, e.g. `https://<your-app>.ethiodeploy.app`; only exact
  `https://<app>.ethiodeploy.app` origins and localhost dev origins are accepted.
- `DEMO_DEPOSITS_ENABLED` - `true` to register demo routes (default `false`; when off both
  demo routes return 404 and are absent from OpenAPI)
- `DEMO_WEBHOOK_SECRET` - shared secret for `X-Demo-Webhook-Secret`
- `BOT_TOKEN` - Telegram bot token (fake value for tests)
- `JWT_SECRET` - HS256 signing secret
- `ADMIN_KEY` - admin key for `X-Admin-Key`
- `DEBUG_METRICS` - `true` to expose `/debug/metrics` (default `false`)
- `SQLITE_SYNCHRONOUS` - SQLite `PRAGMA synchronous` mode: `FULL` (default) or `NORMAL`
  (experiment only; `NORMAL` may lose last committed transactions on OS crash/power loss)
- `MATCHER_WRITER_MODE` - matcher SQLite writer connection: `long-lived` (default; one
  reused connection owned by the single matcher worker, closed on shutdown) or `per-tx`
  (comparison experiment only; opens/closes a connection for every command)

## Run

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Run exactly one worker process (single asyncio.Queue + single matcher worker).

## Test / lint

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

## Auth

Telegram WebApp `initData` is validated server-side (HMAC-SHA256 with
`HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)`, 24h max age) at `POST /auth/telegram`.
It returns an HS256 JWT valid for 15 minutes; `POST /auth/renew` renews a valid token.
Every user-scoped route (`POST /demo/deposit`, `POST /markets/{id}/orders`,
`POST /markets/{id}/orders/{order_id}/cancel`, `GET /me/portfolio`, `GET /me/positions`,
`GET /me/balance`) requires `Authorization: Bearer <token>`; identity comes from the JWT
`sub` claim only, and a mismatched `account_id` in body or query returns 403.
Read-only market endpoints (`GET /markets*`) and `/health` are public; `/admin/*` uses
`X-Admin-Key` and `/demo/webhook` uses `X-Demo-Webhook-Secret`.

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
