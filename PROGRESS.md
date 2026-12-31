# enasiz — PROGRESS TRACKER

Single source of truth for every agent (OpenCode, agy, Freebuff, Claude,
chala) and babi. RULES FOR AGENTS:
1. Read this file FIRST before any work. It replaces pasted summaries.
2. Log EACH STEP in the Update log as you go (not only at the end):
   what you started, what passed/failed, commit hash when made. If you
   hit a quota limit mid-gate, the next agent reads this log and
   continues from the exact step. Keep entries short.
3. Never push/deploy without babi approval. EthioDeploy auto-redeploys on
   push. DATABASE_URL must not go live until Postgres G4 is complete.
4. Never write secrets (bot token, JWT secret, admin key, DATABASE_URL)
   in this file or anywhere in the repo.
5. Forecast vocabulary only in UI/API copy. Integer mu only.
   1,000 mu = 1 point, YES+NO = 1,000, winner 1,000, VOID 500.

## Current state (2026-12-30 morning)
- Live: https://enasiz-bot.ethiodeploy.app/ (SQLite, wipes on redeploy,
  reseed after redeploy; dashboard live and Telegram-proven)
- Repo HEAD on GitHub main: 172121a. Local HEAD ahead: G1 44f8861 +
  G2 3690ba4 (not pushed, do not push until G4 — EthioDeploy
  auto-redeploys on push and DATABASE_URL must not go live early).
- Open check for babi: was the Postgres addon already added in the
  EthioDeploy dashboard (DATABASE_URL possibly already in env)?
  Never paste the value anywhere; yes/no is enough.
- Demo scale ~15 users, free hosting, prototype frictionless (no fees).

## Postgres migration (active)
Goal: EthioDeploy Postgres 16 addon via DATABASE_URL, SQLite dual mode.
Locked: psycopg[binary]==3.3.10 only new dep; ? placeholders converted;
advisory-lock write txs; read-only read txs; pool 1 writer + 2 readers
(+1 LeaderGuard connection); never silent SQLite fallback; sanitized
errors; gate with PG skips is NOT passed.

- [x] Preflight (OpenCode): 102 tests baseline, full SQL inventory.
- [x] G1 DB layer + schema (OpenCode partial, agy finished):
  commit 44f8861 local. SQLite 104 passed/12 PG skips; Postgres
  116 passed/0 skips; ruff clean; EXPLAIN indexes verified.
  Defects fixed: spurious ROLLBACK warnings, pool shutdown race,
  missing LeaderGuard, missing README.
- [x] G2 ledger/matcher/auth/markets/mm_bot/demo/invariants both modes
  (Freebuff): commit 3690ba4 local. SQLite 104 passed/23 PG skips;
  Postgres 127 passed/0 skips; ruff clean. Cross-mode idempotency
  replay matched incl. concurrent same client_order_id. Crash suite
  passed: app kill mid-load, pg_terminate_backend on pooled writer,
  Postgres restart mid-load, two processes one DB (one leader),
  concurrent load invariants. Acknowledged orders survived, no
  duplicate ledger refs. stats.py + dashboard routes still
  SQLite-only by design — that is G3. Standalone load/ scripts not
  run against Postgres (SQLite scripts; covered by new tests).
- [ ] G3 reads/seed/health both modes (NEXT): stats + dashboard
  /api/me/* reads identical JSON both modes, write-in-read fails,
  seed idempotent incl. concurrent, /health db_mode/db_ok fast when
  DB down with no host/URL leak, local proof both modes + data
  survives restart, 15-user p50/p95 both modes (labelled local).
  Handoff prompt: enasiz-g3-handoff.md (chala, 2026-12-30).
- [ ] G4 clean venv, zero PG skips, audits, RSS, diff stat, report.
- [ ] Deploy: push once, /health db_mode=postgres db_ok=true, seed,
  redeploy, confirm data persists, test backup restore.

Local test Postgres: 127.0.0.1:55432, DB enasiz_test, binaries in
%LOCALAPPDATA%\Temp\opencode\pg. TEST_DATABASE_URL shell session only.

## Agent quota log (2026-12-29)
- OpenCode free tier: limit hit twice; account switch does not reset.
- agy (Antigravity CLI, Hydrogen High): ~60% weekly quota used on G1.
  Reserve remaining for hard debugging.
- Freebuff free: 5h/day Ethiopia limited mode, DeepSeek Flash class.
- Paid plan when Apollo virtual Visa ready: Vercel Token Pass $5
  (up to $100 usage in OpenCode) first try, OpenCode Go $10 fallback.
  Comparison page: coding-agents-under-10 (chala Space).

## Product backlog (sequenced by babi)
1. Postgres migration G3-G4, one push, deploy, persistence proof.
2. User-created markets with admin approval queue (legitimacy,
   resolvability, clarity; creator never resolves own). Held by babi.
3. Theme decision: 12 demos in enasiz-theme-demos Space; Ethiopian
   Modern live. Batch 3 = Ethiopian betting-site patterns (risk:
   classification confusion).
4. Invite colleague + ~15 demo users after persistence.
5. Pricing discussion with colleague: guides critiqued, hidden-fee model
   rejected, prototype frictionless. Counter doc with chala.
6. Auth absolute session cap decision. Amharic native review.
   Counsel: classification risk, 15% commission base, age, hosting.

## Commit map (key)
- Frontend prototype fdb5e87..f22106c; backend 39da5a9..9da209e;
  integration f6f83e9..c0949e7; deploy fixes c27dec3..175a440;
  dashboard 81f5a5d..ca7ef02, trigger d2fc4e2/172121a;
  Postgres G1 44f8861 + G2 3690ba4 (local only, no push until G4).

## Update log
- 2026-12-29 chala: tracker created. G1 accepted after audit.
  No-push-until-G4 rule recorded (auto-redeploy risk, babi catch).
- 2026-12-29 babi: protocol locked — PROGRESS.md goes in repo root
  after Freebuff finishes G2; every handoff prompt instructs the
  agent to read it first and log each step as it goes.
- 2026-12-29 evening: G2 accepted after audit (3690ba4, numbers
  above). Freebuff slow but delivered. Day closed by babi.
- 2026-12-30 chala: tracker updated to G2-accepted state; G3 handoff
  prompt prepared (enasiz-g3-handoff.md). Next: babi drops this file
  into repo root as PROGRESS.md, pastes G3 prompt to executor.
- 2026-12-31 G3 executor: read PROGRESS.md and verified HEAD 3690ba4, G1 44f8861; starting baseline verification (ruff + SQLite mode + Postgres mode).
- 2026-12-31 G3 executor: baseline SQLite mode matches: ruff clean; pytest -rs 104 passed, 23 skipped (exact PG skip message). Postgres mode baseline still running.
- 2026-12-31 G3 executor: baseline Postgres mode matches: 127 passed, 0 skipped. Proceeding to G3 implementation (stats read mode, seed concurrency, health).
- 2026-12-31 G3 executor: implemented stats via db.run_read + BIGINT SUM cast; /health db_mode+db_ok with bounded health check; updated exact health tests. Running targeted SQLite tests.
- 2026-12-31 G3 executor: targeted Postgres G3 tests passed 9/9 (incl. SQLite branches inside dual-mode tests). Added load/read_load.py; local 15-user x 30 reads (450 samples/endpoint): SQLite dashboard p50 88.892ms/p95 151.791ms, markets p50 72.490ms/p95 117.750ms; Postgres dashboard p50 117.046ms/p95 209.475ms, markets p50 102.948ms/p95 186.235ms. Labelled local, no over-optimization; unbounded scans unchanged (noted for G4).
- 2026-12-31 G3 executor: running full ruff + pytest both modes (SQLite and local TEST_DATABASE_URL) before local commit.
- 2026-12-31 G3 executor: final verification from backend: ruff check . clean; SQLite mode pytest -rs: 107 passed, 29 skipped (all PG tests exact skip message); Postgres mode pytest -rs (local TEST_DATABASE_URL): 136 passed, 0 skipped. G3 tests verified cross-mode JSON parity, read-only tx (RR RO/query_only), concurrent seed CLI+HTTP, sanitized fast health-down, local restart proof, and local 15-user read p50/p95; committing locally only (no push/deploy; wait for babi).
- 2026-12-31 G3 executor: added test_postgres_g3.py (cross-mode JSON parity, read-only tx both modes, concurrent seed CLI/HTTP both modes, health/down sanitization, local restart proof). SQLite targeted G3: 3 passed, 6 skipped (exact PG message); ruff clean.
