from .languages import resolve


def build_prompt(text: str, target: str, *, zh_prompt: bool = False, glossary: dict[str, str] | None = None,
                 style: str | None = None, html: bool = False) -> str:
    en, zh = resolve(target)
    if zh_prompt:
        base = f"将以下文本翻译为 {zh}，注意**只需要输出翻译后的结果，不要额外解释**："
    else:
        base = (f"Translate the following text into {en}. Note that you should "
                "**only output the translated result without any additional explanation**:")
    if html:
        base += " Preserve all HTML tags exactly and translate only the text content."
    parts = []
    if glossary:
        if zh_prompt:
            refs = "\n".join(f"{k} 翻译成 {v}" for k, v in glossary.items())
            parts.append(f"参考下面的翻译：\n{refs}\n")
        else:
            refs = "\n".join(f"{k} translates to {v}" for k, v in glossary.items())
            parts.append(f"Reference the following translations:\n{refs}\n")
    if style:
        parts.append(f"请将以下文本翻译为 {zh}。\n注意翻译的风格要严格符合【**{style}**】\n\n{text}")
        return "\n".join(parts[:-1] + [parts[-1]])
    parts.append(f"{base}\n\n{text}")
    return "\n".join(parts)
