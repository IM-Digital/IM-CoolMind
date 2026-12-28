"""Создание автономного HTML-отчёта IM-CoolMind."""

from __future__ import annotations

import base64
import hashlib
from html import escape
import json
import os
from pathlib import Path
import re
import tempfile


_RESOURCES = Path(__file__).resolve().parent
_PLACEHOLDERS = re.compile(r"@@(?:POLICY|VENDOR|DATA)@@")
_TEXT_PLACEHOLDERS = re.compile(r"@@(LANG|TEXT|[a-z][A-Za-z]*)@@")
_SCRIPT_END = re.compile(r"</script[\s/>]", re.IGNORECASE)
_SOURCE_MAP = re.compile(r"^[ \t]*//[#@][ \t]*sourceMappingURL=[^\n]*\s*\Z", re.MULTILINE)

_TEXT = {
    "ru": {
        "month": "Месяц",
        "halfyear": "6 месяцев",
        "year": "1 год",
        "all": "Всё время",
        "intervalLong": "Точки по {days} дн.",
        "coverage": "Сохранённые замеры с {fromDate} по {toDate}.",
        "noCoverage": "За выбранный период сохранённых замеров нет.",
        "retention": "Хранение истории по настройкам: {days} дн.",
        "retentionAll": "Срок хранения истории не ограничен.",
        "batteryLong": "Измеренное время работы от батареи по интервалам графика.",
        "heatTitle": "Эпизоды нагрева CPU",
        "heatInfo": "Непрерывные замеры выше {threshold} не менее {minimum}. Используются текущие пороги. Для старых замеров интервал берётся из настроек.",
        "heatEmpty": "Эпизодов по текущим порогам нет.",
        "heatMissing": "За этот период нет замеров температуры CPU.",
        "heatCoincidence": "Процессы с наибольшей сохранённой нагрузкой в тот же период. Совпадение по времени не устанавливает причину нагрева.",
        "heatPeak": "Пик {value}",
        "heatLimit": "Показаны последние {shown} из {total} эпизодов.",
        "title": "Нагрузка и охлаждение",
        "skip": "К содержимому отчёта",
        "noScript": "Для просмотра данных и графиков в этом отчёте нужен JavaScript.",
        "snapshot": "Последний сохранённый замер",
        "cpu": "Загрузка CPU",
        "ram": "Использование ОЗУ",
        "cpuTemperature": "Температура CPU",
        "gpuTemperature": "Температура GPU",
        "missing": "Нет данных",
        "history": "История нагрузки",
        "period": "Период отчёта",
        "today": "Сегодня",
        "week": "7 дней",
        "usage": "Загрузка CPU и ОЗУ",
        "ramLabel": "ОЗУ",
        "usageChart": "График загрузки CPU и ОЗУ",
        "noSamples": "Нет замеров за этот период",
        "temperature": "Температура",
        "temperatureChart": "График температуры CPU и GPU",
        "battery": "Работа от батареи",
        "batteryInfo": "Время по сохранённым замерам",
        "batteryChart": "График времени работы от батареи",
        "topCpu": "Топ процессов по CPU",
        "topCpuInfo": "Пик загрузки CPU в процентах от всей системы",
        "process": "Процесс",
        "cpuPeak": "Пик CPU",
        "processEmpty": "За этот период нет данных о процессах.",
        "topRam": "Топ процессов по ОЗУ",
        "topRamInfo": "Пик объёма памяти среди записанных срезов",
        "ramPeak": "Пик ОЗУ",
        "browserNote": "Краткий пик или большой объём памяти сами по себе не доказывают перегрев. Для поиска вкладки сопоставьте PID с диспетчером задач браузера. Названия и адреса страниц не сохраняются.",
        "heavy": "Устойчивая нагрузка по дням",
        "heavyInfo": "Эпизоды длительной нагрузки CPU среди сохранённых измерений.",
        "heavyEmpty": "Нет записей за этот период.",
        "current": "Датчики и питание",
        "currentInfo": "Дополнительные показатели последнего замера",
        "gpu": "Загрузка GPU",
        "batteryPercent": "Заряд батареи",
        "powerSource": "Источник питания",
        "batteryWear": "Износ батареи",
        "powerPlan": "План электропитания",
        "powerMode": "Режим питания",
        "diskRead": "Чтение диска",
        "diskWrite": "Запись на диск",
        "sensorSource": "Источник показаний датчиков",
        "netSent": "Отправка по сети",
        "netRecv": "Получение по сети",
        "fans": "Вентиляторы",
        "care": "Уход за ноутбуком",
        "careCharge": "Если ноутбук обычно подключён к сети, включите лимит заряда 80 %, если производитель предусмотрел такую настройку. Избегайте длительного хранения батареи при заряде 100 %.",
        "careVentilation": "Поставьте ноутбук на твёрдую поверхность или устойчивую подставку, которая оставляет вентиляционные отверстия открытыми.",
        "careService": "При длительном перегреве обратитесь в сервис для диагностики и чистки вентиляторов. Специалист сможет проверить, нужно ли заменить термопасту.",
        "memoryUnit": "МиБ",
        "fanUnit": "об/мин",
        "rateUnits": ["Б/с", "КиБ/с", "МиБ/с", "ГиБ/с"],
        "hourUnit": "ч",
        "minuteUnit": "мин",
        "secondUnit": "с",
        "dateTime": "{date} {time}",
        "generated": "Отчёт сформирован {date}",
        "adviceMode": "Режим советов",
        "autoMode": "Автоматический режим",
        "paused": "Сбор на паузе",
        "noSnapshot": "Замеры ещё не сохранены",
        "pluggedIn": "От сети",
        "onBattery": "От батареи",
        "heavyCriteria": "Эпизод фиксируется, если процесс использует больше {cpu} ресурсов CPU всей системы не менее {duration} подряд по сохранённым замерам.",
        "chartUnavailable": "График недоступен. {summary}",
        "seriesEmpty": "{series}: нет замеров",
        "seriesRange": "от {low} до {high}",
        "batteryToday": "Время по часам, по сохранённым замерам",
        "batteryWeek": "Время по дням, по сохранённым замерам",
        "batterySummary": "Время от батареи: {duration}",
        "check": "Что проверить",
        "unknownDate": "Дата не указана",
        "peak": "Пик {cpu}",
        "unknownPeak": "Пик неизвестен",
        "noEpisodes": "Устойчивых эпизодов в сохранённых замерах за этот период нет.",
        "intervalToday": "Сегодня · точки по 5 минут",
        "intervalWeek": "Последние 7 дней · точки по 1 часу",
    },
    "en": {
        "month": "Month",
        "halfyear": "6 months",
        "year": "1 year",
        "all": "All time",
        "intervalLong": "{days}-day intervals",
        "coverage": "Saved readings from {fromDate} to {toDate}.",
        "noCoverage": "There are no saved readings in this period.",
        "retention": "Configured history retention: {days} days.",
        "retentionAll": "History retention has no time limit.",
        "batteryLong": "Recorded battery time per chart interval.",
        "heatTitle": "CPU heat episodes",
        "heatInfo": "Continuous readings above {threshold} for at least {minimum}. The report uses current thresholds and uses the configured interval for older samples.",
        "heatEmpty": "No episodes match the current thresholds.",
        "heatMissing": "There are no CPU temperature readings for this period.",
        "heatCoincidence": "Processes with the highest recorded CPU usage during the same period. Timing alone cannot establish the cause of heating.",
        "heatPeak": "Peak {value}",
        "heatLimit": "Showing the latest {shown} of {total} episodes.",
        "title": "System Load and Cooling",
        "skip": "Skip to report content",
        "noScript": "Enable JavaScript to view the data and charts in this report.",
        "snapshot": "Latest saved reading",
        "cpu": "CPU usage",
        "ram": "Memory usage",
        "cpuTemperature": "CPU temperature",
        "gpuTemperature": "GPU temperature",
        "missing": "No data",
        "history": "System Load History",
        "period": "Report period",
        "today": "Today",
        "week": "7 days",
        "usage": "CPU and Memory Usage",
        "ramLabel": "Memory",
        "usageChart": "CPU and memory usage chart",
        "noSamples": "No readings for this period",
        "temperature": "Temperature",
        "temperatureChart": "CPU and GPU temperature chart",
        "battery": "Time on Battery",
        "batteryInfo": "Time based on saved readings",
        "batteryChart": "Time on battery chart",
        "topCpu": "Top Processes by CPU Usage",
        "topCpuInfo": "Peak CPU usage as a percentage of total system CPU capacity",
        "process": "Process",
        "cpuPeak": "Peak CPU usage",
        "processEmpty": "No process data for this period.",
        "topRam": "Top Processes by Memory Usage",
        "topRamInfo": "Peak memory usage across saved readings",
        "ramPeak": "Peak memory usage",
        "browserNote": "Brief CPU spikes and high memory usage alone are insufficient to diagnose overheating. To identify a browser tab, match the PID in the browser's task manager. The report does not store page titles or URLs.",
        "heavy": "Sustained CPU Usage by Day",
        "heavyInfo": "Periods of sustained CPU usage in the saved readings.",
        "heavyEmpty": "No records for this period.",
        "current": "Sensors and Power",
        "currentInfo": "Additional metrics from the latest reading",
        "gpu": "GPU usage",
        "batteryPercent": "Battery charge",
        "powerSource": "Power source",
        "batteryWear": "Battery wear",
        "powerPlan": "Power plan",
        "powerMode": "Power mode",
        "diskRead": "Disk read speed",
        "diskWrite": "Disk write speed",
        "sensorSource": "Sensor data source",
        "netSent": "Network upload speed",
        "netRecv": "Network download speed",
        "fans": "Fans",
        "care": "Laptop Care",
        "careCharge": "If you usually keep your laptop plugged in, set an 80% charge limit if the manufacturer provides that option. Avoid storing the battery at 100% charge for long periods.",
        "careVentilation": "Place your laptop on a hard surface or a stable stand that keeps its vents clear.",
        "careService": "If overheating persists, have a technician diagnose the issue, clean the fans, and check whether the thermal paste needs to be replaced.",
        "memoryUnit": "MiB",
        "fanUnit": "RPM",
        "rateUnits": ["B/s", "KiB/s", "MiB/s", "GiB/s"],
        "hourUnit": "hr",
        "minuteUnit": "min",
        "secondUnit": "sec",
        "dateTime": "{date}, {time}",
        "generated": "Report generated {date}",
        "adviceMode": "Advice mode",
        "autoMode": "Automatic mode",
        "paused": "Data collection paused",
        "noSnapshot": "No readings have been saved yet",
        "pluggedIn": "Plugged in",
        "onBattery": "On battery",
        "heavyCriteria": "An episode is recorded when a process uses more than {cpu} of total system CPU capacity for at least {duration} continuously in the saved readings.",
        "chartUnavailable": "Chart unavailable. {summary}",
        "seriesEmpty": "{series}: no readings",
        "seriesRange": "{low} to {high}",
        "batteryToday": "Hourly time based on saved readings",
        "batteryWeek": "Daily time based on saved readings",
        "batterySummary": "Time on battery: {duration}",
        "check": "What to check",
        "unknownDate": "Date unavailable",
        "peak": "Peak {cpu}",
        "unknownPeak": "Peak unavailable",
        "noEpisodes": "No sustained CPU usage episodes in the saved readings for this period.",
        "intervalToday": "Today · 5-minute intervals",
        "intervalWeek": "Last 7 days · 1-hour intervals",
    },
}


def _csp_hash(source: str) -> str:
    digest = hashlib.sha256(source.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def _script_json(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return encoded.translate({ord("<"): r"\u003c", ord(">"): r"\u003e", ord("&"): r"\u0026"})


def _render_report(data: dict) -> str:
    template = (_RESOURCES / "dashboard.html").read_text(encoding="utf-8")
    template = template.replace("@@ICON@@", (_RESOURCES / "icon.svg").read_text(encoding="utf-8"))
    language = "en" if data.get("language") == "en" else "ru"
    translations = _TEXT[language]

    def localize(match: re.Match[str]) -> str:
        key = match[1]
        if key == "LANG":
            return "en-US" if language == "en" else "ru"
        if key == "TEXT":
            return _script_json(translations)
        return escape(translations[key])

    template = _TEXT_PLACEHOLDERS.sub(localize, template)
    vendor = (_RESOURCES / "vendor" / "chart.umd.js").read_text(encoding="utf-8-sig")
    vendor = _SOURCE_MAP.sub("", vendor)
    if _SCRIPT_END.search(vendor):
        raise ValueError("Невозможно безопасно встроить сценарий Chart.js в отчёт.")

    style = template.split('<style>', 1)[1].split('</style>', 1)[0]
    script = template.split('<script id="dashboard">', 1)[1].split('</script>', 1)[0]
    policy = (
        "default-src 'none'; base-uri 'none'; form-action 'none'; "
        f"style-src {_csp_hash(style)}; "
        f"script-src {_csp_hash(vendor)} {_csp_hash(script)}"
    )
    values = {"@@POLICY@@": policy, "@@VENDOR@@": vendor, "@@DATA@@": _script_json(data)}
    return _PLACEHOLDERS.sub(lambda match: values[match.group()], template)


def write_report(path: Path, data: dict) -> None:
    """Записать отчёт, заменив предыдущую версию только после полной записи."""
    report = _render_report(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(report)
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
