from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.cache import write_allowed
from src.enums import ReceiptState, Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.arrivals import (
    CalibrationInput,
    CalibrationItem,
    InstrumentItem,
    ReceiptInput,
    ReceiptItem,
    ReverificationInput,
)
from src.services import arrivals


router = APIRouter(tags=["Arrival screening"])


@router.post("/calibrations", status_code=201)
def record_calibration(data: CalibrationInput, user=Depends(require(Role.ANALYST))):
    """Record a calibration correction and stop the lots it now puts over the line."""
    if not write_allowed(f"calibration:{user['id']}", 30):
        raise Problem(429, "calibration_limited", "Calibration quota reached.")
    return arrivals.record_calibration(data, user["id"])


@router.get("/instruments", response_model=list[InstrumentItem])
def list_instruments(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return arrivals.list_instruments(limit, offset)


@router.get("/instruments/{instrument_id}/calibrations", response_model=list[CalibrationItem])
def list_calibrations(
    instrument_id: int,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    """List an instrument's calibration records, newest first."""
    return arrivals.list_calibrations(instrument_id, limit, offset)


@router.post("/receipts", response_model=ReceiptItem, status_code=201)
def sign_receipt(data: ReceiptInput, user=Depends(require(Role.ANALYST))):
    """Sign a delivery lot against an approved chart and the instrument's calibration."""
    if not write_allowed(f"receipt:{user['id']}", 30):
        raise Problem(429, "receipt_limited", "Signing quota reached.")
    return arrivals.sign(data, user["id"])


@router.get("/receipts", response_model=list[ReceiptItem])
def list_receipts(
    state: ReceiptState | None = None,
    instrument_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return arrivals.list_receipts(state, instrument_id, limit, offset)


@router.get("/receipts/{receipt_id}", response_model=ReceiptItem)
def read_receipt(receipt_id: int, _user=Depends(current_user)):
    """Read a receipt back; a held receipt keeps its original count and basis."""
    return arrivals.read_receipt(receipt_id)


@router.post("/receipts/{receipt_id}/reverify", response_model=ReceiptItem)
def reverify(receipt_id: int, data: ReverificationInput, user=Depends(require(Role.ANALYST))):
    """Release a stopped lot after a calibrated instrument's reverification passes."""
    if not write_allowed(f"reverify:{user['id']}", 30):
        raise Problem(429, "reverify_limited", "Reverification quota reached.")
    return arrivals.reverify(receipt_id, data, user["id"])
