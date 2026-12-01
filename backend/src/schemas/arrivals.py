from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


ObservationId = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")]
InstrumentName = Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[^/\\]+$")]


class DeviationBand(BaseModel):
    """One calibration term: the deviation is bounded by ``low`` and ``high``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    low: float = Field(ge=-64, le=64)
    high: float = Field(ge=-64, le=64)


class CalibrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    instrument: InstrumentName
    lightness: DeviationBand
    green_red: DeviationBand
    blue_yellow: DeviationBand
    note: str = Field("", max_length=280)

    def bands(self):
        for term in ("lightness", "green_red", "blue_yellow"):
            band = getattr(self, term)
            if band.low > band.high:
                raise ValueError(f"{term} deviation low must not exceed high.")


class CalibrationItem(BaseModel):
    id: int
    instrument_id: int
    instrument: str
    lightness_low: float
    lightness_high: float
    green_red_low: float
    green_red_high: float
    blue_yellow_low: float
    blue_yellow_high: float
    note: str
    posted_at: datetime


class InstrumentItem(BaseModel):
    id: int
    name: str
    calibration: CalibrationItem | None


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    dataset_id: UUID
    instrument: InstrumentName
    acceptance_limit: int = Field(ge=0, le=5000)
    # The lot's chips; omitted means the whole observation batch.
    observation_ids: list[ObservationId] | None = Field(default=None, max_length=5000)


class ReceiptItem(BaseModel):
    id: int
    run_id: UUID
    dataset_id: UUID
    instrument_id: int
    instrument: str
    calibration_id: int
    acceptance_limit: int
    out_of_line_count: int
    observation_count: int
    state: str
    accepted: bool
    basis: dict[str, Any]
    held: dict[str, Any] | None
    reverification: dict[str, Any] | None
    created_at: datetime
    held_at: datetime | None
    released_at: datetime | None


class ReverificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument: InstrumentName
    note: str = Field("", max_length=280)
