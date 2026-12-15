from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import json
import os
import time
import uuid

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from interruption import TurnGuard
from logging_utils import LOG_PATH, log_event
from pipeline import VoicePipeline


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not os.getenv("PYTEST_CURRENT_TEST"):
        settings.validate()
    yield


app = FastAPI(title="Dispatch Voice Server", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["content-type"],
)


async def transcribe_groq(audio_bytes: bytes, mime: str) -> tuple[str, float]:
    t0 = time.perf_counter()
    ext = "webm" if "webm" in mime else "wav"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            data={"model": "whisper-large-v3-turbo", "language": "en", "response_format": "json"},
            files={"file": (f"speech.{ext}", audio_bytes, mime)},
        )
        resp.raise_for_status()
        text = resp.json().get("text", "").strip()
        if text.lower().strip(".!?") in {"", "you", "thank you", "thanks for watching", "to the world"}:
            return "", time.perf_counter() - t0
    return text, time.perf_counter() - t0


@app.get("/provider")
def provider():
    return settings.public_info()


@app.get("/health")
def health():
    return {"ok": True, "provider": settings.public_info()}


@app.get("/clock")
def clock():
    return {"server_epoch_ms": time.time() * 1000}


@app.get("/metrics/latest")
def latest_metrics(n: int = 100):
    n = max(1, min(n, 300))
    if not LOG_PATH.exists():
        return {"events": []}
    events = []
    for line in LOG_PATH.read_text(encoding="utf-8").splitlines()[-n:]:
        if line.strip():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return {"events": events}


@app.post("/client-metrics")
def client_metrics(payload: dict):
    if not isinstance(payload, dict) or not payload.get("event"):
        raise HTTPException(status_code=400, detail="event is required")

    details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
    turn_id = payload.get("turn_id") or details.get("turn_id") or "client"

    extra = {
        k: v
        for k, v in {**details, **payload}.items()
        if k not in {"event", "turn_id", "details", "timestamp", "ts"}
    }
    extra["source"] = "browser"
    log_event(turn_id, payload["event"], **extra)
    return {"ok": True}


@app.websocket("/ws/voice")
async def voice_ws(ws: WebSocket):
    await ws.accept()
    session_id = str(uuid.uuid4())
    guard = TurnGuard(session_id=session_id)
    gen, turn_id = guard.new_turn()
    active_task: asyncio.Task | None = None

    async def send_json(msg: dict) -> None:
        try:
            await ws.send_text(json.dumps(msg))
        except Exception:
            pass

    pipeline = VoicePipeline(guard=guard, send_json=send_json)
    log_event(turn_id, "session_started", session_id=session_id, generation=gen, **settings.public_info())
    await send_json({"type": "ready", "session_id": session_id, "provider": settings.public_info()})
    await send_json({"type": "state", "state": "listening"})

    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            mtype = msg.get("type")

            if mtype == "barge_in":
                old_gen = guard.snapshot()
                new_gen, new_turn = guard.invalidate()
                if active_task and not active_task.done():
                    active_task.cancel()
                log_event(
                    new_turn,
                    "barge_in_detected",
                    session_id=session_id,
                    previous_generation=old_gen,
                    generation=new_gen,
                )
                await send_json({"type": "interrupt_ack", "turn_id": new_turn, "generation": new_gen})
                await send_json({"type": "state", "state": "listening"})

            elif mtype == "transcript":
                text = (msg.get("text") or "").strip()
                if not text:
                    continue
                if active_task and not active_task.done():
                    guard.invalidate()
                    active_task.cancel()
                active_task = asyncio.create_task(pipeline.handle_user_text(text, stt_delay_s=0.01))

            elif mtype == "audio":
                b64 = msg.get("data") or ""
                mime = msg.get("mime") or "audio/webm"
                if not b64 or not settings.groq_api_key:
                    continue
                audio_bytes = base64.b64decode(b64)
                if len(audio_bytes) < 800:
                    continue
                text, stt_delay = await transcribe_groq(audio_bytes, mime)
                if text:
                    if active_task and not active_task.done():
                        guard.invalidate()
                        active_task.cancel()
                    active_task = asyncio.create_task(pipeline.handle_user_text(text, stt_delay_s=stt_delay))

    except (WebSocketDisconnect, RuntimeError):
        if active_task and not active_task.done():
            active_task.cancel()


if __name__ == "__main__":
    import uvicorn

    settings.validate()
    uvicorn.run(app, host="0.0.0.0", port=settings.server_port)