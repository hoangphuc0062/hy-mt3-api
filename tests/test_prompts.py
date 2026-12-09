from app.prompts import build_prompt
from app.languages import resolve


def test_resolve():
    assert resolve("vi")[0] == "Vietnamese"
    assert resolve("vietnamese")[0] == "Vietnamese"
    assert resolve("Klingon") == ("Klingon", "Klingon")


def test_prompt_en():
    p = build_prompt("Hello", "vi")
    assert "into Vietnamese" in p and p.endswith("\n\nHello")


def test_prompt_zh_glossary():
    p = build_prompt("Hi", "zh", zh_prompt=True, glossary={"AI": "人工智能"})
    assert "AI 翻译成 人工智能" in p and "翻译为 中文" in p
