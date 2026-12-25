"""Orchestrate: start server pinned to 2 CPUs (taskset -c 0,1, simulating
a 2C box), run concurrency sweep per endpoint style and worker count,
sample server RSS, write results.json.

Memory: the 4G cap is not hard-enforced (no cgroup permission in this
environment); instead peak RSS is measured and compared against 4G.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

PY = sys.executable
CONCURRENCIES = [1, 5, 10, 20, 50]


def rss_mb(pid: int) -> float:
    total = 0.0
    pids = [pid]
    try:
        children = subprocess.check_output(["pgrep", "-P", str(pid)], text=True).split()
        pids += [int(c) for c in children]
    except subprocess.CalledProcessError:
        pass
    for p in pids:
        try:
            for line in open(f"/proc/{p}/status"):
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) / 1024
        except FileNotFoundError:
            pass
    return round(total, 1)


def start_server(workers: int) -> subprocess.Popen:
    cmd = ["taskset", "-c", "0,1", PY, "-m", "uvicorn", "server:app",
           "--host", "127.0.0.1", "--port", "8123", "--workers", str(workers),
           "--log-level", "warning"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen("http://127.0.0.1:8123/health", timeout=1)
            return proc
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("server did not start")


def bench(endpoint: str, concurrency: int) -> dict:
    out = subprocess.check_output(
        [PY, "bench.py", endpoint, str(concurrency)], text=True, timeout=300)
    return json.loads(out.strip().splitlines()[-1])


def main():
    results = []
    # 1 worker: three endpoint styles
    proc = start_server(1)
    try:
        idle_rss = rss_mb(proc.pid)
        print(f"1 worker idle RSS {idle_rss} MB")
        for endpoint in ["async", "sync", "blocking"]:
            for c in CONCURRENCIES:
                r = bench(endpoint, c)
                r["workers"] = 1
                r["server_rss_mb"] = rss_mb(proc.pid)
                results.append(r)
                print(r, flush=True)
    finally:
        proc.terminate(); proc.wait()
    # 2 workers: async only (the recommended style)
    proc = start_server(2)
    try:
        print(f"2 workers idle RSS {rss_mb(proc.pid)} MB")
        for c in CONCURRENCIES:
            r = bench("async", c)
            r["workers"] = 2
            r["server_rss_mb"] = rss_mb(proc.pid)
            results.append(r)
            print(r, flush=True)
    finally:
        proc.terminate(); proc.wait()
    json.dump(results, open("results.json", "w"), ensure_ascii=False, indent=2)
    print("written results.json")


if __name__ == "__main__":
    main()
