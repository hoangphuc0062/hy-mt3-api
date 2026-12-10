# đo thẳng llama-server từ trong container api (bỏ qua rate limit và cache)
import asyncio, time, httpx
async def main():
    async with httpx.AsyncClient(base_url="http://llama:8080", timeout=300) as c:
        for conc, n in ((1, 8), (4, 32), (16, 64), (32, 128), (64, 256)):
            sem = asyncio.Semaphore(conc)
            async def one(i):
                async with sem:
                    t = time.perf_counter()
                    r = await c.post("/v1/chat/completions", json={"max_tokens": 200, "temperature": 0.7, "messages": [{"role": "user", "content": f"Translate the following text into Vietnamese. Note that you should **only output the translated result without any additional explanation**:\n\nOrder {i}: the weather is really nice today, so we decided to walk to the park and have lunch there."}]})
                    return time.perf_counter() - t, r.json()["usage"]
            t0 = time.perf_counter()
            res = await asyncio.gather(*(one(i) for i in range(n)))
            dt = time.perf_counter() - t0
            lat = sorted(x for x, _ in res)
            print(f"conc={conc} req/s={n/dt:.1f} out_tok/s={sum(u['completion_tokens'] for _, u in res)/dt:.0f} p50={lat[n//2]:.2f}s in={res[0][1]['prompt_tokens']} out={res[0][1]['completion_tokens']}")
asyncio.run(main())
