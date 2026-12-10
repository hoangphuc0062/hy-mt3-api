import asyncio
import glob
import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import time
from collections import OrderedDict, defaultdict, deque
from contextlib import asynccontextmanager

import httpx
import redis.asyncio as redis
from fastapi import Depends, FastAPI, HTTPException, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from .config import settings
from .languages import LANGS
from .monitor import router as monitor_router
from .languages import resolve
from .prompts import build_prompt

logger = logging.getLogger("uvicorn.error")


class DailyFile(logging.FileHandler):
    """Mỗi ngày một file <log_dir>/YYYY-MM-DD.log, giữ 30 file mới nhất."""

    def __init__(self, log_dir: str):
        self.dir = os.path.abspath(log_dir)
        os.makedirs(self.dir, exist_ok=True)
        super().__init__(self._today(), encoding="utf-8", delay=True)

    def _today(self) -> str:
        return os.path.join(self.dir, time.strftime("%Y-%m-%d.log"))

    def emit(self, record):
        if self.baseFilename != self._today():  # sang ngày mới
            self.close()
            self.baseFilename = self._today()
            for old in sorted(glob.glob(os.path.join(self.dir, "????-??-??.log")))[:-29]:
                os.remove(old)
        super().emit(record)


class ReadableFormatter(logging.Formatter):
    def format(self, record):
        level = {"WARNING": "WARNING", "ERROR": "ERROR", "CRITICAL": "ERROR"}.get(record.levelname, "OK")
        if record.name == "uvicorn.access":
            ip, method, path, _, status = record.args
            level = "ERROR" if status >= 400 else "OK"
            msg = f"REQUEST  {status}  {method} {path}  (từ {ip.rsplit(':', 1)[0]})"
        else:
            msg = record.getMessage()
            if record.exc_info:
                msg += "\n" + self.formatException(record.exc_info)
        return f"{self.formatTime(record, '%H:%M:%S')}  {level:<8}  {msg}"


def _skip_healthcheck(record) -> bool:
    return not (record.name == "uvicorn.access" and record.args[2] == "/health" and record.args[4] == 200)


def setup_file_logging(log_dir: str) -> None:
    # Thêm handler file cho log uvicorn (console giữ nguyên); gọi nhiều lần vẫn chỉ có một handler
    if not log_dir:
        return
    loggers = [logging.getLogger(n) for n in ("uvicorn.error", "uvicorn.access")]
    if any(getattr(h, "dir", None) == os.path.abspath(log_dir) for lg in loggers for h in lg.handlers):
        return
    handler = DailyFile(log_dir)
    handler.setFormatter(ReadableFormatter())
    handler.addFilter(_skip_healthcheck)
    for lg in loggers:
        lg.setLevel(logging.INFO)  # log gọi model là INFO; không đặt thì root (WARNING) sẽ nuốt
        lg.addHandler(handler)


setup_file_logging(settings.log_dir)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # retries=2: chỉ retry khi lỗi kết nối (không retry timeout hay lỗi HTTP)
    app.state.http = httpx.AsyncClient(base_url=settings.llama_url, timeout=settings.timeout,
                                       transport=httpx.AsyncHTTPTransport(retries=2))
    yield
    await app.state.http.aclose()


DESCRIPTION = """
API dịch máy chạy model Hy-MT3-7B.

* **/v1/…**: API chính, nhận mọi mã ngôn ngữ trong `GET /v1/languages`.
* **/translate**, **/languages**: tương thích LibreTranslate, chỉ `en`, `ja`, `vi`.

**Xác thực:** bấm **Authorize** và nhập API key (`X-API-Key`, hoặc `Authorization: Bearer <key>`).
Riêng `/translate` còn nhận `api_key` trong body.

**Giới hạn:** các request dịch bị giới hạn số lần mỗi phút theo IP (429).

**Ngủ khi rảnh:** sau một thời gian không có request dịch, model được gỡ khỏi GPU. Request đầu tiên sau đó chậm hơn vì phải nạp lại model. Client nên đặt timeout ít nhất 30 giây.
"""

app = FastAPI(title="Hy-MT3-7B Translation API", version="1.0.0", description=DESCRIPTION,
              lifespan=lifespan, swagger_ui_parameters={"persistAuthorization": True})
if settings.show_monitor:
    app.include_router(monitor_router)


def key_ok(*candidates: str) -> bool:
    return not settings.api_key or any(
        hmac.compare_digest(c.encode(), settings.api_key.encode()) for c in candidates if c)


# Khai báo dạng security scheme để Swagger có nút Authorize
x_key_header = APIKeyHeader(name="X-API-Key", scheme_name="ApiKey", auto_error=False)
auth_header = APIKeyHeader(name="Authorization", scheme_name="Bearer", auto_error=False,
                           description="Nhập: Bearer <key>")


async def header_keys(x_api_key: str | None = Security(x_key_header),
                      authorization: str | None = Security(auth_header)) -> tuple[str, str]:
    return x_api_key or "", (authorization or "").removeprefix("Bearer ")


async def require_key(keys: tuple[str, str] = Depends(header_keys)):
    if not key_ok(*keys):
        raise HTTPException(401, "API key không hợp lệ")


# Timeout ngắn: Redis chậm hay chết thì dùng RAM, không được kéo chậm việc dịch
rdb = (redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=0.2, socket_connect_timeout=0.2)
       if settings.redis_url else None)


async def _over_limit(ip: str) -> bool:
    if rdb:
        try:  # cửa sổ cố định theo phút
            key = f"rl:{ip}:{int(time.time() // 60)}"
            n, _ = await rdb.pipeline().incr(key).expire(key, 120).execute()
            return n > settings.rate_limit_per_min
        except redis.RedisError as e:
            logger.warning(f"Redis lỗi (rate limit dùng RAM): {e}")
    q, now = _hits[ip], time.monotonic()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= settings.rate_limit_per_min:
        return True
    q.append(now)
    return False


# Giới hạn tần suất theo IP thật (Cloudflare gửi CF-Connecting-IP). Chỉ áp cho endpoint dịch.
_hits: dict[str, deque] = defaultdict(deque)


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    p = request.url.path
    if settings.rate_limit_per_min and request.method == "POST" and (p == "/translate" or p.startswith("/v1/")):
        ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
        if await _over_limit(ip):
            return JSONResponse({"error": "Too many requests"}, status_code=429, headers={"Retry-After": "10"})
    return await call_next(request)


# Thêm sau rate_limit để nằm ngoài cùng: response 429 cũng có header CORS.
# Không bật allow_credentials: xác thực bằng header/body, không dùng cookie.
if origins := [o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()]:
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                       allow_headers=["*"], expose_headers=["Retry-After"])


# llama-server có số slot hữu hạn; phần vượt quá phải chờ, và hàng chờ có giới hạn
_sem = asyncio.Semaphore(settings.max_concurrency)
_waiting = 0


def _check_queue():
    if _sem.locked() and _waiting >= settings.max_queue:
        raise HTTPException(503, "Hệ thống đang quá tải, thử lại sau", headers={"Retry-After": "5"})


@asynccontextmanager
async def _slot():
    global _waiting
    _waiting += 1
    try:
        await _sem.acquire()
    finally:
        _waiting -= 1
    try:
        yield
    finally:
        _sem.release()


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

    model_config = {"json_schema_extra": {"examples": [{"text": "今天天气真好。", "target_lang": "vi"}]}}


class TranslateResponse(BaseModel):
    translation: str
    target_lang: str


class BatchRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=32)
    target_lang: str
    glossary: dict[str, str] | None = None

    model_config = {"json_schema_extra": {"examples": [{"texts": ["Hello", "Thank you"], "target_lang": "vi"}]}}


def _payload(req: TranslateRequest) -> dict:
    prompt = build_prompt(req.text, req.target_lang, zh_prompt=req.chinese_prompt,
                          glossary=req.glossary, style=req.style, html=req.html)
    return {
        "messages": [{"role": "user", "content": prompt}],  # model không dùng system prompt
        "temperature": req.temperature if req.temperature is not None else settings.temperature,
        "top_p": 0.95 if req.diverse else settings.top_p,
        "top_k": 80 if req.diverse else settings.top_k,
        "repeat_penalty": settings.repetition_penalty,
        "max_tokens": req.max_tokens or settings.max_tokens,
    }


def _log_call(kind: str, queue_ms: float, model_ms: float, usage: dict | None, finish: str | None, cache: str):
    # Không ghi text, prompt, bản dịch hay API key; finish=length (bị cắt) thì log cảnh báo
    u = usage or {}
    name = "DỊCH (stream)" if kind == "stream" else "DỊCH"
    if cache == "hit":
        msg = f"{name}  lấy từ cache"
    else:
        msg = (f"{name}  {model_ms:.0f}ms (chờ {queue_ms:.0f}ms)  token vào {u.get('prompt_tokens', '?')}, "
               f"ra {u.get('completion_tokens', '?')}")
    if finish == "length":
        msg += "  BỊ CẮT do hết token"
    elif finish != "stop":
        msg += f"  chưa xong (finish={finish})"
    (logger.warning if finish == "length" else logger.info)(msg)


# shortcut: cache LRU chỉ trong bộ nhớ của process, mất khi restart và không chia sẻ giữa worker
_cache: OrderedDict[str, str] = OrderedDict()
CACHE_MAX = 1000


def _remember(key: str, out: str):
    _cache[key] = out
    _cache.move_to_end(key)
    if len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)


def _redis_key(key: str) -> str:
    return "tr:" + hashlib.sha256(key.encode()).hexdigest()


async def _cache_get(key: str) -> str | None:
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    if rdb:
        try:
            if (out := await rdb.get(_redis_key(key))) is not None:
                _remember(key, out)
                return out
        except redis.RedisError as e:
            logger.warning(f"Redis lỗi (đọc cache): {e}")
    return None


async def _cache_put(key: str, out: str):
    _remember(key, out)
    if rdb:
        try:
            await rdb.set(_redis_key(key), out, ex=settings.cache_ttl)
        except redis.RedisError as e:
            logger.warning(f"Redis lỗi (ghi cache): {e}")


async def _call_model(payload: dict, key: str | None) -> str:
    t_q = time.perf_counter()
    async with _slot():
        t_m = time.perf_counter()
        try:
            r = await app.state.http.post("/v1/chat/completions", json=payload)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"llama-server lỗi: {e}")
    data = r.json()
    choice = data["choices"][0]
    out = choice["message"]["content"].strip()
    finish = choice.get("finish_reason")
    _log_call("translate", (t_m - t_q) * 1000, (time.perf_counter() - t_m) * 1000, data.get("usage"), finish,
              "miss" if key else "off")
    if key and finish == "stop":  # chỉ lưu kết quả đã dịch xong, không lưu bản bị cắt
        await _cache_put(key, out)
    return out


# Request giống hệt nhau đến cùng lúc chỉ gọi model một lần (trong phạm vi một process)
_inflight: dict[str, asyncio.Task] = {}


def _forget(key: str, task: asyncio.Task):
    _inflight.pop(key, None)
    if not task.cancelled():
        task.exception()  # đánh dấu đã đọc, kể cả khi mọi client đã ngắt


async def _translate(req: TranslateRequest, shed: bool = True) -> str:
    """shed=False: batch đã kiểm tra hàng đợi một lần ở đầu request, không bỏ giữa chừng."""
    payload = _payload(req)
    if req.diverse:  # diverse không dùng cache
        if shed:
            _check_queue()
        return await _call_model(payload, None)
    key = json.dumps(payload, sort_keys=True)
    if (out := await _cache_get(key)) is not None:
        _log_call("translate", 0, 0, None, "stop", "hit")
        return out
    task = _inflight.get(key)
    if task is None:
        if shed:
            _check_queue()
        task = _inflight[key] = asyncio.create_task(_call_model(payload, key))
        task.add_done_callback(lambda t: _forget(key, t))
    return await asyncio.shield(task)  # một client ngắt không huỷ kết quả của client khác


def _sse_line(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


async def _model_deltas(payload: dict):
    """Đọc SSE của llama-server và yield từng delta. Giữ slot suốt stream; dừng sớm (client ngắt) cũng nhả."""
    t_q = time.perf_counter()
    _check_queue()
    async with _slot():
        t_m = time.perf_counter()
        usage, finish = None, None
        try:
            async with app.state.http.stream("POST", "/v1/chat/completions", json=payload) as r:
                if r.status_code >= 400:  # lỗi HTTP trước chunk đầu -> 502 ở endpoint
                    raise HTTPException(502, f"llama-server lỗi: HTTP {r.status_code}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    obj = json.loads(line[5:])
                    usage = obj.get("usage") or usage
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    finish = choices[0].get("finish_reason") or finish
                    delta = (choices[0].get("delta") or {}).get("content")
                    if delta:
                        yield delta
        finally:
            # finish=None nghĩa là stream bị ngắt trước khi llama-server báo xong
            _log_call("stream", (t_m - t_q) * 1000, (time.perf_counter() - t_m) * 1000, usage, finish, "off")


async def _sse_body(first: str | None, deltas):
    try:
        if first is not None:
            yield _sse_line({"delta": first})
            async for d in deltas:
                yield _sse_line({"delta": d})
        yield "data: [DONE]\n\n"
    except Exception as e:  # lỗi giữa stream: báo bằng event error, không gửi [DONE]
        yield _sse_line({"error": f"llama-server lỗi: {e}"})
    finally:
        await deltas.aclose()


@app.get("/health", tags=["Hệ thống"], summary="Trạng thái API và model",
         responses={503: {"description": "API không gọi được llama-server"}})
async def health():
    try:
        r = await app.state.http.get("/health")
        return {"api": "ok", "model": r.json().get("status", "unknown")}
    except httpx.HTTPError:
        raise HTTPException(503, "model chưa sẵn sàng")


@app.get("/v1/languages", tags=["Dịch (v1)"], summary="Danh sách mã ngôn ngữ")
async def languages():
    return {code: en for code, (en, _) in LANGS.items()}


V1_ERRORS = {401: {"description": "API key không hợp lệ"}, 429: {"description": "Quá giới hạn tần suất"},
             502: {"description": "llama-server lỗi"},
             503: {"description": "Hàng đợi đầy"}}


@app.post("/v1/translate", response_model=TranslateResponse, dependencies=[Depends(require_key)],
          tags=["Dịch (v1)"], summary="Dịch một đoạn văn", responses=V1_ERRORS)
async def translate(req: TranslateRequest):
    return TranslateResponse(translation=await _translate(req), target_lang=req.target_lang)


@app.post("/v1/translate/batch", dependencies=[Depends(require_key)],
          tags=["Dịch (v1)"], summary="Dịch nhiều đoạn (tối đa 32)", responses=V1_ERRORS)
async def translate_batch(req: BatchRequest):
    _check_queue()
    outs = await asyncio.gather(*(
        _translate(TranslateRequest(text=t, target_lang=req.target_lang, glossary=req.glossary), shed=False)
        for t in req.texts))
    return {"translations": outs, "target_lang": req.target_lang}


@app.post("/v1/translate/stream", dependencies=[Depends(require_key)],
          tags=["Dịch (v1)"], summary="Dịch và stream từng phần (SSE)", responses=V1_ERRORS)
async def translate_stream(req: TranslateRequest):
    """`text/event-stream`: mỗi dòng `data: {"delta": "..."}`, kết thúc bằng `data: [DONE]`.
    Lỗi trước phần đầu tiên trả 502; lỗi giữa chừng gửi `data: {"error": "..."}` và không có `[DONE]`. Không dùng cache."""
    deltas = _model_deltas({**_payload(req), "stream": True, "stream_options": {"include_usage": True}})
    try:
        first = await deltas.__anext__()  # chờ chunk đầu để lỗi kết nối còn trả được HTTP 502
    except StopAsyncIteration:
        first = None
    except httpx.HTTPError as e:
        raise HTTPException(502, f"llama-server lỗi: {e}")
    return StreamingResponse(_sse_body(first, deltas), media_type="text/event-stream")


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

    model_config = {"json_schema_extra": {"examples": [
        {"q": "Hello", "source": "en", "target": "vi", "format": "text", "alternatives": 0}]}}


def _lt_error(status: int, msg: str):
    return JSONResponse({"error": msg}, status_code=status)


async def _lt_one(text: str, target: str, html: bool, n_alt: int) -> tuple[str, list[str]]:
    main_task = _translate(TranslateRequest(text=text, target_lang=target, html=html), shed=False)
    # alternatives: lấy mẫu thêm ở nhiệt độ cao rồi loại trùng với bản chính
    alt_tasks = [_translate(TranslateRequest(text=text, target_lang=target, html=html, temperature=1.3, diverse=True),
                            shed=False)
                 for _ in range(n_alt * 2)]  # lấy dư vì nhiều mẫu trùng bản chính
    main, *alts = await asyncio.gather(main_task, *alt_tasks)
    seen, out = {main.casefold()}, []
    for a in alts:
        if a.casefold() not in seen:
            seen.add(a.casefold())
            out.append(a)
    return main, out[:n_alt]


@app.post("/translate", tags=["LibreTranslate"], summary="Dịch (tương thích LibreTranslate)",
          responses={400: {"description": "Tham số không hợp lệ"}, 403: {"description": "API key không hợp lệ"},
                     429: {"description": "Quá giới hạn tần suất"}, 502: {"description": "llama-server lỗi"},
                     503: {"description": "Hàng đợi đầy"}})
async def lt_translate(req: LTRequest, keys: tuple[str, str] = Depends(header_keys)):
    """`q` là chuỗi hoặc mảng (tối đa 32, hoặc 8 khi `alternatives` > 0). `source`: en, ja, vi, auto.
    `target`: en, ja, vi. `format`: text hoặc html."""
    if not key_ok(req.api_key, *keys):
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
    _check_queue()
    res = await asyncio.gather(*(_lt_one(t, req.target, req.format == "html", n_alt) for t in texts))
    if isinstance(req.q, str):
        main, alts = res[0]
        return {"translatedText": main, "alternatives": alts}
    return {"translatedText": [m for m, _ in res], "alternatives": [a for _, a in res]}


@app.get("/languages", tags=["LibreTranslate"], summary="Ngôn ngữ hỗ trợ")
async def lt_languages():
    return [{"code": c, "name": n, "targets": [t for t in LT_LANGS if t != c]} for c, n in LT_LANGS.items()]
