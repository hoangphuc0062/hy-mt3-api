# Hy-MT3-7B local translation API

FastAPI gateway + `llama-server` (llama.cpp) chạy model [tencent/Hy-MT3-7B-GGUF](https://huggingface.co/tencent/Hy-MT3-7B-GGUF).

## Kiến trúc
```
Client ──HTTPS──► Cloudflare Tunnel
                       │ 10.10.10.10:80
                       ▼
                  api (FastAPI :8000)
                       │ POST /v1/chat/completions
                       ▼
                  llama (llama-server :8080, GPU) ◄── volume `models` (GGUF)

collector (profile `monitor`, mặc định tắt) ──► volume `stats` ──► api
```

Luồng một request dịch:
```
/v1/*:       rate limit (429) → API key (401) → kiểm tra dữ liệu (422)
/translate:  kiểm tra dữ liệu (422) → API key (403)
  → build_prompt (không có system prompt) → cache → hàng đợi (đầy: 503) → slot model
  → llama-server (lỗi: 502; có thể đang ngủ, xem "Ngủ khi rảnh") → JSON
```

## Chạy
```bash
cp .env.example .env     # chỉnh QUANT (IQ2 ~3.9GB | Q4_K_M ~5.2GB | Q8_0 ~8.7GB)
docker compose up -d --build
docker compose logs -f llama   # lần đầu tự tải model vào volume `models`
```
Cần GPU NVIDIA và NVIDIA Container Toolkit (image `llama` là `server-cuda`). `docker-compose.yml` còn mở cổng `10.10.10.10:80` (origin của tunnel): trên máy không có IP này thì sửa hoặc xoá dòng đó.

## Swagger
http://localhost:8000/docs — bấm **Authorize** và nhập một trong hai:
- `ApiKey` (header `X-API-Key`): `<key>`
- `Bearer` (header `Authorization`): `Bearer <key>`

## Dùng
```bash
curl -X POST localhost:8000/v1/translate -H 'X-API-Key: <key>' -H 'content-type: application/json' \
  -d '{"text":"今天天气真好。","target_lang":"vi"}'
```
- `POST /v1/translate` — `text` (tối đa 5000 ký tự), `target_lang`, tuỳ chọn `glossary`, `style`, `chinese_prompt`, `html`, `temperature`, `max_tokens`, `diverse`. Khi có `style` thì `html` và `chinese_prompt` bị bỏ qua. Trả `{"translation": "...", "target_lang": "vi"}`. `target_lang` không có trong `GET /v1/languages` thì không báo lỗi: tên được truyền thẳng cho model, chất lượng có thể kém.
- `POST /v1/translate/batch` — `texts[]` (tối đa 32), `target_lang`, tuỳ chọn `glossary`. Trả `{"translations": [...], "target_lang": "vi"}`
- `POST /v1/translate/stream` — cùng body với `/v1/translate`, trả SSE: `data: {"delta": "..."}` từng phần rồi `data: [DONE]`. Lỗi trước chunk đầu trả 502; lỗi giữa chừng là `data: {"error": "..."}` và không có `[DONE]`. Không dùng cache.
- `GET /v1/languages`, `GET /health` — không cần key. `/health` trả `{"api": "ok", "model": "<status của llama-server>"}`, thường là `ok`. Trả 503 chỉ khi API không gọi được llama-server. Khi llama-server đang nạp model, `/health` vẫn trả 200 với `model` = `unknown`.
- `POST /translate` — tương thích LibreTranslate: `q` (chuỗi hoặc mảng), `target`, tuỳ chọn `source` (mặc định `auto`), `format` (`text`/`html`), `alternatives` (0-5; lớn hơn 5 thì cắt còn 5, không báo lỗi), `api_key`. Chỉ `en`, `ja`, `vi`; tối đa 32 đoạn, hoặc 8 khi có `alternatives`. Mỗi đoạn tốn thêm 2×`alternatives` lần gọi model. Trả `{"translatedText": ..., "alternatives": [...]}`; `q` là mảng thì `translatedText` là mảng.
- `GET /languages` — tương thích LibreTranslate

## Lỗi và mã trạng thái
Lỗi do API tự báo có body: `/v1/*` và lỗi FastAPI trả `{"detail": "..."}`; `/translate` trả `{"error": "..."}`. Lỗi 422 có `detail` là danh sách lỗi của từng trường. Chuỗi trong `detail` của 502 là lỗi kỹ thuật, không nên parse.

| Mã | Khi nào | Endpoint |
|---|---|---|
| 400 | Tham số LibreTranslate sai: ngôn ngữ, `format`, `q` rỗng, `source` = `target`, quá 32 đoạn (8 khi có `alternatives`), đoạn dài quá `MAX_CHARS` | `/translate` |
| 401 | API key sai hoặc thiếu (khi `API_KEY` được đặt) | `/v1/*` |
| 403 | API key sai hoặc thiếu | `/translate` |
| 422 | Body sai schema: thiếu trường, `text` rỗng hoặc quá 5000 ký tự, `q` thiếu | mọi POST |
| 429 | Quá `RATE_LIMIT_PER_MIN` | `/translate`, `/v1/*` (POST); kèm `Retry-After: 10` |
| 502 | llama-server không kết nối được, quá timeout (300 s), hoặc trả lỗi HTTP (kể cả 503 khi đang nạp model). Stream: lỗi trước chunk đầu | mọi endpoint gọi model |
| 503 | Hàng đợi đầy (`MAX_QUEUE`), kèm `Retry-After: 5`; hoặc `/health` khi không gọi được llama-server | mọi endpoint gọi model; `/health` |

Lỗi 502 do nạp lại model thất bại xem mục "Ngủ khi rảnh".

## Ngủ khi rảnh
Mặc định (`IDLE_SLEEP_SECONDS=300`): sau 300 giây không có request cần model, llama-server gỡ model khỏi GPU để trả lại VRAM (đo trên RTX 3060: `memory.used` từ ~6,19 GB xuống ~133 MiB). Request sau đó tự nạp lại model rồi xử lý bình thường, client không phải retry. Tính năng chỉ có hiệu lực sau khi chạy `docker compose up -d llama`. Chi tiết và kế hoạch test: `SPEC-idle-sleep.md`.

**Request nào đánh thức model:**

| Request | Đánh thức? |
|---|---|
| `/v1/translate`, `/v1/translate/batch`, `/translate` mà kết quả không có trong cache | Có |
| Cùng nội dung đã có trong cache (RAM hoặc Redis) | Không, trả ngay |
| `/v1/translate/stream` | Có (không dùng cache) |
| `diverse: true`, hoặc `/translate` với `alternatives` > 0 | Có (không dùng cache) |
| `GET /health`, `GET /v1/languages`, `GET /languages` | Không |
| `GET /` và `/api/stats` (khi `SHOW_MONITOR=true`) | Không, không gọi llama-server |
| Bị 401, 403, 422, 429 hoặc 503 (hàng đợi đầy) trước khi gọi model | Không |

Batch: chỉ các đoạn không có trong cache mới gọi model. Nếu tất cả đều trúng cache thì không đánh thức.

**Độ trễ:**
- Request đầu sau khi ngủ chậm hơn vì phải nạp model. Đo trên RTX 3060, file model còn trong page cache, 3 lần (ngủ 15 s, request dịch câu mới): request đầu sau khi ngủ 2,72-2,76 s; cùng loại khi đã thức 1,07-1,15 s. Bốn request đồng thời lúc đang ngủ đều 200 trong 1,7 s. **Chưa đo đọc từ đĩa lạnh** (sẽ lâu hơn).
- Đo trên CPU (container thử): request đầu 7,8-8,2 s, so với 0,7 s khi đã thức.
- Request khi model đã thức không chậm hơn.
- Dòng log `DỊCH <ms>` của request đầu gồm cả thời gian nạp model.

**Timeout khuyến nghị phía client:** ít nhất 30 s cho request dịch. Đo trên GPU, model trong page cache: lần thức lâu nhất 2,76 s, nên 10 s là đủ khi model còn trong cache. Vẫn giữ 30 s vì chưa đo đọc từ đĩa lạnh. Timeout API → llama-server là 300 s, nên request rất dài vẫn có thời gian chạy.

**Nạp lại thất bại** (hết VRAM, mất file model, llama-server thoát): request đang chờ nhận 502 (stream: 502 nếu chưa có chunk, hoặc `data: {"error": ...}`). Container tự khởi động lại (`restart: unless-stopped`), trong lúc đó `/health` trả 503. Nếu nguyên nhân vẫn còn, container sẽ restart lặp lại và API trả 502 hoặc 503. Client nên chờ 10-30 s rồi thử lại. Nếu vẫn lỗi thì xem `docker compose logs llama`. **Mô tả này dựa trên đọc code, chưa chạy với llama-server thật.**

Không có endpoint nào để ép ngủ hay thức. Cổng 8080 của llama-server không mở ra ngoài.

## Cấu hình (`.env`)
| Biến | Ý nghĩa |
|---|---|
| `QUANT`, `CTX_SIZE`, `N_GPU_LAYERS` | model và llama-server (không đặt `N_GPU_LAYERS` thì là 0 = chạy CPU) |
| `API_PORT` | cổng trên `127.0.0.1` (mặc định 8000) |
| `API_KEY` | rỗng = **không** yêu cầu key |
| `CORS_ORIGINS` | origin được gọi API từ trình duyệt, cách nhau dấu phẩy (mặc định `*`; rỗng = tắt CORS) |
| `RATE_LIMIT_PER_MIN` | số `POST` mỗi phút mỗi IP cho `/translate` và `/v1/*` (30; 0 = tắt) |
| `MAX_CHARS` | độ dài tối đa mỗi đoạn của `/translate` (5000) |
| `SHOW_MONITOR` | bật trang tài nguyên |
| `PARALLEL` | số request model chạy song song (4), áp cho cả llama-server và API; `CTX_SIZE` dùng chung giữa các slot |
| `MAX_QUEUE` | số lệnh được chờ slot (32); đầy thì trả 503 |
| `IDLE_SLEEP_SECONDS` | rảnh quá số giây này (mặc định 300) thì llama-server gỡ model khỏi GPU, request sau tự nạp lại (chờ thêm vài giây); `-1` = tắt. Xem mục "Ngủ khi rảnh" và `SPEC-idle-sleep.md` |
| `REDIS_URL`, `CACHE_TTL` | cache và rate limit dùng chung (compose đã đặt sẵn); Redis lỗi thì dùng RAM |

## Log, cache, retry
- Mỗi lần gọi model ghi một dòng vào log `uvicorn.error`: `queue`, `model` (ms), số token, `finish`, `cache`. `finish=length` (bị cắt) ghi mức WARNING. Không ghi nội dung dịch hay key.
- Cache hai tầng: LRU 1000 mục trong process và Redis (TTL 7 ngày). Request trùng nhau đến cùng lúc chỉ gọi model một lần. Chỉ lưu kết quả `finish=stop`; `diverse` và stream không dùng cache.
- Client tới llama-server tự retry 2 lần khi lỗi kết nối (không retry timeout hay lỗi HTTP).

## Log ra file (trên host)
Log nằm trên host ở `./logs`, **mỗi ngày một file** `logs/YYYY-MM-DD.log` (giờ Việt Nam, giữ 30 file). Console vẫn in như cũ.

```
08:09:19  OK        DỊCH  198ms (chờ 0ms)  token vào 27, ra 9
08:09:19  OK        REQUEST  200  POST /v1/translate  (từ 172.20.0.1)
```
- Xem hôm nay: `tail -f logs/$(date +%F).log`
- Chỉ xem lỗi và cảnh báo: `grep -E 'ERROR|WARNING' logs/*.log`
- Healthcheck `/health` thành công không được ghi. Log không chứa nội dung dịch hay API key.

## Đánh giá chất lượng
`EVAL_URL=http://127.0.0.1:8000 API_KEY=<key> python scripts/eval.py` — dịch các câu trong `scripts/eval_set.jsonl`, in chrF từng câu và trung bình. Các reference là seed do máy viết, cần người kiểm tra lại trước khi tin số liệu.

## Đo thông lượng (chọn `PARALLEL` cho từng máy)
`docker compose exec -T api python - < scripts/bench.py` — gọi thẳng llama-server, in req/s, token/s và p50 theo mức đồng thời.

## Test
`pip install -r requirements.txt && python -m pytest tests`

## Trang tài nguyên (mặc định tắt)
Đặt `SHOW_MONITOR=true` trong `.env`, rồi chạy `docker compose --profile monitor up -d --build`. Trang `/` và `/api/stats` **không có xác thực**, và cổng của `api` đi ra ngoài qua tunnel.
