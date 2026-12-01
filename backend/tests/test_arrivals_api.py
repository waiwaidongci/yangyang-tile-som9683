"""End-to-end arrival screening against a live PostgreSQL database.

Skipped unless ``TEST_DATABASE_URL`` points at a disposable database; the
compose stack or a local cluster works.
"""
import asyncio
import os
import uuid

import fakeredis
import httpx
import pytest

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL to run database-backed arrival tests.",
)


@pytest.fixture(scope="module", autouse=True)
def database():
    os.environ.setdefault("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    os.environ.setdefault("JWT_SECRET", "x" * 40)
    os.environ.setdefault("DEMO_PASSWORD", "Local-tile-2026!")
    os.environ["SEED_DEMO"] = "true"

    import src.cache as cache
    cache.client = fakeredis.FakeStrictRedis()
    cache.write_allowed = lambda *args, **kwargs: True

    from src.database import migrate, pool
    from scripts.seed_demo import seed

    pool.open(wait=True)
    migrate()
    try:
        seed()
    except Exception:
        pass
    yield
    pool.close()


class Session:
    """Thin synchronous wrapper over the ASGI app."""

    def __init__(self):
        self._client = httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://test")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        asyncio.run(self._client.aclose())

    def request(self, method, path, **kwargs):
        return asyncio.run(self._client.request(method, path, **kwargs))

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)


def _app():
    from src.app import app
    return app


def login(client, user):
    token = client.post("/api/auth/login", json={"username": user, "password": "Local-tile-2026!"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def approved_chart(client, analyst, reviewer):
    dataset_id = client.get("/api/mosaic-color-chips", headers=analyst).json()[0]["id"]
    run_id = client.post("/api/runs", json={"dataset_id": dataset_id}, headers=analyst).json()["id"]
    from src.worker import process_one
    process_one()
    client.put(f"/api/runs/{run_id}/review", json={"verdict": "approve", "note": "approved for screening"}, headers=reviewer)
    return dataset_id, run_id


def calibrate(client, analyst, name, width, note=""):
    payload = {"instrument": name, "note": note}
    for term in ("lightness", "green_red", "blue_yellow"):
        payload[term] = {"low": -width, "high": width}
    return client.post("/api/calibrations", json=payload, headers=analyst)


def test_sign_hold_release_lifecycle():
    with Session() as client:
        analyst = login(client, "analyst")
        reviewer = login(client, "reviewer")
        dataset_id, run_id = approved_chart(client, analyst, reviewer)
        instrument = f"probe-{uuid.uuid4().hex[:8]}"
        calibrate(client, analyst, instrument, 0.5)
        ids = [f"tile-som-{i:03d}" for i in range(1, 21)]
        receipt = client.post("/api/receipts", headers=analyst, json={
            "run_id": run_id, "dataset_id": dataset_id, "instrument": instrument,
            "acceptance_limit": 2, "observation_ids": ids,
        })
        assert receipt.status_code == 201, receipt.text
        body = receipt.json()
        assert body["out_of_line_count"] <= 2
        assert body["state"] == "accepted"
        original = body["out_of_line_count"]

        correction = calibrate(client, analyst, instrument, 3, note="late correction")
        assert correction.status_code == 201
        assert body["id"] in correction.json()["held_receipts"]

        readback = client.get(f"/api/receipts/{body['id']}", headers=analyst).json()
        assert readback["state"] == "held"
        assert readback["out_of_line_count"] == original
        assert readback["basis"]["out_of_line_count"] == original
        assert readback["held"]["out_of_line_count"] > readback["acceptance_limit"]

        uncalibrated = client.post(f"/api/receipts/{body['id']}/reverify",
                                   json={"instrument": f"fresh-{uuid.uuid4().hex[:8]}"}, headers=analyst)
        assert uncalibrated.status_code == 409
        assert uncalibrated.json()["code"] == "instrument_uncalibrated"

        other = f"fresh-{uuid.uuid4().hex[:8]}"
        calibrate(client, analyst, other, 0.5)
        released = client.post(f"/api/receipts/{body['id']}/reverify",
                               json={"instrument": other, "note": "rechecked"}, headers=analyst)
        assert released.status_code == 200, released.text
        final = released.json()
        assert final["state"] == "released"
        assert final["instrument"] == instrument
        assert final["out_of_line_count"] == original


def test_signing_above_limit_is_refused():
    with Session() as client:
        analyst = login(client, "analyst")
        reviewer = login(client, "reviewer")
        dataset_id, run_id = approved_chart(client, analyst, reviewer)
        instrument = f"probe-{uuid.uuid4().hex[:8]}"
        calibrate(client, analyst, instrument, 3)
        ids = [f"tile-som-{i:03d}" for i in range(1, 21)]
        refused = client.post("/api/receipts", headers=analyst, json={
            "run_id": run_id, "dataset_id": dataset_id, "instrument": instrument,
            "acceptance_limit": 0, "observation_ids": ids,
        })
        assert refused.status_code == 409
        assert refused.json()["code"] == "acceptance_limit_exceeded"


def test_signing_requires_calibration():
    with Session() as client:
        analyst = login(client, "analyst")
        dataset_id = client.get("/api/mosaic-color-chips", headers=analyst).json()[0]["id"]
        instrument = f"probe-{uuid.uuid4().hex[:8]}"
        uncalibrated = client.post("/api/receipts", headers=analyst, json={
            "run_id": str(uuid.uuid4()), "dataset_id": dataset_id, "instrument": instrument,
            "acceptance_limit": 1,
        })
        assert uncalibrated.status_code == 409
        assert uncalibrated.json()["code"] == "instrument_uncalibrated"
