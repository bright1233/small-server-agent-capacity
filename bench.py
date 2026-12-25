"""Load test: fire N concurrent streaming requests, measure TTFT / total / throughput.

Usage: python bench.py <endpoint> <concurrency> [requests]
Prints one JSON line.
"""
import asyncio
import json
import statistics
import sys
import time

import httpx

BASE = "http://127.0.0.1:8123"


async def one(client: httpx.AsyncClient, endpoint: str, idx: int) -> dict:
    start = time.perf_counter()
    ttft = None
    tokens = 0
    try:
        async with client.stream("GET", f"{BASE}/chat/{endpoint}",
                                 params={"session_id": f"s{idx}"}, timeout=60) as r:
            async for line in r.aiter_lines():
                if line.startswith("data:") and "[DONE]" not in line:
                    if ttft is None:
                        ttft = time.perf_counter() - start
                    tokens += 1
        return {"ttft": ttft, "total": time.perf_counter() - start,
                "tokens": tokens, "error": None}
    except Exception as e:  # noqa: BLE001
        return {"ttft": ttft, "total": time.perf_counter() - start,
                "tokens": tokens, "error": type(e).__name__}


async def main():
    endpoint = sys.argv[1]
    concurrency = int(sys.argv[2])
    total_reqs = int(sys.argv[3]) if len(sys.argv) > 3 else concurrency * 2
    sem = asyncio.Semaphore(concurrency)

    async def guarded(client, idx):
        async with sem:
            return await one(client, endpoint, idx)

    async with httpx.AsyncClient(trust_env=False, limits=httpx.Limits(max_connections=200)) as client:
        t0 = time.perf_counter()
        results = await asyncio.gather(*[guarded(client, i) for i in range(total_reqs)])
        wall = time.perf_counter() - t0

    ok = [r for r in results if not r["error"] and r["tokens"] == 20]
    ttfts = sorted(r["ttft"] for r in ok)
    totals = sorted(r["total"] for r in ok)

    def pct(xs, p):
        return round(xs[min(len(xs) - 1, int(len(xs) * p))] * 1000) if xs else None

    print(json.dumps({
        "endpoint": endpoint, "concurrency": concurrency, "requests": total_reqs,
        "ok": len(ok), "errors": total_reqs - len(ok),
        "wall_s": round(wall, 2),
        "throughput_req_s": round(len(ok) / wall, 2),
        "ttft_ms_p50": pct(ttfts, 0.5), "ttft_ms_p95": pct(ttfts, 0.95),
        "total_ms_p50": pct(totals, 0.5), "total_ms_p95": pct(totals, 0.95),
    }))


if __name__ == "__main__":
    asyncio.run(main())
