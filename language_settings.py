"""界面语言持久化与系统语言解析。"""
from __future__ import annotations

import json
import locale
import os
import sys
from contextvars import ContextVar
from pathlib import Path

SUPPORTED_LANGUAGES = ("auto", "zh-CN", "en")
FILENAME = "language-settings.json"
_language = ContextVar("ui_language", default="zh-CN")


def translate(zh: str, en: str, **params) -> str:
    """仅翻译调用处的应用模板；参数和底层原始错误不参与翻译。"""
    return (en if _language.get() == "en" else zh).format(**params)


def _macos_ui_language() -> str:
    """读取 LaunchServices 提供的首选语言，不依赖终端继承的环境变量。"""
    try:
        from Foundation import NSLocale
        languages = NSLocale.preferredLanguages()
        return str(languages[0]) if languages else ""
    except (ImportError, AttributeError, IndexError, TypeError, OSError):
        return ""


def system_ui_language() -> str:
    """优先桌面系统语言，失败后尝试区域设置，最终回退英文。"""
    tag = ""
    if sys.platform == "darwin":
        tag = _macos_ui_language()
    elif os.name == "nt":
        try:
            import ctypes
            tag = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        except (AttributeError, OSError, ValueError):
            tag = ""
    if not tag:
        try:
            tag = locale.getlocale()[0] or ""
        except (ValueError, OSError):
            tag = ""
    return "zh-CN" if tag.lower().startswith("zh") else "en"


def resolve_language(preference: str, system_language: str | None = None) -> str:
    if preference == "zh-CN":
        return "zh-CN"
    if preference == "en":
        return "en"
    if preference == "auto":
        return "zh-CN" if (system_language or system_ui_language()).lower().startswith("zh") else "en"
    return resolve_language("auto", system_language)


def load_language(path: Path) -> str:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8")).get("language")
        return value if isinstance(value, str) and value in SUPPORTED_LANGUAGES else "auto"
    except (OSError, ValueError, TypeError, AttributeError):
        return "auto"


def save_language(path: Path, value: str) -> str:
    if not isinstance(value, str) or value not in SUPPORTED_LANGUAGES:
        value = "auto"
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(json.dumps({"language": value}, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(target)
    return value
