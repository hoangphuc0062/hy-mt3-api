import asyncio
import hmac
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import settings
from .languages import LANGS
from .monitor import router as monitor_router
from .languages import resolve
from .prompts import build_prompt


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(base_url=settings.llama_url, timeout=settings.timeout)
    yield
    await app.state.http.aclose()


app = FastAPI(title="Hy-MT3-7B Translation API", version="1.0.0", lifespan=lifespan)
app.include_router(monitor_router)


def key_ok(*candidates: str) -> bool:
    return not settings.api_key or any(
        hmac.compare_digest(c.encode(), settings.api_key.encode()) for c in candidates if c)


async def require_key(authorization: str = Header(default=""), x_api_key: str = Header(default="")):
    if not key_ok(x_api_key, authorization.removeprefix("Bearer ")):
        raise HTTPException(401, "API key không hợp lệ")


# Giới hạn tần suất theo IP thật (Cloudflare gửi CF-Connecting-IP). Chỉ áp cho endpoint dịch.
_hits: dict[str, deque] = defaultdict(deque)


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    p = request.url.path
    if settings.rate_limit_per_min and request.method == "POST" and (p == "/translate" or p.startswith("/v1/")):
        ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
        q, now = _hits[ip], time.monotonic()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= settings.rate_limit_per_min:
            return JSONResponse({"error": "Too many requests"}, status_code=429, headers={"Retry-After": "10"})
        q.append(now)
    return await call_next(request)


# llama-server mặc định có số slot hữu hạn; giới hạn đồng thời cho batch
_sem = asyncio.Semaphore(4)


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    target_lang: str = Field(description="Mã (vi, en, zh...) hoặc tên đầy đủ (Vietnamese)")
    glossary: dict[str, str] | None = Field(default=None, description="Thuật ngữ: {nguồn: đích}")
    style: str | None = None
    chinese_prompt: bool = False
    temperature: float | None = None
    max_tokens: int | None = None
    html: bool = False
    diverse: bool = False  # lấy mẫu rộng hơn, dùng cho alternatives


class TranslateResponse(BaseModel):
    translation: str
    target_lang: str


class BatchRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=32)
    target_lang: str
    glossary: dict[str, str] | None = None


async def _translate(req: TranslateRequest) -> str:
    prompt = build_prompt(req.text, req.target_lang, zh_prompt=req.chinese_prompt,
                          glossary=req.glossary, style=req.style, html=req.html)
    payload = {
        "messages": [{"role": "user", "content": prompt}],  # model không dùng system prompt
        "temperature": req.temperature if req.temperature is not None else settings.temperature,
        "top_p": 0.95 if req.diverse else settings.top_p,
        "top_k": 80 if req.diverse else settings.top_k,
        "repeat_penalty": settings.repetition_penalty,
        "max_tokens": req.max_tokens or settings.max_tokens,
    }
    async with _sem:
        try:
            r = await app.state.http.post("/v1/chat/completions", json=payload)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"llama-server lỗi: {e}")
    return r.json()["choices"][0]["message"]["content"].strip()


@app.get("/health")
async def health():
    try:
        r = await app.state.http.get("/health")
        return {"api": "ok", "model": r.json().get("status", "unknown")}
    except httpx.HTTPError:
        raise HTTPException(503, "model chưa sẵn sàng")


@app.get("/v1/languages")
async def languages():
    return {code: en for code, (en, _) in LANGS.items()}


@app.post("/v1/translate", response_model=TranslateResponse, dependencies=[Depends(require_key)])
async def translate(req: TranslateRequest):
    return TranslateResponse(translation=await _translate(req), target_lang=req.target_lang)


@app.post("/v1/translate/batch", dependencies=[Depends(require_key)])
async def translate_batch(req: BatchRequest):
    outs = await asyncio.gather(*(
        _translate(TranslateRequest(text=t, target_lang=req.target_lang, glossary=req.glossary))
        for t in req.texts))
    return {"translations": outs, "target_lang": req.target_lang}


# ---------------------------------------------------------------------------
# Endpoint tương thích LibreTranslate: POST /translate, GET /languages
# ---------------------------------------------------------------------------
LT_LANGS = {"en": "English", "ja": "Japanese", "vi": "Vietnamese"}
MAX_ALTERNATIVES = 5


class LTRequest(BaseModel):
    q: str | list[str]
    source: str = "auto"
    target: str
    format: str = "text"
    alternatives: int = Field(default=0, ge=0)
    api_key: str = ""


def _lt_error(status: int, msg: str):
    return JSONResponse({"error": msg}, status_code=status)


async def _lt_one(text: str, target: str, html: bool, n_alt: int) -> tuple[str, list[str]]:
    main_task = _translate(TranslateRequest(text=text, target_lang=target, html=html))
    # alternatives: lấy mẫu thêm ở nhiệt độ cao rồi loại trùng với bản chính
    alt_tasks = [_translate(TranslateRequest(text=text, target_lang=target, html=html, temperature=1.3, diverse=True))
                 for _ in range(n_alt * 2)]  # lấy dư vì nhiều mẫu trùng bản chính
    main, *alts = await asyncio.gather(main_task, *alt_tasks)
    seen, out = {main.casefold()}, []
    for a in alts:
        if a.casefold() not in seen:
            seen.add(a.casefold())
            out.append(a)
    return main, out[:n_alt]


@app.post("/translate")
async def lt_translate(req: LTRequest, authorization: str = Header(default=""), x_api_key: str = Header(default="")):
    if not key_ok(req.api_key, x_api_key, authorization.removeprefix("Bearer ")):
        return _lt_error(403, "Invalid API key")
    if req.target not in LT_LANGS:
        return _lt_error(400, f"{req.target} is not supported (en, ja, vi)")
    if req.source != "auto" and req.source not in LT_LANGS:
        return _lt_error(400, f"{req.source} is not supported (en, ja, vi, auto)")
    if req.format not in ("text", "html"):
        return _lt_error(400, "format must be 'text' or 'html'")
    if req.source == req.target:
        return _lt_error(400, "source and target must differ")
    texts = [req.q] if isinstance(req.q, str) else req.q
    if not texts or any(not t.strip() for t in texts):
        return _lt_error(400, "Invalid request: missing q parameter")
    n_alt = min(req.alternatives, MAX_ALTERNATIVES)
    if len(texts) > 32 or (n_alt and len(texts) > 8):
        return _lt_error(400, "Too many texts (max 32, or 8 when alternatives > 0)")
    if any(len(t) > settings.max_chars for t in texts):
        return _lt_error(400, f"Text too long (max {settings.max_chars} characters)")
    res = await asyncio.gather(*(_lt_one(t, req.target, req.format == "html", n_alt) for t in texts))
    if isinstance(req.q, str):
        main, alts = res[0]
        return {"translatedText": main, "alternatives": alts}
    return {"translatedText": [m for m, _ in res], "alternatives": [a for _, a in res]}


@app.get("/languages")
async def lt_languages():
    return [{"code": c, "name": n, "targets": [t for t in LT_LANGS if t != c]} for c, n in LT_LANGS.items()]
