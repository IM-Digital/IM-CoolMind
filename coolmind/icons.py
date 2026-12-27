"""Путь к готовому значку при запуске из исходников."""

from pathlib import Path

ICON_PATH = Path(__file__).resolve().parent.parent / "IM-CoolMind.ico"
