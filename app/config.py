from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    llama_url: str = "http://localhost:8080"
    timeout: float = 300.0
    show_monitor: bool = False     # trang tài nguyên / và /api/stats
    rate_limit_per_min: int = 30   # mỗi IP, 0 = tắt
    max_chars: int = 5000          # mỗi đoạn q
    cors_origins: str = "*"        # origin được gọi từ trình duyệt, cách nhau dấu phẩy; rỗng = tắt CORS
    redis_url: str = ""            # cache + rate limit dùng chung giữa các replica; rỗng = chỉ dùng RAM
    cache_ttl: int = 7 * 24 * 3600  # giây, cho cache trong Redis
    max_concurrency: int = 4       # số lệnh gọi model song song, nên bằng số slot của llama-server
    max_queue: int = 32            # số lệnh được chờ slot; đầy thì trả 503
    api_key: str = ""  # rỗng = không yêu cầu key (chỉ nên dùng nội bộ)
    # Tham số khuyến nghị của Tencent cho Hy-MT3 1.8B/7B
    temperature: float = 0.7
    top_p: float = 0.6
    top_k: int = 20
    repetition_penalty: float = 1.05
    max_tokens: int = 4096
    log_dir: str = ""              # rỗng = không ghi file log; có thì ghi <log_dir>/api.log, xoay mỗi nửa đêm


settings = Settings()
