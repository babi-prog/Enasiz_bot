from __future__ import annotations

import asyncio
import random

from app import invariants
from app.db import init_schema, run_tx
from app.errors import ApiError
from app.ledger import create_account_tx
from app.markets import create_market_tx, init_markets_schema
from app.matcher import Matcher

SEED = 123456
TOTAL_COMMANDS = 5000
CHECK_EVERY = 100


def test_seeded_random_5000_commands_with_invariants(tmp_path) -> None:
    db = str(tmp_path / "random.db")
    init_schema(db)
    init_markets_schema(db)
    accounts = [create_account_tx(3000 + i, db_path=db).id for i in range(8)]

    def new_market() -> int:
        m = run_tx(
            lambda c: create_market_tx(c, "Random market?", "src A", "src B"), db_path=db
        )
        return int(m["id"])

    rng = random.Random(SEED)
    prices = list(range(10, 1000, 10))

    open_markets: list[int] = [new_market(), new_market()]
    placed_orders: list[tuple[int, int, int]] = []  # (order_id, account_id, market_id)
    stats = {"place_ok": 0, "place_rej": 0, "cancel_ok": 0, "cancel_rej": 0, "resolve": 0,
             "fills": 0, "replays": 0}

    async def run() -> None:
        nonlocal recent_place
        matcher = Matcher(db, mm_bot_id=None)
        await matcher.start()
        try:
            for i in range(1, TOTAL_COMMANDS + 1):
                roll = rng.random()
                if roll < 0.55 or not placed_orders:
                    # PLACE (about 10% replay a previous client_order_id)
                    aid = accounts[rng.randrange(len(accounts))]
                    mid = open_markets[rng.randrange(len(open_markets))]
                    outcome = rng.choice(["YES", "NO"])
                    action = rng.choice(["BUY", "SELL"])
                    price = rng.choice(prices)
                    qty = rng.randint(1, 20)
                    replay = False
                    if recent_place and rng.random() < 0.10:
                        replay = True
                        # Replay the most recent payload; sometimes alter qty to force 409.
                        aid, mid, outcome, action, price, qty, cid = recent_place
                        if rng.random() < 0.05:
                            qty = qty + 1
                    else:
                        cid = f"c{i}"
                    try:
                        res = await matcher.submit(
                            "PLACE",
                            account_id=aid,
                            market_id=mid,
                            client_order_id=cid,
                            outcome=outcome,
                            action=action,
                            price_mu=price,
                            qty=qty,
                        )
                        if replay:
                            stats["replays"] += 1
                        else:
                            stats["place_ok"] += 1
                            order = res["order"]
                            placed_orders.append((order["id"], aid, mid))
                            recent_place = (aid, mid, outcome, action, price, qty, cid)
                            stats["fills"] += len(res.get("fills", []))
                    except ApiError:
                        stats["place_rej"] += 1
                elif roll < 0.995:
                    # CANCEL (mostly recent orders; some duplicates / wrong owners / closed markets)
                    window = placed_orders[-150:]
                    oid, owner, pmid = window[rng.randrange(len(window))]
                    if rng.random() < 0.05:
                        owner = accounts[(accounts.index(owner) + 1) % len(accounts)]
                    try:
                        res = await matcher.submit(
                            "CANCEL", account_id=owner, order_id=oid, market_id=pmid
                        )
                        if res.get("cancelled"):
                            stats["cancel_ok"] += 1
                        else:
                            stats["cancel_rej"] += 1
                    except ApiError:
                        stats["cancel_rej"] += 1
                else:
                    # RESOLVE, then open a fresh market so later commands have somewhere to go.
                    mid = open_markets[rng.randrange(len(open_markets))]
                    resolution = rng.choice(["YES", "NO", "VOID"])
                    res = await matcher.submit(
                        "RESOLVE", market_id=mid, resolution=resolution
                    )
                    if res.get("resolved"):
                        stats["resolve"] += 1
                        open_markets.remove(mid)
                    open_markets.append(await asyncio.to_thread(new_market))

                if i % CHECK_EVERY == 0:
                    problems = invariants.check(db)
                    assert problems == [], f"invariants at command {i}: {problems[:5]}"

            for mid in list(open_markets):
                res = await matcher.submit(
                    "RESOLVE", market_id=mid, resolution=rng.choice(["YES", "NO", "VOID"])
                )
                assert res["resolved"] is True
        finally:
            await matcher.stop()

    recent_place: tuple = ()
    asyncio.run(run())
    assert invariants.check(db) == []
    assert stats["place_ok"] > 1000
    assert stats["fills"] > 100
    assert stats["cancel_ok"] > 100
    assert stats["resolve"] >= 10
    assert stats["place_rej"] > 0
    print("random stats:", stats)
