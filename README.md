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
rate limit (429) → kiểm tra dữ liệu (422) → API key (401; /translate: 403)
  → build_prompt (không có system prompt) → cache → hàng đợi (đầy: 503) → slot model
  → llama-server (lỗi: 502) → JSON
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
- `POST /v1/translate` — `text` (tối đa 5000 ký tự), `target_lang`, tuỳ chọn `glossary`, `style`, `chinese_prompt`, `html`, `temperature`, `max_tokens`, `diverse`. Khi có `style` thì `html` và `chinese_prompt` bị bỏ qua.
- `POST /v1/translate/batch` — `texts[]` (tối đa 32), `target_lang`, tuỳ chọn `glossary`
- `POST /v1/translate/stream` — cùng body với `/v1/translate`, trả SSE: `data: {"delta": "..."}` từng phần rồi `data: [DONE]`. Lỗi trước chunk đầu trả 502; lỗi giữa chừng là `data: {"error": "..."}` và không có `[DONE]`. Không dùng cache.
- `GET /v1/languages`, `GET /health` — không cần key
- `POST /translate` — tương thích LibreTranslate: `q` (chuỗi hoặc mảng), `target`, tuỳ chọn `source` (mặc định `auto`), `format` (`text`/`html`), `alternatives` (tối đa 5), `api_key`. Chỉ `en`, `ja`, `vi`; tối đa 32 đoạn, hoặc 8 khi có `alternatives`. Mỗi đoạn tốn thêm 2×`alternatives` lần gọi model.
- `GET /languages` — tương thích LibreTranslate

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
