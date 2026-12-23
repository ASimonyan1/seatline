from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

SeatId = Annotated[str, Field(pattern=r"^[A-F]([1-9]|10)$")]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seats: list[SeatId] = Field(min_length=1, max_length=6)

    @field_validator("seats")
    @classmethod
    def normalize(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("Места не должны повторяться")
        return sorted(ids)


class Hold(BaseModel):
    id: UUID
    seats: list[str]
    total: int
    expires_at: datetime
    status: Literal["held", "expired", "confirmed", "cancelled"]


class Seat(BaseModel):
    id: str
    price: int
    status: Literal["free", "held", "sold"]


class Show(BaseModel):
    title: str
    venue: str
    starts_at: datetime
    server_time: datetime
    hold_seconds: int
    seats: list[Seat]
