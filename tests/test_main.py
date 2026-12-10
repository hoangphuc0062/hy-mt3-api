import importlib.util
import json
import logging
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import settings

ROOT = Path(__file__).resolve().parents[1]


def _chat(content: str, finish: str = "stop") -> dict:
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2}}


def _sse(*deltas: str, finish: str = "stop") -> bytes:
    lines = [f"data: {json.dumps({'choices': [{'delta': {'content': d}, 'finish_reason': None}]})}\n\n"
             for d in deltas]
    lines.append(f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': finish}]})}\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


@pytest.fixture
def llama(monkeypatch):
    """Tắt rate limit, xoá cache; trả về hàm gắn MockTransport thay cho client tới llama-server."""
    monkeypatch.setattr(settings, "rate_limit_per_min", 0)
    main._cache.clear()

    def install(handler):
        main.app.state.http = httpx.AsyncClient(base_url="http://llama",
                                                transport=httpx.MockTransport(handler))
    return install


def test_cache_hit_and_diverse_skip(llama):
    install = llama
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat("Xin chào"))

    with TestClient(main.app) as c:
        install(handler)
        body = {"text": "Hello", "target_lang": "vi"}
        assert c.post("/v1/translate", json=body).json()["translation"] == "Xin chào"
        assert c.post("/v1/translate", json=body).json()["translation"] == "Xin chào"
        assert calls["n"] == 1  # lần 2 lấy từ cache

        # diverse không đọc và không ghi cache
        c.post("/v1/translate", json={**body, "diverse": True})
        c.post("/v1/translate", json={**body, "diverse": True})
        assert calls["n"] == 3


def test_no_cache_when_truncated(llama):
    install = llama
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat("cut off", finish="length"))

    with TestClient(main.app) as c:
        install(handler)
        body = {"text": "Long text", "target_lang": "vi"}
        c.post("/v1/translate", json=body)
        c.post("/v1/translate", json=body)
        assert calls["n"] == 2  # finish=length không được cache


def test_stream_output(llama):
    install = llama

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, content=_sse("Xin ", "chào", ""), headers={"content-type": "text/event-stream"})

    with TestClient(main.app) as c:
        install(handler)
        r = c.post("/v1/translate/stream", json={"text": "Hello", "target_lang": "vi"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [line[6:] for line in r.text.split("\n") if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    assert [json.loads(e)["delta"] for e in events[:-1] if "delta" in json.loads(e)] == ["Xin ", "chào"]


def test_stream_connect_error_returns_502(llama):
    install = llama

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with TestClient(main.app) as c:
        install(handler)
        r = c.post("/v1/translate/stream", json={"text": "Hello", "target_lang": "vi"})
    assert r.status_code == 502


def test_stream_upstream_status_returns_502(llama):
    install = llama

    def handler(request):
        return httpx.Response(503, json={"error": "loading"})

    with TestClient(main.app) as c:
        install(handler)
        r = c.post("/v1/translate/stream", json={"text": "Hello", "target_lang": "vi"})
    assert r.status_code == 502


def test_chrf():
    spec = importlib.util.spec_from_file_location("eval_script", ROOT / "scripts" / "eval.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    assert ev.chrf("Xin chào bạn", "Xin chào bạn") == pytest.approx(1.0)
    assert ev.chrf("abcdef", "uvwxyz") == 0.0


def test_file_log_gets_info_once(tmp_path):
    main.setup_file_logging(str(tmp_path))
    main.setup_file_logging(str(tmp_path))  # gọi lần 2 không được thêm handler
    try:
        main.logger.info("probe line")
        for h in main.logger.handlers:
            h.flush()
        lines = next(tmp_path.glob("????-??-??.log")).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1 and "OK" in lines[0] and "probe line" in lines[0]
    finally:
        for name in ("uvicorn.error", "uvicorn.access"):
            lg = logging.getLogger(name)
            for h in list(lg.handlers):
                if getattr(h, "baseFilename", "").startswith(str(tmp_path)):
                    lg.removeHandler(h)
                    h.close()
            lg.setLevel(logging.NOTSET)
