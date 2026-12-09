# code -> (English name, Chinese name). Model yêu cầu tên đầy đủ trong prompt.
LANGS: dict[str, tuple[str, str]] = {
    "zh": ("Chinese", "中文"), "en": ("English", "英语"), "fr": ("French", "法语"),
    "pt": ("Portuguese", "葡萄牙语"), "es": ("Spanish", "西班牙语"), "ja": ("Japanese", "日语"),
    "tr": ("Turkish", "土耳其语"), "ru": ("Russian", "俄语"), "ar": ("Arabic", "阿拉伯语"),
    "ko": ("Korean", "韩语"), "th": ("Thai", "泰语"), "it": ("Italian", "意大利语"),
    "de": ("German", "德语"), "vi": ("Vietnamese", "越南语"), "ms": ("Malay", "马来语"),
    "id": ("Indonesian", "印尼语"), "tl": ("Filipino", "菲律宾语"), "hi": ("Hindi", "印地语"),
    "zh-TR": ("Traditional Chinese", "繁体中文"), "pl": ("Polish", "波兰语"),
    "cs": ("Czech", "捷克语"), "nl": ("Dutch", "荷兰语"), "km": ("Khmer", "高棉语"),
    "my": ("Burmese", "缅甸语"), "fa": ("Persian", "波斯语"), "gu": ("Gujarati", "古吉拉特语"),
    "ur": ("Urdu", "乌尔都语"), "te": ("Telugu", "泰卢固语"), "mr": ("Marathi", "马拉地语"),
    "he": ("Hebrew", "希伯来语"), "bn": ("Bengali", "孟加拉语"), "ta": ("Tamil", "泰米尔语"),
    "uk": ("Ukrainian", "乌克兰语"), "bo": ("Tibetan", "藏语"), "ug": ("Uyghur", "维吾尔语"),
    "yue": ("Cantonese", "粤语"), "el": ("Greek", "希腊语"), "ro": ("Romanian", "罗马尼亚语"),
    "hu": ("Hungarian", "匈牙利语"), "bg": ("Bulgarian", "保加利亚语"), "sr": ("Serbian", "塞尔维亚语"),
    "hr": ("Croatian", "克罗地亚语"), "sk": ("Slovak", "斯洛伐克语"), "sl": ("Slovenian", "斯洛文尼亚语"),
    "lt": ("Lithuanian", "立陶宛语"), "lv": ("Latvian", "拉脱维亚语"), "et": ("Estonian", "爱沙尼亚语"),
    "fi": ("Finnish", "芬兰语"), "sv": ("Swedish", "瑞典语"), "da": ("Danish", "丹麦语"),
    "nb": ("Norwegian", "挪威语"), "is": ("Icelandic", "冰岛语"), "sw": ("Swahili", "斯瓦希里语"),
    "ne": ("Nepali", "尼泊尔语"), "si": ("Sinhala", "僧伽罗语"), "af": ("Afrikaans", "南非荷兰语"),
}


def resolve(lang: str) -> tuple[str, str]:
    """Nhận mã ('vi') hoặc tên đầy đủ ('Vietnamese'); tên lạ được truyền thẳng cho model."""
    if lang in LANGS:
        return LANGS[lang]
    for en, zh in LANGS.values():
        if lang.lower() == en.lower() or lang == zh:
            return en, zh
    return lang, lang
