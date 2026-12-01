"""Arrival screening: sign lots against an approved chart, then honour late
calibration corrections.

A receipt is signed against the chart's review line and the instrument's
current calibration.  When a calibration correction arrives later, every lot
that was accepted with the instrument's earlier calibration is re-judged under
the corrected box; a lot whose worst-case count now exceeds its acceptance
limit is stopped from the correction's ledger entry onward, and is only let go
again after a reverification on a calibrated instrument passes at a calibrated
box.  Corrections and sign-offs are serialized on the instrument row so that
concurrent writes apply in ledger order.
"""
from src.database import pool
from src.domain import screening
from src.enums import ReceiptState, RunState, Verdict
from src.errors import Problem
from src.models import audit, instruments, reviews, runs
from src.schemas.arrivals import (
    CalibrationItem,
    InstrumentItem,
    ReceiptItem,
)

TERMS = ("lightness", "green_red", "blue_yellow")


def _band(bounds, term):
    return (float(bounds[f"{term}_low"]), float(bounds[f"{term}_high"]))


def _box(calibration):
    return {term: _band(calibration, term) for term in TERMS}


def _calibration_item(calibration, instrument_name):
    return CalibrationItem(
        id=calibration["id"],
        instrument_id=calibration["instrument_id"],
        instrument=instrument_name,
        **{f"{term}_{edge}": float(calibration[f"{term}_{edge}"])
           for term in TERMS for edge in ("low", "high")},
        note=calibration["note"],
        posted_at=calibration["posted_at"],
    )


def _instrument_item(row):
    if row["calibration_id"] is None:
        calibration = None
    else:
        calibration = CalibrationItem(
            id=row["calibration_id"],
            instrument_id=row["calibration_instrument_id"],
            instrument=row["name"],
            **{f"{term}_{edge}": float(row[f"{term}_{edge}"])
               for term in TERMS for edge in ("low", "high")},
            note=row["calibration_note"],
            posted_at=row["calibrated_at"],
        )
    return InstrumentItem(id=row["id"], name=row["name"], calibration=calibration)


def _receipt_item(row, instrument_name):
    basis = row["basis"]
    accepted = row["state"] in (ReceiptState.ACCEPTED, ReceiptState.RELEASED)
    return ReceiptItem(
        id=row["id"], run_id=row["run_id"], dataset_id=row["dataset_id"],
        instrument_id=row["instrument_id"],
        # The readback names the instrument that signed the lot, even after a
        # reverification moved the receipt onto another instrument's pair.
        instrument=basis.get("instrument") or instrument_name,
        calibration_id=row["basis"].get("calibration_id", row["calibration_id"]),
        acceptance_limit=row["acceptance_limit"],
        out_of_line_count=row["out_of_line_count"], observation_count=row["observation_count"],
        state=row["state"], accepted=accepted,
        basis=basis, held=row["held"], reverification=row["reverification"],
        created_at=row["created_at"], held_at=row["held_at"], released_at=row["released_at"],
    )


def _judge(rows, model, calibration):
    return screening.worst_case(rows, model, _box(calibration))


def _approved_chart(conn, run_id, dataset_id):
    run = runs.retrieve(conn, run_id, lock=True)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    if run["dataset_id"] != dataset_id:
        raise Problem(422, "run_dataset_mismatch", "The run does not belong to this observation batch.")
    if run["state"] != RunState.SUCCEEDED:
        raise Problem(409, "chart_not_published", "Screening requires an approved color chart.")
    review = reviews.retrieve(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "chart_not_published", "Screening requires an approved color chart.")
    try:
        model = screening.chart_model(run["report"])
    except ValueError as error:
        raise Problem(422, "chart_model_missing", str(error)) from None
    return run, model


def _lot_rows(conn, dataset_id, observation_ids):
    from src.models import datasets

    dataset = datasets.retrieve(conn, dataset_id)
    if dataset is None:
        raise Problem(404, "dataset_missing", "Observation batch was not found.")
    available = {row["id"]: row for row in dataset["rows"]}
    if observation_ids is None:
        return list(dataset["rows"])
    unknown = [identifier for identifier in observation_ids if identifier not in available]
    if unknown:
        raise Problem(422, "unknown_observations", f"IDs not in this batch: {', '.join(unknown)}.")
    if len(set(observation_ids)) != len(observation_ids):
        raise Problem(422, "duplicate_observations", "Observation IDs must be unique within a lot.")
    return [available[identifier] for identifier in observation_ids]


def record_calibration(data, actor_id):
    try:
        data.bands()
    except ValueError as error:
        raise Problem(422, "invalid_calibration", str(error)) from None
    with pool.connection() as conn:
        instrument = instruments.get_or_create(conn, data.instrument)
        # The instrument row serializes calibration entry against sign-offs and
        # reverifications, so concurrent corrections apply in ledger order.
        conn.execute("SELECT id FROM instruments WHERE id=%s FOR UPDATE", (instrument["id"],))
        calibration = instruments.record_calibration(conn, instrument["id"], data, actor_id)
        retracted = _apply_correction(conn, instrument, calibration, actor_id)
        audit.record(conn, actor_id, "calibration.recorded", instrument["id"],
                     {"calibration_id": calibration["id"], "instrument": instrument["name"],
                      "held": retracted})
        item = _calibration_item(calibration, instrument["name"])
    return {"calibration": item, "held_receipts": retracted}


def _apply_correction(conn, instrument, calibration, actor_id):
    """Re-judge lots resting on older calibrations; stop the ones now over the line."""
    held_receipts = []
    earlier = instruments.active_on(conn, instrument["id"], calibration["id"])
    model_cache = {}
    dataset_cache = {}
    for receipt in earlier:
        run = runs.retrieve(conn, receipt["run_id"])
        if run is None or run["state"] != RunState.SUCCEEDED or run["report"] is None:
            continue
        try:
            if receipt["run_id"] not in model_cache:
                model_cache[receipt["run_id"]] = screening.chart_model(run["report"])
            model = model_cache[receipt["run_id"]]
        except ValueError:
            continue
        lot_ids = receipt["basis"].get("observation_ids") or []
        if receipt["dataset_id"] not in dataset_cache:
            dataset_cache[receipt["dataset_id"]] = conn.execute(
                "SELECT rows FROM datasets WHERE id=%s", (receipt["dataset_id"],),
            ).fetchone()
        dataset_row = dataset_cache[receipt["dataset_id"]]
        if dataset_row is None:
            continue
        available = {row["id"]: row for row in dataset_row["rows"]}
        rows = [available[identifier] for identifier in lot_ids if identifier in available]
        if not rows:
            continue
        judgement = screening.worst_case(rows, model, _box(calibration))
        judgement["observation_ids"] = lot_ids
        if judgement["out_of_line_count"] > receipt["acceptance_limit"]:
            stopped = instruments.hold(conn, receipt["id"], judgement)
            if stopped:
                held_receipts.append(stopped["id"])
                audit.record(conn, actor_id, "receipt.held", receipt["id"],
                             {"calibration_id": calibration["id"],
                              "out_of_line_count": judgement["out_of_line_count"],
                              "acceptance_limit": receipt["acceptance_limit"],
                              "from_state": receipt["state"]})
    return held_receipts


def sign(data, actor_id):
    with pool.connection() as conn:
        instrument = instruments.get_or_create(conn, data.instrument)
        conn.execute("SELECT id FROM instruments WHERE id=%s FOR UPDATE", (instrument["id"],))
        latest = conn.execute(
            "SELECT * FROM calibrations WHERE instrument_id=%s ORDER BY id DESC LIMIT 1",
            (instrument["id"],),
        ).fetchone()
        if latest is None:
            raise Problem(409, "instrument_uncalibrated",
                          "Record a calibration for this instrument before signing receipts.")
        run, model = _approved_chart(conn, data.run_id, data.dataset_id)
        rows = _lot_rows(conn, data.dataset_id, data.observation_ids)
        lot_ids = data.observation_ids or [row["id"] for row in rows]
        judgement = _judge(rows, model, latest)
        judgement["observation_ids"] = lot_ids
        judgement["instrument"] = instrument["name"]
        judgement["calibration_id"] = latest["id"]
        judgement["bounds"] = _box(latest)
        judgement["acceptance_limit"] = data.acceptance_limit
        judgement["accepted"] = judgement["out_of_line_count"] <= data.acceptance_limit
        if not judgement["accepted"]:
            raise Problem(
                409, "acceptance_limit_exceeded",
                "The worst-case out-of-line count exceeds the signing limit; do not receive this lot.",
            )
        receipt = instruments.insert_receipt(
            conn, data.run_id, data.dataset_id, instrument["id"], latest["id"],
            data.acceptance_limit, judgement, actor_id,
        )
        audit.record(conn, actor_id, "receipt.signed", receipt["id"],
                     {"run_id": str(data.run_id), "out_of_line_count": judgement["out_of_line_count"],
                      "acceptance_limit": data.acceptance_limit})
    return _receipt_item(receipt, instrument["name"])


def reverify(receipt_id, data, actor_id):
    with pool.connection() as conn:
        instrument = instruments.get_or_create(conn, data.instrument)
        conn.execute("SELECT id FROM instruments WHERE id=%s FOR UPDATE", (instrument["id"],))
        receipt = instruments.retrieve_receipt(conn, receipt_id, lock=True)
        if receipt is None:
            raise Problem(404, "receipt_missing", "Receipt was not found.")
        if receipt["state"] == ReceiptState.RELEASED:
            return _receipt_item(receipt, instrument["name"])
        if receipt["state"] != ReceiptState.HELD:
            raise Problem(409, "receipt_not_held", "Only a stopped receipt can be reverified.")
        latest = conn.execute(
            "SELECT * FROM calibrations WHERE instrument_id=%s ORDER BY id DESC LIMIT 1",
            (instrument["id"],),
        ).fetchone()
        if latest is None:
            raise Problem(409, "instrument_uncalibrated",
                          "Record a calibration for the reverification instrument first.")
        run = runs.retrieve(conn, receipt["run_id"])
        if run is None or run["state"] != RunState.SUCCEEDED:
            raise Problem(409, "chart_not_published", "The receipt's chart is no longer published.")
        model = screening.chart_model(run["report"])
        dataset_row = conn.execute(
            "SELECT rows FROM datasets WHERE id=%s", (receipt["dataset_id"],),
        ).fetchone()
        available = {row["id"]: row for row in dataset_row["rows"]}
        lot_ids = receipt["basis"].get("observation_ids") or []
        rows = [available[identifier] for identifier in lot_ids if identifier in available]
        judgement = screening.worst_case(rows, model, _box(latest))
        judgement["observation_ids"] = lot_ids
        judgement["instrument"] = instrument["name"]
        judgement["calibration_id"] = latest["id"]
        judgement["bounds"] = _box(latest)
        judgement["acceptance_limit"] = receipt["acceptance_limit"]
        judgement["accepted"] = judgement["out_of_line_count"] <= receipt["acceptance_limit"]
        judgement["signed_basis"] = receipt["basis"]
        if not judgement["accepted"]:
            audit.record(conn, actor_id, "receipt.reverification_failed", receipt_id,
                         {"out_of_line_count": judgement["out_of_line_count"],
                          "acceptance_limit": receipt["acceptance_limit"]})
            raise Problem(409, "reverification_failed",
                          "The reverified lot still exceeds the acceptance limit.")
        released = instruments.release(conn, receipt_id, judgement, instrument["id"], latest["id"])
        audit.record(conn, actor_id, "receipt.released", receipt_id,
                     {"instrument": instrument["name"], "calibration_id": latest["id"],
                      "out_of_line_count": judgement["out_of_line_count"]})
        name = instrument["name"]
    return _receipt_item(released, name)


def read_receipt(receipt_id):
    with pool.connection() as conn:
        receipt = instruments.retrieve_receipt(conn, receipt_id)
        if receipt is None:
            raise Problem(404, "receipt_missing", "Receipt was not found.")
        instrument = instruments.retrieve(conn, receipt["instrument_id"])
    return _receipt_item(receipt, instrument["name"])


def list_receipts(state, instrument_id, limit, offset):
    with pool.connection() as conn:
        rows = instruments.recent(conn, state.value if state else None, instrument_id, limit, offset)
        names = {}
        items = []
        for row in rows:
            if row["instrument_id"] not in names:
                names[row["instrument_id"]] = instruments.retrieve(conn, row["instrument_id"])
            items.append(_receipt_item(row, names[row["instrument_id"]]["name"]))
        return items

def list_instruments(limit, offset):
    with pool.connection() as conn:
        return [_instrument_item(row) for row in instruments.latest(conn, limit, offset)]


def list_calibrations(instrument_id, limit, offset):
    with pool.connection() as conn:
        instrument = instruments.retrieve(conn, instrument_id)
        if instrument is None:
            raise Problem(404, "instrument_missing", "Instrument was not found.")
        rows = instruments.calibrations_for(conn, instrument_id, limit, offset)
    return [_calibration_item(row, instrument["name"]) for row in rows]
