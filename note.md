Đặt thử PARALLEL=32, CTX_SIZE=65536, MAX_QUEUE=256. Đây là điểm bắt đầu, chưa phải số đã đo.
Chạy docker compose up -d --build.
Chạy docker compose exec -T api python - < scripts/bench.py, rồi tăng PARALLEL đến khi token/s không tăng nữa.
Sửa dòng 10.10.10.10:80 trong docker-compose.yml nếu máy đó không có IP này.
test