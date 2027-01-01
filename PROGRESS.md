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
  G2 3690ba4 + G3 7904a52 + G4 verification commit (not pushed; do
  not push without babi approval — EthioDeploy auto-redeploys on push
  and DATABASE_URL must not go live early).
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
- [x] G3 reads/seed/health both modes: commit 7904a52 local.
  stats + dashboard /api/me/* reads identical JSON both modes,
  write-in-read fails, seed idempotent incl. concurrent, /health
  db_mode/db_ok fast when DB down with no host/URL leak, local proof
  both modes + data survives restart, 15-user p50/p95 both modes
  (labelled local). SQLite 107 passed/29 skipped; Postgres 136/0.
- [x] G4 verification/report (this commit): clean venv install and
  both-mode suites pass; backend/.venv ruff + both-mode suites pass;
  frontend build 395.26kB JS raw; copy/storage/secret audits clean;
  local 15-user RSS 60.867MB SQLite / 59.508MB Postgres; Postgres
  peak app connections 4 (limit 4); EXPLAIN no harmful scan at demo
  scale; no deploy-contract/frontend changes, only psycopg pin added.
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
  Postgres G1 44f8861 + G2 3690ba4 + G3 7904a52 + G4 verification
  commit (local only, no push until babi approval).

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
- 2026-12-31 G4 executor: read PROGRESS.md; git log -4 matches G1 44f8861, G2 3690ba4, G3 7904a52 (HEAD 7904a52). Working tree has two pre-existing untracked user files (enasiz-PROGRESS.md, freebuff-chat-*.md); left untouched, not G1-G3 changes. Starting G4 verification only.
- 2026-12-31 G4 executor: local Postgres 16 at 127.0.0.1:55432 accepting connections; starting clean Python 3.12 virtualenv install from backend/requirements.txt only.
- 2026-12-31 G4 executor: clean venv install passed on Python 3.12.10: psycopg[binary]==3.3.10 installed (psycopg 3.3.10 + psycopg-binary 3.3.10), pytest 9.2.0, ruff 0.17.8, requirements only. Running full ruff+pytest both modes from clean venv.
- 2026-12-31 G4 executor: clean venv full suite passed both modes: ruff clean; SQLite 107 passed/29 skipped (exact PG skip message); Postgres 136 passed/0 skipped. Running required backend/.venv full suite both modes + frontend build.
- 2026-12-31 G4 executor: backend/.venv required full suite passed: ruff clean; SQLite 107 passed/29 skipped (exact PG message); Postgres 136 passed/0 skipped. Frontend npm run build passed: JS index-C-WejoIZ.js 395.26 kB raw (gzip 111.75 kB), ~0.07% vs live ~395 kB, well below 15% flag. Running copy/storage/secret audits.
- 2026-12-31 G4 executor: audits clean: banned-copy grep src = 0 matches; storage audit = no localStorage/sessionStorage/indexedDB/cookie calls (JWT module memory only; only explanatory comment); secret scan diff 172121a..HEAD + git log messages = 0 log hits, diff hits only test fixtures/examples/doc words/load constant name, no live secrets; nixpacks.toml unchanged, no frontend/src/package changes, requirements only adds psycopg[binary]==3.3.10; diff 172121a..HEAD touches 23 expected files. Starting local 15-user RSS + PG connection peak measurement.
- 2026-12-31 G4 executor: local 15-user x 30 load measurements (Windows local; actual uvicorn child process measured after correcting Windows venv launcher child-PID, not comparable to EthioDeploy 256MB Linux): SQLite peak RSS 60.867MB; Postgres peak RSS 59.508MB (both well under 150MB flag); invariants hold. Postgres peak app DB connections = 4 observed (baseline 0; max expected pool 1 writer + 2 readers + 1 LeaderGuard = 4), never exceeded; SQLite is file DB so no server connection count.
- 2026-12-31 G4 executor: Postgres EXPLAIN at demo scale (15 accounts, 24 markets, 144 orders, 72 trades; ANALYZE): fills replay 0.695ms execution, plan uses hash joins after seq scans on tiny tables; indexes present on orders.account_id (idx_orders_account etc) and trades maker/taker order ids. Resolved/void load 0.198ms execution, seq scan on 24 markets + sort; index idx_markets_status_resolved_at_id (status, resolved_at, id) present. No scan harmful at 15 users; no rewrite.
- 2026-12-31 Addis Night executor: read PROGRESS.md; HEAD fddc482 matches, tracked files clean; untracked user files enasiz-PROGRESS.md and freebuff-chat-2026-12-29T17-49-16.747Z.md left untouched. Baseline npm run build: CSS 39.04 kB (gzip 7.38), JS 395.26 kB (gzip 111.75); npm run lint: only useLiveSession.ts:90 warning. dist/ not tracked. Frontend mapped; banned-copy grep on src/index.html/public = 0 matches. Starting theme tokens.
- 2026-12-31 Addis Night executor: implemented tokens/global/type-updates/components across src/index.css, src/App.tsx, index.html, and components (Header, MarketCard, OrderSheet, Dashboard, LivePortfolio, PortfolioStats, Portfolio, ReentryCard, LiveStatus, TibebStrip). Structure preserved; no backend/package/lock/nixpacks changes. Verification: npm run build passed, CSS 31.71 kB (gzip 6.86) vs baseline 39.04 (7.38); JS 390.41 kB raw (gzip 111.10) vs baseline 395.26 (111.75), under flags; npm run lint only pre-existing useLiveSession.ts:90 warning; no test script in package.json; git diff stat 14 files frontend + PROGRESS.md, nothing backend; banned-copy grep 0 matches; literals only in src/index.css theme tokens, index.html theme-color meta, and pre-existing untouched public/favicon.svg + public/icons.svg; contrast script 91 pairs, 0 failures. Visual 360px EN/Amharic check not visually verified (no browser tooling). Committing locally only.
- 2026-12-31 mm-quotes executor: read PROGRESS.md + repo; HEAD 3739f50; untracked user files enasiz-PROGRESS.md and freebuff-chat-*.md left untouched. Root cause found in code: no max-markets setting exists. mm_bot bot account gets only 1,000,000 mu welcome grant (ledger.py:9,69 via mm_bot.ensure_bot_account lines 32-45). Default mid 500 yields YES bid 460 and NO bid 460, each 100 shares -> 46,000+46,000=92,000 mu reserved per market (mm_bot.py:20-24,110-124). After 10 markets bot has 920,000 reserved and too little free balance for another two-sided quote; place_order_tx reserve hits OverdraftError -> ApiError insufficient balance (matcher.py:200-206, ledger.py:130-140), mm_bot catches ApiError and skips quote (mm_bot.py:138-142). Per-market exposure cap 100,000 is not the global limiter; funding is. startup currently requeues all open markets (main.py:61-63), so funding plus explicit idempotent backfill will cover existing empty markets. Chosen fix: idempotent bot funding top-up grant covering >50 markets, keep money rules/invariants unchanged; no per-market reserve rewrite. Starting implementation + tests.
- 2026-12-31 mm-quotes executor: implemented mm_bot.BOT_FUNDING_MU=10_000_000 with idempotent ledger ref mm_bot:funding:v1 posted in ensure_bot_account (append-only GRANT, same tx/lock). Added mm_bot.backfill_open_markets selecting OPEN markets missing a bot bid or ask and requoting them; startup lifespan now runs it under leader guard (replaced all-open requote loop). Added SQLite tests for 15-market cap, idempotent empty-book backfill, startup backfill; added Postgres equivalents in test_postgres_g2.py; updated old bot-balance test for one-time funding. Targeted SQLite test_markets: 19 passed; ruff clean.
- 2026-12-31 mm-quotes executor: full verification complete: ruff clean; SQLite mode 110 passed / 31 skipped (all PG fixture skip message); Postgres mode local TEST_DATABASE_URL 141 passed / 0 skipped; new tests: test_mm_bot_quotes_all_open_markets_beyond_old_cap, test_mm_bot_backfill_quotes_empty_open_market_idempotently, test_startup_backfills_pre_existing_open_market, postgres test_postgres_mm_bot_quotes_markets_beyond_old_cap, test_postgres_mm_bot_backfill_empty_open_market_idempotent. Banned-copy grep on src/index.html/public = 0 matches (diff added lines also 0). Diff scope only backend + PROGRESS.md (5 files); untracked user files untouched. Committing locally with message fix(mm): quote all open markets; not pushed, not deployed.
- 2026-12-31 horizons executor: read PROGRESS.md and repo; HEAD e4fb7ba (mm-quotes local commit); untracked user files enasiz-PROGRESS.md and freebuff-chat-2026-12-29T17-49-16.747Z.md left untouched. Mapped backend schema/market/route/seed/startup and frontend App/MarketCard/dictionary/liveData/api/types plus existing tests; fetched live /api/markets to confirm all 25 questions and mapping IDs 1-25. Starting schema + API + backfill + tests implementation.
- 2026-12-31 horizons executor: implemented nullable resolve_at in SQLite + Postgres DDL and idempotent ALTER migrations; read-time short/long bucket (<=14d short, NULL long); admin ISO 8601 future-only validation 422; GET /api/markets resolve_at+bucket and ?bucket=short|long filter with 422 invalid; startup idempotent question-substring backfill only where resolve_at IS NULL (24 rules; market 5 left NULL; market 10 overridden to 2027-12-31; seed markets get dates). Added frontend horizon chips with counts (All/Short-term/Long-term), dictionary EN/AM strings, and card horizon label using existing Addis Night tokens. Added backend/tests/test_horizons.py covering both modes; targeted SQLite 6 passed/2 PG skipped, targeted Postgres 17 passed incl g3 parity; ruff clean. Frontend build: CSS 31.71 kB (6.86 gzip) unchanged, JS 392.78 kB (111.70 gzip) vs baseline 390.41 (111.10); lint only pre-existing useLiveSession.ts:90 warning. Starting full backend verification both modes.
- 2026-12-31 horizons executor: full verification complete: ruff check . clean; SQLite mode 116 passed / 33 skipped (all PG fixture skip message); Postgres mode local TEST_DATABASE_URL 149 passed / 0 skipped. New tests (8): test_market_bucket_boundary_14_days_and_null, test_resolve_at_normalization_rejects_past_and_invalid, test_api_resolve_at_create_filter_and_validation, test_sqlite_migration_idempotent_on_existing_db, test_backfill_only_fills_nulls_and_leaves_unmatched_market, test_startup_backfill_applies_to_pre_existing_markets, test_postgres_migration_idempotent_on_existing_db, test_postgres_horizon_api_filter_startup_backfill_and_validation. Frontend build passed JS 392.78 kB raw/111.70 gzip, CSS 31.71 kB/6.86 gzip; lint only pre-existing useLiveSession.ts:90 warning; banned-copy grep on src/index.html/public 0 matches (diff added lines also 0, including trade). Diff scope backend + frontend + PROGRESS.md only; no nixpacks/deps/mm_bot changes; untracked user files untouched. Committing locally with message feat(markets): short-term and long-term buckets; not pushed, not deployed.
- 2026-12-31 notifications executor: read PROGRESS.md; HEAD 5ce6948 matches; tracked tree clean; untracked user files enasiz-PROGRESS.md and freebuff-chat-*.md left untouched. Mapped schema init paths, resolve_market_tx, matcher, main lifespan leader guard, demo scheduler loop, settings.bot_token. requirements already has httpx==0.29.0 (existing HTTP client), will use it in a worker thread via asyncio.to_thread; no new deps. Starting schema + resolution outbox insert + sender loop + tests (skip optional open-order-cancelled notices: no message template specified, keep simple and state in report).
- 2026-12-31 notifications executor: implemented notifications table + status/created index in both SQLite and Postgres DDL (in init_markets idempotent startup path; PG identity advance); app/notifications.py outbox insert, point formatting, httpx sendMessage plain text, drain_once (batch 20, max 3 attempts, 403 immediate FAILED, errors contained), sender_loop every 10s under LeaderGuard; matcher resolve inserts PENDING rows in same tx for holders shares>0 excluding is_bot/system bot, winners+losers; main starts sender only when BOT_TOKEN set; tests/test_notifications.py + test_postgres_notifications.py added; conftest blocks real Telegram. Running ruff + targeted tests now.
- 2026-12-31 notifications executor: ruff clean; SQLite targeted tests/test_notifications.py 8 passed. Local Postgres 127.0.0.1:55432 reachable; running targeted Postgres notifications test next, then full both-mode gates.
- 2026-12-31 notifications executor: targeted Postgres test_postgres_notifications.py 2 passed; running full ruff + SQLite suite + Postgres suite (0 skips required) before committing.
- 2026-12-31 notifications executor: full SQLite suite 124 passed / 35 skipped (all exact PG fixture skip message); ruff clean. Full Postgres suite 158 passed / 1 failed: existing test_postgres_schema_init_twice_and_concurrently exact table-set assertion missing new notifications table. Updating that assertion to include notifications, then rerunning Postgres suite.
- 2026-12-31 notifications executor: added notifications to existing exact PG schema table-set assertion; targeted PG g1 + notifications tests 16 passed. Rerunning full Postgres suite for final 0-skip count, then final ruff/banned-copy/diff audit + local commit.
- 2026-12-31 notifications executor: final verification complete: ruff check . clean; SQLite mode 124 passed / 35 skipped (all exact PG fixture skip message); Postgres mode local TEST_DATABASE_URL 159 passed / 0 skipped. New tests (10): test_resolution_notifies_holders_including_losers_excluding_bots, test_notification_unique_constraint_blocks_duplicate, test_sender_marks_sent_on_200, test_sender_retries_500_then_marks_failed, test_sender_marks_failed_immediately_on_403, test_resolution_succeeds_with_sender_disabled_or_telegram_down, test_payout_points_formatting, test_notifications_schema_migration_is_idempotent, test_postgres_resolution_notifications_and_unique_constraint, test_postgres_notification_sender_statuses. Banned-copy grep on diff added lines + new files 0 matches; diff scope backend + PROGRESS.md only; no frontend/nixpacks/deps changes; untracked user files untouched. Optional open-order-cancelled notices skipped (no message template specified). Committing locally with message feat(notify): resolution notifications via bot; not pushed, not deployed.
- 2026-12-31 telegram-commands executor: read PROGRESS.md; HEAD ba834d0 matches notifications commit; tracked tree clean; untracked user files enasiz-PROGRESS.md and freebuff-chat-*.md left untouched. Mapped config Settings/load_settings, main lifespan leader guard, markets last price/book helpers, notifications format_points, conftest Telegram block. Plan: new app/telegram_bot.py with webhook route POST /api/telegram/webhook (constant-time secret header check, 403 on mismatch/unset), private-chat-only command parser (/start /markets /balance /help, @botname suffix stripped, unknown pointer), read-only replies via httpx plain text except /start web_app button, startup setWebhook+setMyCommands under LeaderGuard only when BOT_TOKEN+TELEGRAM_WEBHOOK_SECRET+PUBLIC_BASE_URL all set (failure non-fatal), new Settings fields with defaults, tests with mocked Telegram (SQLite + one Postgres).
- 2026-12-31 telegram-commands executor: implemented app/telegram_bot.py (POST /api/telegram/webhook, constant-time X-Telegram-Bot-Api-Secret-Token check 403 on mismatch/unset, private-chat-only command parse with @botname suffix stripped, /start welcome + web_app Open enasiz button, /markets up to 5 open with question + YES percent from last price/book mid, /balance read-only lookup by telegram_id with points formatting, /help 4 lines + command list, unknown pointer, plain-text single sendMessage, non-fatal setWebhook+setMyCommands startup under LeaderGuard when BOT_TOKEN+TELEGRAM_WEBHOOK_SECRET+PUBLIC_BASE_URL all set). Added telegram_webhook_secret/public_base_url Settings defaults + env load; wired routes/startup in main.py; conftest blocks real telegram_bot sends. Adding tests/test_telegram_bot.py (8 SQLite + 1 Postgres, Telegram mocked).
- 2026-12-31 telegram-commands executor: targeted SQLite tests/test_telegram_bot.py 8 passed / 1 skipped (PG fixture skip message); targeted Postgres 9 passed / 0 skipped after fixing expected balance in PG test (999.54 points after order reserve). Full verification: ruff clean; SQLite 132 passed / 36 skipped (all exact PG skip message); Postgres local TEST_DATABASE_URL 168 passed / 0 skipped. New tests (9): test_webhook_secret_auth_403_and_200, test_start_reply_text_and_web_app_button, test_markets_lists_open_only_cap_five_and_empty, test_balance_found_and_not_found, test_help_and_unknown_text_pointer, test_group_chat_ignored_and_botname_suffix_handled, test_webhook_send_failure_still_returns_200, test_startup_registration_env_guard_leader_and_failure, test_postgres_telegram_commands. Banned-copy grep on diff added lines + new files 0 matches; diff scope backend + PROGRESS.md only; no frontend/nixpacks/deps changes; untracked user files untouched. Committing locally with message feat(bot): telegram commands via webhook; not pushed, not deployed.
- 2026-12-31 e-mark-logo executor: read PROGRESS.md; HEAD 9f614c3 (telegram commands local commit); untracked user files enasiz-PROGRESS.md and freebuff-chat-*.md left untouched. User supplied new logo mark at Downloads/App icon@2x.png (1280x1280 RGBA PNG). Current refs: index.html favicon.svg link; Header.tsx diamond span mark; no manifest/other logo refs. Plan: copy mark into public/, update favicon/app icon link + Header logo, keep Addis Night colors unchanged, run npm run build, commit locally only with feat(ui): enasiz e-mark logo.
- 2026-12-31 e-mark-logo executor: copied user mark to public/enasiz-mark.png (1280x1280 PNG, bytes unchanged), removed old public/favicon.svg; index.html now references PNG favicon + apple-touch-icon /enasiz-mark.png; Header.tsx brand mark now img /enasiz-mark.png (h-9 w-9 rounded-control border-gold) replacing diamond spans; Addis Night colors/tokens untouched (src/index.css unchanged). npm run build passed: CSS 31.60 kB (gzip 6.86), JS 392.59 kB (gzip 111.70); dist contains enasiz-mark.png; banned-copy grep on diff added lines 0 matches; no references to old favicon.svg remain; diff scope frontend + PROGRESS.md only; untracked user files untouched. Committing locally with message feat(ui): enasiz e-mark logo; not pushed, not deployed.
- 2027-01-01 admin-panel executor: read PROGRESS.md; HEAD 563b09b (webhook retry local commit), tracked tree clean; untracked user files enasiz-PROGRESS.md + two freebuff-chat-*.md left untouched. Mapped existing admin routes (POST /api/admin/markets, POST /api/admin/markets/{id}/resolve, X-Admin-Key check returns 403/503), public GET /api/markets, App footer/Header, dictionary EN/AM, liveData refresh. Plan: no backend changes; new src/components/AdminPanel.tsx opened from a small footer Admin link; key gate verified against existing create endpoint with an intentionally empty draft (valid key -> 422 validation, no market created; wrong key -> 403) so key stays in component React state only; fetch public markets for stats/open list; create form with question/sources/optional resolve date; open-market resolve YES/NO/VOID with explicit confirm noting payout + bot notifications; EN/AM dictionary strings flagged for native review; then build/lint/banned-copy diff check and local commit only.
- 2027-01-01 admin-panel executor: implemented frontend-only admin mini-panel. Added src/components/AdminPanel.tsx (key gate overlay sheet, stats strip from GET /api/markets, create form, open-market resolve list with YES/NO/VOID + confirm step with payout/bot-notification note), admin API helpers verifyAdminKey/adminCreateMarket/adminResolveMarket in src/lib/api.ts (X-Admin-Key per call, no storage/logging), EN/AM dictionary entries (Amharic flagged native review), small Admin link in App footer opening panel and refreshing live/dashboard after admin changes. No backend/routes/deps/nixpacks changes. Starting build, lint, banned-copy audit and diff review next.
- 2027-01-01 admin-panel executor: verification complete. npm run build passed: CSS 32.26 kB (gzip 6.97), JS 409.52 kB (gzip 115.39) vs baseline CSS 31.60 kB (6.86) / JS 392.59 kB (111.70). npm run lint: only pre-existing src/lib/useLiveSession.ts:90 warning. Banned-copy grep on diff added lines + new AdminPanel.tsx = 0 matches. No backend files touched, so no backend tests/ruff run. Secret/storage audit: admin key only in component React state and per-request X-Admin-Key header; no localStorage/sessionStorage/console logging, no hardcoded key. Diff scope frontend + PROGRESS.md only; untracked user files untouched. Manual checklist (wrong key -> server 401/403 error and panel stays locked; create market appears after refresh/list reload; resolve confirm shows payout + bot notification note) implemented in UI; actual browser/phone visual check at 375px not performed (no browser tooling). Committing locally with message feat(ui): admin mini-panel; not pushed, not deployed.
- 2027-01-01 admin-panel executor: local commit feat(ui): admin mini-panel (5 files: PROGRESS.md, src/App.tsx, src/lib/api.ts, src/locales/dictionary.ts, src/components/AdminPanel.tsx; log updated via amend). Not pushed, not deployed.
