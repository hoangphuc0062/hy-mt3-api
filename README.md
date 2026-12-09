# Hy-MT3-7B local translation API

FastAPI gateway + `llama-server` (llama.cpp) chạy model [tencent/Hy-MT3-7B-GGUF](https://huggingface.co/tencent/Hy-MT3-7B-GGUF).

## Chạy
```bash
cp .env.example .env     # chỉnh QUANT (IQ2 ~3.9GB | Q4_K_M ~5.2GB | Q8_0 ~8.7GB)
docker compose up -d --build
docker compose logs -f llama   # lần đầu tự tải model vào volume `models`
```
Swagger: http://localhost:8000/docs

## Dùng
```bash
curl -X POST localhost:8000/translate -H 'content-type: application/json' \
  -d '{"text":"今天天气真好。","target_lang":"vi"}'
```
- `POST /translate` — `text`, `target_lang`, tuỳ chọn `glossary`, `style`, `chinese_prompt`
- `POST /translate/batch` — `texts[]`, `target_lang`
- `GET /languages`, `GET /health`

## GPU NVIDIA
Đổi image `llama` sang `ghcr.io/ggml-org/llama.cpp:server-cuda`, thêm `deploy.resources.reservations.devices` (nvidia) và đặt `N_GPU_LAYERS=99`.

## Test
`pip install -r requirements.txt && python -m pytest tests`
