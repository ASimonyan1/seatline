"""PostgreSQL transactions. All state changes serialize on the same seat rows."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from .schemas import Hold, Show

HOLD_SECONDS = 90


class Conflict(Exception):
    pass


class MissingHold(Exception):
    pass


async def show(conn: AsyncConnection) -> Show:
    # A single snapshot for both the countdown clock and every seat.
    rows = (
        (
            await conn.execute(
                text("""
        SELECT s.id, s.price, p.starts_at, statement_timestamp() AS server_time,
            CASE WHEN h.status = 'confirmed' THEN 'sold'
                 WHEN h.status = 'held' AND h.expires_at > statement_timestamp() THEN 'held'
                 ELSE 'free' END AS status
        FROM seats s CROSS JOIN performance p LEFT JOIN holds h ON s.hold_id = h.id
        ORDER BY left(s.id, 1), substring(s.id from 2)::int
    """)
            )
        )
        .mappings()
        .all()
    )
    return Show(
        title="Ночной джаз",
        venue="Зал «Орбита»",
        starts_at=rows[0].starts_at,
        server_time=rows[0].server_time,
        hold_seconds=HOLD_SECONDS,
        seats=rows,
    )


async def read_hold(conn: AsyncConnection, hold_id: UUID) -> Hold:
    row = (
        (
            await conn.execute(
                text("""
        SELECT id, seats, total, expires_at,
            CASE WHEN status = 'held' AND expires_at <= statement_timestamp()
                 THEN 'expired' ELSE status END AS status
        FROM holds WHERE id = :id
    """),
                {"id": hold_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise MissingHold
    return Hold.model_validate(row)


async def lock_seats(conn: AsyncConnection, seats: list[str]) -> datetime:
    # Order is independent of request order. Read the clock *after* waiting.
    result = await conn.execute(
        text("""
        SELECT id FROM seats WHERE id = ANY(:ids) ORDER BY id FOR UPDATE
    """),
        {"ids": seats},
    )
    if len(result.all()) != len(seats):
        raise Conflict("Неизвестное место")
    return await conn.scalar(text("SELECT clock_timestamp()"))


async def reserve(conn: AsyncConnection, seats: list[str], key: UUID) -> tuple[Hold, bool]:
    # The same key may arrive with disjoint seats. A hash collision only adds a wait:
    # the lookup and the unique constraint still compare the complete UUID.
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": str(key)}
    )
    existing = await conn.scalar(
        text("SELECT id FROM holds WHERE request_key = :key"), {"key": key}
    )
    if existing is not None:
        previous = await read_hold(conn, existing)
        if previous.seats != seats:
            raise Conflict("Этот ключ уже использован для другого набора мест")
        return previous, False

    now = await lock_seats(conn, seats)
    # Separate statement under READ COMMITTED: see the winner of any lock wait.
    row = (
        await conn.execute(
            text("""
        SELECT sum(s.price) AS total, bool_or(
            h.status = 'confirmed' OR (h.status = 'held' AND h.expires_at > :now)
        ) AS taken
        FROM seats s LEFT JOIN holds h ON h.id = s.hold_id WHERE s.id = ANY(:ids)
    """),
            {"ids": seats, "now": now},
        )
    ).one()
    if row.taken:
        raise Conflict("Одно или несколько мест уже заняты")
    hold = Hold(
        id=uuid4(),
        seats=seats,
        total=row.total,
        status="held",
        expires_at=now + timedelta(seconds=HOLD_SECONDS),
    )
    await conn.execute(
        text("""
        INSERT INTO holds(id, request_key, seats, total, expires_at, status)
        VALUES (:id, :key, :seats, :total, :expires_at, :status)
    """),
        {**hold.model_dump(), "key": key},
    )
    await conn.execute(
        text("UPDATE seats SET hold_id = :id WHERE id = ANY(:seats)"),
        {"id": hold.id, "seats": seats},
    )
    return hold, True


async def finish(conn: AsyncConnection, hold_id: UUID, *, confirm: bool) -> Hold:
    target = "confirmed" if confirm else "cancelled"
    hold = await read_hold(conn, hold_id)
    if hold.status == target:
        return hold
    # Seat membership is immutable. Status and deadline must be checked again under lock.
    await lock_seats(conn, hold.seats)
    current = await read_hold(conn, hold_id)
    if current.status == target:
        return current
    if current.status != "held":
        raise Conflict("Бронь истекла или уже завершена")
    await conn.execute(
        text("UPDATE holds SET status = :status WHERE id = :id"), {"status": target, "id": hold_id}
    )
    return current.model_copy(update={"status": target})
