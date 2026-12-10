# Spec: cho model ngủ khi rảnh, tự thức khi có request

## 1. Hiện trạng
- `llama` chạy `llama-server` (image `ghcr.io/ggml-org/llama.cpp:server-cuda`, bản đang cài: build 13043, commit `6606b17dd`), model Hy-MT3-7B Q4_K_M, `-ngl 99`, 4 slot, `-c 8192`.
- Model nằm trên GPU từ lúc khởi động đến lúc dừng container, kể cả khi không ai gọi.

## 2. Thiết kế
Dùng tính năng có sẵn của llama-server: `--sleep-idle-seconds ${IDLE_SLEEP_SECONDS:-300}` trong `docker-compose.yml`. Không sửa code API.

Lý do: cờ này có trong bản đang cài (đã kiểm bằng `--help`), gỡ hẳn model và KV cache, tự đếm request đang chạy và tự đánh thức. Tự viết trong API (hoặc cho collector stop/start container) cần docker.sock, tự quản đồng thời và chậm hơn.

## 3. Luồng
- **Ngủ:** không còn request đang xử lý và đã quá 300s kể từ lần hoạt động cuối → llama-server giải phóng model, tiến trình vẫn chạy và vẫn nhận kết nối.
- **Thức:** request cần model đến → request bị giữ lại, model được nạp lại, rồi xử lý như thường. Client không phải retry.
- Request trúng cache (RAM/Redis) trả ngay, không đánh thức.

## 4. Trường hợp biên
| Trường hợp | Hành vi | Đã kiểm |
|---|---|---|
| Nhiều request đến lúc đang ngủ hoặc đang nạp | cùng chờ, chỉ nạp một lần | test, log |
| Request dài hoặc stream dài hơn thời gian idle | không bị ngủ giữa chừng; đồng hồ tính lại sau khi xong | test |
| `/health`, `/metrics`, `/props`, `/v1/models` | không tính là hoạt động, không đánh thức (healthcheck của compose và `GET /health` của API vẫn 200) | test |
| `/metrics` đúng lúc đang nạp | vẫn 200 nhưng bị chờ đến khi nạp xong (đo được ~4s trên CPU). Hiện không có gì scrape | thử tay |
| Nạp lại thất bại (hết VRAM, mất file model) | llama-server abort (exit 139), request đang chờ nhận lỗi kết nối → API trả 502 (stream: 502); `restart: unless-stopped` khởi động lại. Nếu nguyên nhân còn thì container restart lặp, API trả 502/503 | abort và exit code: thử tay (mất file); 502 và restart: theo code, chưa chạy |
| Restart container / máy | khởi động là thức, rảnh 300s thì ngủ | đọc source |
| Endpoint admin ngủ/thức | không có endpoint nào ép ngủ; cổng 8080 của `llama` không publish ra ngoài. Không bật `--props` | compose |
| Trễ request đầu | xem mục 5 | |

Lưu ý: khi ngủ, VRAM được trả cho tiến trình khác. Nếu tiến trình đó giữ VRAM thì lần thức sau có thể thất bại (dòng "Nạp lại thất bại").

## 5. Độ trễ khi thức và timeout
- Đo trên RTX 3060 (2026-12-10, file model trong page cache, ngủ 15 s trước mỗi lần, 3 lần thức): request dịch đầu sau khi ngủ 2,72 / 2,76 / 2,76 s; cùng loại khi đã thức 1,15 / 1,07 / 1,07 s, tức thêm ~1,6 s để nạp lại. Bốn request đồng thời lúc đang ngủ đều 200, 1,71-1,72 s (câu test 4 token). Lần thức trong `test_idle_sleep.py` không phải phép đo riêng: `/health` trả 200 trong 0,00 s ở thời điểm đó (không đo được có đang nạp hay không).
- Chưa đo: đọc từ đĩa lạnh (sau reboot hoặc page cache bị đẩy ra), và lần thức khi có nhiều request xếp hàng dài.
- Đo trên CPU (container thử): request đầu 7,8-8,2s so với 0,7s khi đã thức.
- Timeout API → llama là 300s, đủ.
- Timeout khuyến nghị cho client: 30s (giữ dự phòng cho đĩa lạnh, chưa đo). Với model trong page cache, lần thức đo được tối đa 2,76s nên 10s cũng đủ.

## 6. Cấu hình
`IDLE_SLEEP_SECONDS` trong `.env`, mặc định 300, `-1` = tắt.

## 7. Kế hoạch test
`scripts/test_idle_sleep.py` gọi thẳng llama-server: ngủ đúng hạn dù vẫn poll health/metrics; endpoint giám sát không đánh thức; 4 request đồng thời lúc đang ngủ; stream và request thường dài hơn idle không bị ngủ; ngủ lại sau đó.

Kết quả chạy trên bản deploy thật (RTX 3060, 2026-12-10, `IDLE=10`, `LONG_TOKENS=1500`, không có traffic thật): `OK ngủ sau 10.2s dù vẫn poll /health, /metrics`; `OK endpoint giám sát trả 200 và không đánh thức`; `OK 4 request đồng thời lúc đang ngủ đều 200, 1.71-1.72s; /health lúc đang nạp: 0.00s`; `request khi đã thức: 0.08s`; `OK stream 30.3s (> idle 10s) không bị ngủ giữa chừng`; `OK request thường 29.1s (> idle 10s) không bị ngủ giữa chừng`; `OK ngủ lại sau 10.2s`. Thoát 0, 1 phút 32 giây. VRAM (`nvidia-smi memory.used`, cả GPU): thức 6185-6187 MiB, ngủ 133 MiB.

`IDLE` phải bằng giá trị server đang chạy và không được có traffic khác. Trên bản deploy thật, tạm đặt idle ngắn:
```bash
cd /home/hy-mt3-api
IDLE_SLEEP_SECONDS=10 docker compose up -d llama
docker compose exec -T -e IDLE=10 -e LONG_TOKENS=1500 api python - < scripts/test_idle_sleep.py
nvidia-smi --query-gpu=memory.used --format=csv   # chạy lúc đang ngủ (sau khi test xong ~10s)
docker compose up -d llama                        # trả về 300s
```

## 8. Triển khai và rollback
- Triển khai: `cd /home/hy-mt3-api && docker compose up -d llama` (tạo lại container `llama`, gián đoạn vài giây đến vài chục giây; không cần build lại `api` cho riêng tính năng này. Đợt triển khai 2026-12-10 có build lại `api` vì đổi mô tả Swagger trong `app/main.py`).
- Tắt nhanh: đặt `IDLE_SLEEP_SECONDS=-1` trong `.env` rồi `docker compose up -d llama`.
- Rollback hẳn: `cp /root/hy-mt3-api-backup-idle-sleep/{docker-compose.yml,.env.example,README.md} . && docker compose up -d llama`.
