from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from . import reservations
from .db import get_engine
from .schemas import Hold, Selection, Show

STATIC = Path(__file__).parent / "static"
router = APIRouter(prefix="/api")


async def transaction(request: Request):
    async with request.app.state.engine.begin() as conn:
        yield conn


# Commit before sending success, including when a deferred constraint fails.
DB = Annotated[AsyncConnection, Depends(transaction, scope="function")]


@router.get("/show")
async def seating(db: DB) -> Show:
    return await reservations.show(db)


@router.post(
    "/holds",
    status_code=201,
    responses={
        200: {"model": Hold, "description": "Idempotent replay"},
        409: {"description": "Seat unavailable or key reused for different seats"},
    },
)
async def create_hold(
    selection: Selection,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
    db: DB,
    response: Response,
) -> Hold:
    hold, created = await reservations.reserve(db, selection.seats, key)
    if not created:
        response.status_code = 200
    return hold


@router.get("/holds/{hold_id}")
async def get_hold(hold_id: UUID, db: DB) -> Hold:
    return await reservations.read_hold(db, hold_id)


@router.post("/holds/{hold_id}/confirm")
async def confirm(hold_id: UUID, db: DB) -> Hold:
    return await reservations.finish(db, hold_id, confirm=True)


@router.post("/holds/{hold_id}/cancel")
async def cancel(hold_id: UUID, db: DB) -> Hold:
    return await reservations.finish(db, hold_id, confirm=False)


def create_app(engine: AsyncEngine | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            if engine is None:
                await app.state.engine.dispose()

    app = FastAPI(title="Seatline", version="1.0", lifespan=lifespan)
    app.state.engine = engine if engine is not None else get_engine()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC))

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.exception_handler(reservations.Conflict)
    async def conflict(request, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(reservations.MissingHold)
    async def not_found(request, exc):
        return JSONResponse(status_code=404, content={"detail": "Бронь не найдена"})

    return app
