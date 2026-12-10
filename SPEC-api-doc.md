# Spec: cập nhật tài liệu API

## 1. File tài liệu
| File | Hành động | Lý do |
|---|---|---|
| `README.md` | Sửa | Tài liệu API duy nhất dạng file (bảng endpoint, cấu hình, log). Backup: `/root/hy-mt3-api-backup-api-doc/README.md` |
| `SPEC-idle-sleep.md` | Không sửa | Spec thiết kế idle sleep, là nguồn cho mục ngủ khi rảnh |
| `.env.example` | Không sửa | Đã có `IDLE_SLEEP_SECONDS` |
| `app/main.py` (DESCRIPTION, summary, responses Swagger) | Không sửa (ngoài phạm vi: chỉ sửa tài liệu) | Là code. Các điểm lệch được ghi trong báo cáo để sửa sau |
| `note.md`, `scripts/*` | Không sửa | Ghi chú vận hành và script, không phải tài liệu API |

## 2. Mục thêm và sửa trong README.md
1. **Kiến trúc / Luồng một request**: sửa thứ tự kiểm tra. Theo code, `/v1/*` kiểm tra API key (401) trước khi kiểm tra dữ liệu (422); `/translate` kiểm tra dữ liệu (422) trước, rồi API key (403).
2. **Dùng**: thêm hình dạng response của `/v1/translate` và `/translate`; ghi rõ `target_lang` không biết mã thì không báo lỗi; `alternatives` vượt 5 thì cắt còn 5.
3. **Dùng, `GET /health`**: sửa. 503 chỉ khi API không gọi được llama-server. Khi llama đang nạp model, `/health` vẫn 200 với `model` = `unknown`.
4. **Mới: Lỗi và mã trạng thái**: bảng mã theo endpoint, hình dạng body lỗi, header `Retry-After`.
5. **Mới: Ngủ khi rảnh**: góc nhìn client. Gồm: request nào đánh thức model, độ trễ request đầu, timeout khuyến nghị, lỗi khi nạp lại thất bại.
6. **Cấu hình**: dòng `IDLE_SLEEP_SECONDS` trỏ tới mục Ngủ khi rảnh.

## 3. Nguồn sự thật
| Nội dung | Nguồn | Trạng thái |
|---|---|---|
| Mã lỗi, điều kiện từng mã | `app/main.py`: `require_key`, `key_ok`, `_check_queue`, `_call_model`, `_model_deltas`, `translate_stream`, `lt_translate`, rate limit middleware | Đọc code, và chạy TestClient với llama giả (cổng đóng; trả 503) |
| `/health` trả 200 với `model=unknown` khi llama báo đang nạp | `app/main.py`: `health()` | Chạy TestClient với llama giả trả 503 |
| `alternatives` cắt còn 5 không báo lỗi | `app/main.py`: `lt_translate`, `MAX_ALTERNATIVES` | Chạy TestClient |
| Cache hit không đánh thức model | `app/main.py`: `_translate` (cache check trước `_call_model`) | Đọc code, kiểm tra bằng TestClient (xem mục 4) |
| Stream và `diverse` không dùng cache, luôn gọi model | `_translate`, `translate_stream` | Đọc code |
| Endpoint không đánh thức: `/health`, `/metrics`, `/props`, `/v1/models` | `SPEC-idle-sleep.md` mục 4 | Test theo SPEC (không chạy lại trong task này) |
| Request trước khi gọi model (401/403/422/429/503) không đánh thức | Thứ tự middleware và dependency trong `main.py` | Đọc code, một phần chạy TestClient |
| Trễ request đầu GPU ~4-5 s | `SPEC-idle-sleep.md` mục 5 (log khởi động 4,3 s) | **Ước tính, chưa đo** |
| Trễ request đầu CPU 7,8 s (7,8-8,2 s) | `SPEC-idle-sleep.md` mục 5 | **Đo** trên container thử CPU |
| Timeout client khuyến nghị 30 s | Suy ra từ trễ ước tính + thời gian dịch | **Ước tính** |
| Nạp lại thất bại → 502; restart lặp → 502/503 | `_call_model`, `_model_deltas`, `health()`; `restart: unless-stopped` | **Chỉ đọc code**, chưa chạy với llama thật |
| Abort llama-server (exit 139) khi mất file | `SPEC-idle-sleep.md` mục 4 | Thử tay (theo SPEC) |

## 4. Kiểm tra
- `pytest tests`: 13 pass (chạy trong venv ở thư mục scratchpad).
- Probe TestClient (không đụng container): mã lỗi của `/v1/*`, `/translate`, `/health`, và trường hợp llama trả 503.
- Không sửa code, compose, `.env`. Không restart container.

## 5. Ngoài phạm vi (ghi nhận, không làm)
- Mô tả Swagger trong code chưa nói gì về idle sleep, và `/health` khai báo 503 nhưng không đúng như đã nêu ở mục 2.3.
- Cần sửa code nếu muốn: `/health` trả 503 khi llama đang nạp; `DESCRIPTION` thêm mục idle.
