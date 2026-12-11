import asyncio
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from backend import FieldBackend
from interruption import TurnGuard
from server import app


def test_turn_guard_monotonic_fencing():
    guard = TurnGuard(session_id="test-session")
    g1, t1 = guard.new_turn()
    assert g1 == 1
    assert not guard.is_stale(g1)

    t0 = time.perf_counter()
    g2, t2 = guard.invalidate()
    fence_ms = (time.perf_counter() - t0) * 1000

    assert g2 == 2
    assert t1 != t2
    assert guard.fence(g1) is True
    assert guard.fence(g2) is False
    assert guard.had_interruption is True
    assert fence_ms < 5.0


def test_backend_cooperative_cancellation():
    async def run_cancel():
        backend = FieldBackend(delay_s=4.0, fast_delay_s=0.01)
        t0 = time.perf_counter()
        task = asyncio.create_task(backend.lookup_part_status("9911"))
        await asyncio.sleep(0.03)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 250.0

    asyncio.run(run_cancel())


def test_http_endpoints_and_metric_flattening(tmp_path, monkeypatch):
    import logging_utils
    import server

    temp_log = tmp_path / "events.jsonl"
    monkeypatch.setattr(logging_utils, "LOG_PATH", temp_log)
    monkeypatch.setattr(server, "LOG_PATH", temp_log)

    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True

    post = client.post(
        "/client-metrics",
        json={
            "event": "client_playback_started",
            "browser_epoch_ms": 1700000000000,
            "details": {"turn_id": "turn-abc-123", "generation": 2},
        },
    )
    assert post.status_code == 200

    latest = client.get("/metrics/latest?n=5").json()["events"]
    assert len(latest) == 1
    assert latest[0]["turn_id"] == "turn-abc-123"
    assert latest[0]["generation"] == 2
    assert latest[0]["source"] == "browser"


def test_websocket_barge_in_protocol():
    client = TestClient(app)
    with client.websocket_connect("/ws/voice") as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        state = ws.receive_json()
        assert state == {"type": "state", "state": "listening"}

        ws.send_json({"type": "barge_in"})
        ack = ws.receive_json()
        assert ack["type"] == "interrupt_ack"
        assert ack["generation"] == 2
        post_state = ws.receive_json()
        assert post_state == {"type": "state", "state": "listening"}
        