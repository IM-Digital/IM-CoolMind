"""Язык интерфейса. Выбор общий для трея, сбора данных и уведомлений."""

from contextlib import contextmanager
from contextvars import ContextVar

_language = "ru"
_report_language = ContextVar("report_language", default=None)


def set_language(language: str) -> None:
    global _language
    if language not in ("en", "ru"):
        raise ValueError("language")
    _language = language


def get_language() -> str:
    return _report_language.get() or _language


def tr(ru: str, en: str) -> str:
    return en if get_language() == "en" else ru


@contextmanager
def report_language(language):
    """При формировании отчёта не меняем язык сообщений в других потоках."""
    token = _report_language.set(language)
    try:
        yield
    finally:
        _report_language.reset(token)
