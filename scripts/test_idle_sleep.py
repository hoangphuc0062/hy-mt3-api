# kiểm tra ngủ/đánh thức của llama-server (--sleep-idle-seconds), kể cả khi có request đồng thời.
# IDLE phải khớp giá trị server đang chạy. Chỉ chạy khi không có traffic thật. Xem SPEC-idle-sleep.md.
import asyncio, json, os, time, httpx

URL = os.environ.get("LLAMA_URL", "http://llama:8080")
IDLE = int(os.environ.get("IDLE", os.environ.get("IDLE_SLEEP_SECONDS", "300")))
LONG_TOKENS = int(os.environ.get("LONG_TOKENS", "2000"))  # request dài phải chạy lâu hơn IDLE


def body(n, **extra):
    return {"max_tokens": n, "messages": [{"role": "user", "content": "Translate into Vietnamese: Hello."}], **extra}


async def asleep(c):
    return (await c.get("/props")).raise_for_status().json()["is_sleeping"]


async def wait_sleep(c):
    """Chờ model ngủ, vừa chờ vừa poll /health, /metrics: nếu poll tính là hoạt động thì sẽ không bao giờ ngủ."""
    t = time.perf_counter()
    while not await asleep(c):
        assert time.perf_counter() - t < IDLE + 15, "không ngủ sau thời gian idle"
        (await c.get("/health")).raise_for_status()
        (await c.get("/metrics")).raise_for_status()
        await asyncio.sleep(min(1, IDLE / 5))
    return time.perf_counter() - t


async def timed(c, n):
    t = time.perf_counter()
    r = await c.post("/v1/chat/completions", json=body(n))
    assert r.status_code == 200, f"{r.status_code} {r.text[:200]}"
    assert r.json()["usage"]["completion_tokens"] > 0
    return time.perf_counter() - t


async def main():
    async with httpx.AsyncClient(base_url=URL, timeout=600) as c:
        await timed(c, 4)
        assert not await asleep(c)
        after = await wait_sleep(c)
        assert after >= IDLE - 1.5, f"ngủ quá sớm ({after:.1f}s)"
        print(f"OK ngủ sau {after:.1f}s dù vẫn poll /health, /metrics")

        for path in ("/health", "/metrics", "/props", "/v1/models"):
            (await c.get(path)).raise_for_status()
        assert await asleep(c)
        print("OK endpoint giám sát trả 200 và không đánh thức")

        wake = asyncio.gather(*(timed(c, 4) for _ in range(4)))
        await asyncio.sleep(0.2)
        t = time.perf_counter()
        (await c.get("/health")).raise_for_status()
        health = time.perf_counter() - t
        lat = await wake
        assert not await asleep(c)
        print(f"OK 4 request đồng thời lúc đang ngủ đều 200, {min(lat):.2f}-{max(lat):.2f}s; "
              f"/health lúc đang nạp: {health:.2f}s")
        print(f"   request khi đã thức: {await timed(c, 4):.2f}s")

        await wait_sleep(c)
        t, done = time.perf_counter(), False
        async with c.stream("POST", "/v1/chat/completions",
                            json=body(LONG_TOKENS, stream=True, ignore_eos=True)) as r:
            assert r.status_code == 200
            next_check = 0
            async for line in r.aiter_lines():
                done = done or line == "data: [DONE]"
                if not done and time.perf_counter() > next_check:
                    assert not await asleep(c), "bị ngủ khi stream đang chạy"
                    next_check = time.perf_counter() + 1
        dur = time.perf_counter() - t
        assert done, "stream bị cắt"
        assert dur > IDLE + 2, f"stream chỉ {dur:.1f}s, chưa đủ để kiểm tra: tăng LONG_TOKENS"
        print(f"OK stream {dur:.1f}s (> idle {IDLE}s) không bị ngủ giữa chừng")

        # request không stream cũng phải được bảo vệ
        t = time.perf_counter()
        task = asyncio.create_task(c.post("/v1/chat/completions", json=body(LONG_TOKENS, ignore_eos=True)))
        while not task.done():
            await asyncio.sleep(1)
            if not task.done():
                assert not await asleep(c), "bị ngủ khi request đang chạy"
        assert task.result().status_code == 200
        dur = time.perf_counter() - t
        assert dur > IDLE + 2, f"request chỉ {dur:.1f}s, tăng LONG_TOKENS"
        print(f"OK request thường {dur:.1f}s (> idle {IDLE}s) không bị ngủ giữa chừng")

        print(f"OK ngủ lại sau {await wait_sleep(c):.1f}s")


asyncio.run(main())
