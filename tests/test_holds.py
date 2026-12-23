"""HTTP contract and contention tests against PostgreSQL."""

import asyncio
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import text


async def reserve(client, *seats, key=None):
    return await client.post(
        "/api/holds",
        headers={"Idempotency-Key": str(key or uuid4())},
        json={"seats": seats},
    )


async def seat_states(client):
    show = (await client.get("/api/show")).json()
    return {seat["id"]: seat["status"] for seat in show["seats"]}


async def race(*requests):
    return await asyncio.wait_for(asyncio.gather(*requests), timeout=15)


async def test_prices_and_hold_clock(client):
    show = (await client.get("/api/show")).json()
    prices = {s["id"]: s["price"] for s in show["seats"]}
    assert prices == {
        f"{row}{n}": price
        for row, price in zip("ABCDEF", (3200, 3200, 2400, 2400, 1600, 1600), strict=True)
        for n in range(1, 11)
    }
    assert all(s["status"] == "free" for s in show["seats"])
    assert show["hold_seconds"] == 90

    seats = ["A1", "B10", "C4", "D6", "E7", "F2"]
    response = await reserve(client, *seats)
    assert response.status_code == 201
    hold = response.json()
    assert sorted(hold["seats"]) == seats
    assert hold["total"] == 14400
    assert hold["status"] == "held"
    before = datetime.fromisoformat(show["server_time"])
    after = datetime.fromisoformat((await client.get("/api/show")).json()["server_time"])
    deadline = datetime.fromisoformat(hold["expires_at"])
    assert (deadline - after).total_seconds() <= 90 <= (deadline - before).total_seconds()


@pytest.mark.parametrize(
    "seats",
    [[], ["A1", "A1"], ["A1", "Z1"], ["A0"], ["A11"], [f"B{i}" for i in range(1, 8)]],
)
async def test_invalid_selection_leaves_map_untouched(client, seats):
    assert (await reserve(client, *seats)).status_code == 422
    assert set((await seat_states(client)).values()) == {"free"}


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": "not-a-uuid"}])
async def test_requires_valid_idempotency_key(client, headers):
    response = await client.post("/api/holds", headers=headers, json={"seats": ["C2"]})
    assert response.status_code == 422


async def test_unknown_hold(client):
    path = f"/api/holds/{uuid4()}"
    assert (await client.get(path)).status_code == 404
    assert (await client.post(f"{path}/cancel")).status_code == 404
    assert (await client.post(f"{path}/confirm")).status_code == 404


async def test_concurrent_retries_get_one_id_and_one_deadline(client):
    key = uuid4()
    retries = [("C2", "C3"), ("C3", "C2")] * 4
    results = await race(*(reserve(client, *seats, key=key) for seats in retries))
    assert sorted(r.status_code for r in results) == [200] * 7 + [201]
    assert all(r.json() == results[0].json() for r in results)


async def test_same_key_cannot_create_two_different_holds(client):
    key = uuid4()
    results = await race(reserve(client, "B1", key=key), reserve(client, "B2", key=key))
    assert sorted(r.status_code for r in results) == [201, 409]
    held = next(r.json()["seats"] for r in results if r.status_code == 201)
    states = await seat_states(client)
    assert [s for s, status in states.items() if status == "held"] == held


async def test_overlapping_groups_acquire_all_or_nothing(client):
    groups = [["A1", "A2", "A3"], ["A4", "A3", "A2"]]
    results = await race(*(reserve(client, *seats) for seats in groups))
    assert sorted(r.status_code for r in results) == [201, 409]
    winner = next(i for i, r in enumerate(results) if r.status_code == 201)
    states = await seat_states(client)
    assert {s for s, status in states.items() if status == "held"} == set(groups[winner])


async def test_only_one_buyer_wins_the_same_seat(client):
    results = await race(*(reserve(client, "F10") for _ in range(12)))
    assert sorted(r.status_code for r in results) == [201] + [409] * 11
    winner = next(r.json() for r in results if r.status_code == 201)
    assert (await client.post(f"/api/holds/{winner['id']}/confirm")).status_code == 200
    assert (await reserve(client, "F9", "F10")).status_code == 409
    states = await seat_states(client)
    assert states["F10"] == "sold"
    assert states["F9"] == "free"


async def test_confirm_and_cancel_have_one_winner(client):
    hold = (await reserve(client, "C8")).json()
    path = f"/api/holds/{hold['id']}"
    confirm, cancel = await race(client.post(f"{path}/confirm"), client.post(f"{path}/cancel"))
    assert sorted([confirm.status_code, cancel.status_code]) == [200, 409]
    expected = ("confirmed", "sold") if confirm.status_code == 200 else ("cancelled", "free")
    assert (await client.get(path)).json()["status"] == expected[0]
    assert (await seat_states(client))["C8"] == expected[1]


@pytest.mark.parametrize(
    ("action", "status", "seat_status"),
    [("confirm", "confirmed", "sold"), ("cancel", "cancelled", "free")],
)
async def test_retries_after_final_transition(client, action, status, seat_status):
    key = uuid4()
    hold = (await reserve(client, "E1", key=key)).json()
    path = f"/api/holds/{hold['id']}"
    final = {**hold, "status": status}
    for _ in range(2):
        response = await client.post(f"{path}/{action}")
        assert response.status_code == 200
        assert response.json() == final
    assert (await client.get(path)).json() == final
    assert (await reserve(client, "E1", key=key)).json() == final
    assert (await seat_states(client))["E1"] == seat_status


async def test_confirm_rechecks_expiry_after_waiting_for_seat_lock(client, engine):
    hold = (await reserve(client, "D4")).json()
    path = f"/api/holds/{hold['id']}"
    blocked = text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_locks
            WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
        )
    """)
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with engine.begin() as blocker:
            await blocker.execute(text("SELECT id FROM seats WHERE id = 'D4' FOR UPDATE"))
            confirm = tasks.create_task(client.post(f"{path}/confirm"))
            while not await blocker.scalar(blocked):
                assert not confirm.done(), "Confirmation bypassed the seat lock"
                await asyncio.sleep(0.01)
            # Place the deadline between the request's initial read and lock acquisition.
            await blocker.execute(text("UPDATE holds SET expires_at = clock_timestamp()"))
    assert confirm.result().status_code == 409
    assert (await client.get(path)).json()["status"] == "expired"
    assert (await seat_states(client))["D4"] == "free"


async def test_expired_hold_cannot_touch_a_new_reservation(client, engine):
    key = uuid4()
    hold = (await reserve(client, "B2", "B3", key=key)).json()
    path = f"/api/holds/{hold['id']}"
    # Move the only deadline into the past without a wall-clock sleep.
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE holds SET expires_at = now() - interval '1 second'"))
    # Reclaim directly, without relying on a GET or background job to release seats.
    assert (await reserve(client, "B2")).status_code == 201
    assert (await client.get(path)).json()["status"] == "expired"
    assert (await client.post(f"{path}/confirm")).status_code == 409
    assert (await client.post(f"{path}/cancel")).status_code == 409
    replay = await reserve(client, "B2", "B3", key=key)
    assert replay.status_code == 200
    assert replay.json()["id"] == hold["id"]
    assert replay.json()["status"] == "expired"
    states = await seat_states(client)
    assert states["B2"] == "held"
    assert states["B3"] == "free"
