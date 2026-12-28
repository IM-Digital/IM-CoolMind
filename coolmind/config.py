"""Настройки пользователя. Неверное значение не может разрешить автооптимизацию."""

import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

TEMPLATE = Path(__file__).resolve().parent.parent / "config.json"
LIMITS = {
    "interval_seconds": (1, 60),
    "retention_days": (0, 365),
    "heavy_cpu_pct": (0.1, 100),
    "heavy_seconds": (1, 86400),
    "hot_cpu_c": (50, 110),
    "hot_seconds": (1, 3600),
    "low_battery_pct": (1, 100),
    "high_load_pct": (1, 100),
    "notification_cooldown_seconds": (600, 86400),
}


def validate(config):
    if not isinstance(config, dict) or config.get("mode") not in ("advice", "auto"):
        raise ValueError("mode")
    # У версии 1.0 нет поля языка. Сохраняем её русский интерфейс и сам файл.
    if config.get("language", "ru") not in ("en", "ru"):
        raise ValueError("language")
    for field in ("auto_power_plan", "allow_process_changes"):
        if type(config.get(field)) is not bool:
            raise ValueError(field)
    for field in ("whitelist", "process_allowlist"):
        names = config.get(field)
        if not isinstance(names, list) or not all(
            isinstance(name, str) and name == name.strip() and name.lower().endswith(".exe")
            and len(name) > 4 and not any(c in name for c in '\\/:*?"<>|')
            for name in names
        ):
            raise ValueError(field)
    for field, (lo, hi) in LIMITS.items():
        value = config.get(field)
        if (type(value) not in (int, float) or not lo <= value <= hi
                or not math.isfinite(value) or field == "retention_days" and type(value) is not int):
            raise ValueError(field)
    return {"language": "ru", **config}


def defaults():
    return validate(json.loads(TEMPLATE.read_text(encoding="utf-8-sig")))


def read_config(path):
    return validate(json.loads(path.read_text(encoding="utf-8-sig")))


def initial_language(path):
    try:
        return read_config(path)["language"]
    except FileNotFoundError:
        return defaults()["language"]
    except (OSError, ValueError, RecursionError):
        return "en"


def save_config(path, config):
    content = json.dumps(validate(config), ensure_ascii=False, indent=2) + "\n"
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as f:
        temp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
