"""Service nội bộ (không mở cổng): đọc Docker API, ghi số liệu theo container ra /stats/containers.json."""
import asyncio
import json
import os
import time

import httpx

OUT = os.environ.get("STATS_FILE", "/stats/containers.json")


async def one(c: httpx.AsyncClient, cid: str, name: str):
    s = (await c.get(f"/containers/{cid}/stats", params={"stream": "false"})).json()
    cpu, pre = s["cpu_stats"], s["precpu_stats"]
    dcpu = cpu["cpu_usage"]["total_usage"] - pre["cpu_usage"]["total_usage"]
    dsys = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
    ncpu = cpu.get("online_cpus") or 1
    cores = dcpu / dsys * ncpu if dsys > 0 else 0.0  # số nhân đang dùng
    m = s["memory_stats"]
    mem = m.get("usage", 0) - m.get("stats", {}).get("inactive_file", 0)
    return {"name": name, "cpu_cores": round(cores, 2), "mem_mb": mem // 2**20}


async def main():
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"),
                                 base_url="http://docker", timeout=15) as c:
        while True:
            try:
                info = (await c.get("/info")).json()
                cs = (await c.get("/containers/json")).json()
                rows = await asyncio.gather(*(one(c, x["Id"], x["Names"][0].lstrip("/")) for x in cs))
                data = {"ts": time.time(), "ncpu": info["NCPU"], "mem_total_mb": info["MemTotal"] // 2**20,
                        "containers": sorted(rows, key=lambda r: -r["mem_mb"])}
                with open(OUT + ".tmp", "w") as f:
                    json.dump(data, f)
                os.replace(OUT + ".tmp", OUT)
            except Exception as e:
                print("collector error:", e, flush=True)
            await asyncio.sleep(2)


asyncio.run(main())
