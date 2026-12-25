"""Mock Agent service: SSE streaming + simulated model latency + session state.

Three endpoint styles under identical workload:
  /chat/async   async def + asyncio.sleep   (correct async)
  /chat/sync    def + time.sleep            (Starlette threadpool)
  /chat/blocking async def + time.sleep     (anti-pattern: blocks event loop)

Workload per request: TOKENS streamed tokens, TOKEN_INTERVAL apart
(mock model generation), plus a small CPU cost per token (hash chain,
simulating tokenization / context assembly / JSON handling) and a
session-history append (in-memory state, like a naive Agent server).
"""
import asyncio
import hashlib
import os
import time

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

TOKENS = int(os.getenv("TOKENS", "20"))
TOKEN_INTERVAL = float(os.getenv("TOKEN_INTERVAL", "0.05"))  # 50ms/token
CPU_ROUNDS = int(os.getenv("CPU_ROUNDS", "200"))  # hash rounds per token

app = FastAPI()
sessions: dict[str, list[str]] = {}


def cpu_work(seed: str) -> str:
    h = seed.encode()
    for _ in range(CPU_ROUNDS):
        h = hashlib.sha256(h).digest()
    return h.hex()[:8]


def record(session_id: str, text: str) -> None:
    sessions.setdefault(session_id, []).append(text)


@app.get("/health")
async def health():
    return {"ok": True, "sessions": len(sessions)}


@app.get("/chat/async")
async def chat_async(session_id: str = "s"):
    async def gen():
        for i in range(TOKENS):
            await asyncio.sleep(TOKEN_INTERVAL)
            tok = cpu_work(f"{session_id}-{i}")
            record(session_id, tok)
            yield f"data: {tok}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/chat/sync")
def chat_sync(session_id: str = "s"):
    def gen():
        for i in range(TOKENS):
            time.sleep(TOKEN_INTERVAL)
            tok = cpu_work(f"{session_id}-{i}")
            record(session_id, tok)
            yield f"data: {tok}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/chat/blocking")
async def chat_blocking(session_id: str = "s"):
    async def gen():
        for i in range(TOKENS):
            time.sleep(TOKEN_INTERVAL)  # blocks the whole event loop
            tok = cpu_work(f"{session_id}-{i}")
            record(session_id, tok)
            yield f"data: {tok}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
