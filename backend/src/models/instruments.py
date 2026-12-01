from psycopg.types.json import Jsonb


def get_or_create(conn, name):
    row = conn.execute(
        "INSERT INTO instruments(name) VALUES (%s) ON CONFLICT(name) DO NOTHING RETURNING id, name",
        (name,),
    ).fetchone()
    if row:
        return row
    return conn.execute("SELECT id, name FROM instruments WHERE name=%s", (name,)).fetchone()


def retrieve(conn, instrument_id):
    return conn.execute("SELECT id, name FROM instruments WHERE id=%s", (instrument_id,)).fetchone()


def latest(conn, limit, offset):
    return conn.execute(
        "SELECT i.id, i.name, i.created_at, "
        "c.id AS calibration_id, c.instrument_id AS calibration_instrument_id, "
        "c.posted_at AS calibrated_at, c.note AS calibration_note, "
        "c.lightness_low, c.lightness_high, c.green_red_low, c.green_red_high, "
        "c.blue_yellow_low, c.blue_yellow_high "
        "FROM instruments i "
        "LEFT JOIN LATERAL (SELECT * FROM calibrations WHERE instrument_id=i.id "
        "ORDER BY id DESC LIMIT 1) c ON true "
        "ORDER BY i.id LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def calibration(conn, calibration_id):
    return conn.execute("SELECT * FROM calibrations WHERE id=%s", (calibration_id,)).fetchone()


def record_calibration(conn, instrument_id, data, actor_id):
    return conn.execute(
        """INSERT INTO calibrations(instrument_id, lightness_low, lightness_high,
            green_red_low, green_red_high, blue_yellow_low, blue_yellow_high, note, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (instrument_id, data.lightness.low, data.lightness.high,
         data.green_red.low, data.green_red.high,
         data.blue_yellow.low, data.blue_yellow.high, data.note, actor_id),
    ).fetchone()


def calibrations_for(conn, instrument_id, limit, offset):
    return conn.execute(
        "SELECT * FROM calibrations WHERE instrument_id=%s ORDER BY id DESC LIMIT %s OFFSET %s",
        (instrument_id, limit, offset),
    ).fetchall()


# --- receipts ---------------------------------------------------------------

SUMMARY = (
    "id, run_id, dataset_id, instrument_id, calibration_id, acceptance_limit, "
    "out_of_line_count, observation_count, state, basis, held, reverification, "
    "created_by, created_at, held_at, released_at"
)


def insert_receipt(conn, run_id, dataset_id, instrument_id, calibration_id, acceptance_limit,
                   judgement, actor_id):
    return conn.execute(
        f"""INSERT INTO receipts(run_id, dataset_id, instrument_id, calibration_id,
            acceptance_limit, out_of_line_count, observation_count, state, basis, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {SUMMARY}""",
        (run_id, dataset_id, instrument_id, calibration_id, acceptance_limit,
         judgement["out_of_line_count"], judgement["observation_count"], "accepted",
         Jsonb(judgement), actor_id),
    ).fetchone()


def retrieve_receipt(conn, receipt_id, lock=False):
    statement = f"SELECT {SUMMARY} FROM receipts WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (receipt_id,)).fetchone()


def recent(conn, state, instrument_id, limit, offset):
    clauses, args = [], []
    if state is not None:
        clauses.append("state=%s")
        args.append(state)
    if instrument_id is not None:
        clauses.append("instrument_id=%s")
        args.append(instrument_id)
    query = f"SELECT {SUMMARY} FROM receipts"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    return conn.execute(query + " ORDER BY id DESC LIMIT %s OFFSET %s", (*args, limit, offset)).fetchall()


def active_on(conn, instrument_id, before_calibration_id):
    """Receipts still resting on an older calibration of this instrument.

    ``instrument_id``/``calibration_id`` name the pair a receipt currently rests
    on: the signing pair until a reverification moves it.  A released lot is
    therefore re-judged by corrections to the instrument that reverified it, not
    by later corrections to the instrument that first signed it.
    """
    return conn.execute(
        f"""SELECT {SUMMARY} FROM receipts
        WHERE instrument_id=%s AND calibration_id<%s AND state IN ('accepted','released')
        ORDER BY id FOR UPDATE""",
        (instrument_id, before_calibration_id),
    ).fetchall()


def accept(conn, receipt_id, judgement, calibration_id, acceptance_limit):
    return conn.execute(
        f"""UPDATE receipts SET state='accepted', basis=%s, calibration_id=%s, acceptance_limit=%s,
        out_of_line_count=%s, observation_count=%s, held=NULL, held_at=NULL
        WHERE id=%s AND state='held' RETURNING {SUMMARY}""",
        (Jsonb(judgement), calibration_id, acceptance_limit, judgement["out_of_line_count"],
         judgement["observation_count"], receipt_id),
    ).fetchone()


def hold(conn, receipt_id, judgement):
    """Stop a signing or shipping receipt; the signing basis is left untouched."""
    return conn.execute(
        f"""UPDATE receipts SET state='held', held=%s, held_at=now()
        WHERE id=%s AND state IN ('accepted','released') RETURNING {SUMMARY}""",
        (Jsonb(judgement), receipt_id),
    ).fetchone()


def release(conn, receipt_id, judgement, instrument_id, calibration_id):
    """Reverification passed on a calibrated instrument: the receipt rests on its pair."""
    return conn.execute(
        f"""UPDATE receipts SET state='released', reverification=%s, instrument_id=%s,
        calibration_id=%s, released_at=now()
        WHERE id=%s AND state='held' RETURNING {SUMMARY}""",
        (Jsonb(judgement), instrument_id, calibration_id, receipt_id),
    ).fetchone()
