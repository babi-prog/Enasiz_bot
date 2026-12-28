# Enasiz — EthioDeploy Free demo

Educational play-points forecasting app (React + Vite frontend, FastAPI + SQLite backend).
Points are free demo money only; there are no real payments, withdrawals, or cash-out rails.

Production is a **single FastAPI process** serving the built frontend (`dist/`) and the JSON
API under `/api` from the same origin. See [`backend/README.md`](backend/README.md) for the
full API, env vars, auth rules, seed procedure and local development guide.

## EthioDeploy build and start commands (repository root)

- **Build**
  ```sh
  npm ci && npm run build && python -m pip install -r backend/requirements.txt
  ```
- **Start** (binds `0.0.0.0:$PORT`, exactly **one** uvicorn worker — mandatory)
  ```sh
  python backend/run.py
  ```
  Equivalent direct command:
  ```sh
  python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
  ```
- **Env vars**: `BOT_TOKEN`, `JWT_SECRET`, `ADMIN_KEY`, `DB_PATH`, and host-provided `PORT`.
  Keep `SQLITE_SYNCHRONOUS=FULL` and `DEMO_DEPOSITS_ENABLED=false`. Leave `CORS_ORIGINS`
  empty for same-origin production (it is only for local Vite dev origins).

### Ephemeral disk warning

EthioDeploy Free container disks are ephemeral: **every redeploy/restart wipes the SQLite
file at `DB_PATH`**, so demo accounts, welcome grants, positions, orders and markets reset.
This is acceptable for the demo only. After each redeploy, seed the demo markets again
(idempotent, enables `mm_bot` quoting):

```sh
curl -X POST "https://<your-app>.ethiodeploy.app/api/admin/seed" \
  -H "X-Admin-Key: $ADMIN_KEY"
```

Or before starting the server:

```sh
PYTHONPATH=backend python -m app.seed --db-path "$DB_PATH"
```

## Local production-shape check

```sh
npm ci
npm run build
python -m pip install -r backend/requirements.txt
python backend/run.py
```

Open `http://127.0.0.1:8000/` (or `$PORT`). `GET /health` is public and returns
`{status, db_path, sync_mode}` without writing the database.

For frontend-only development with Vite, see `backend/README.md`; mock data is enabled only
with an explicit `VITE_MOCK_MODE=true`.

Frontend checks:

```sh
npm run build
```
