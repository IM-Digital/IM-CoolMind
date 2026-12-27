"""Чистая логика. Все проценты CPU относятся ко всей машине."""

from datetime import datetime, timedelta

from .i18n import tr


def cpu_share(delta, elapsed, cores):
    if elapsed <= 0 or cores <= 0:
        return 0.0
    return round(min(100.0, max(0.0, delta * 100 / (cores * elapsed))), 3)


def day_parts(start, end):
    """Делим непрерывный отрезок по локальным полуночям, включая смену времени."""
    while start < end:
        here = datetime.fromtimestamp(start)
        tomorrow = datetime.combine(here.date() + timedelta(days=1), datetime.min.time())
        stop = min(end, tomorrow.timestamp())
        if stop <= start:
            return
        yield here.date().isoformat(), start, stop
        start = stop


def valid_gap(previous, now, interval):
    return previous is not None and 0 < now - previous <= max(2 * interval, interval + 2)


class Analyzer:
    def __init__(self, last_alerts=None):
        self.last_alerts = dict(last_alerts or {})
        self.reset()

    def reset(self):
        self.previous = None
        self.unplugged = False
        self.hot_since = None
        self.runs = {}

    def step(self, now, metrics, rows, cfg):
        """Возвращает процессы, подтверждённые эпизоды, время батареи и уведомления."""
        if not valid_gap(self.previous, now, cfg["interval_seconds"]):
            self.reset()
        unplugged = metrics.get("plugged") is False
        battery = now - self.previous if unplugged and self.unplugged else 0
        self.previous = now
        self.unplugged = unplugged
        runs, heavy, episodes = {}, [], []
        for row in rows:
            if row["cpu"] <= cfg["heavy_cpu_pct"]:
                continue
            key = (row["pid"], row["created"])
            start, peak = self.runs.get(key, (now, 0))
            runs[key] = start, max(peak, row["cpu"])
            if now - start >= cfg["heavy_seconds"]:
                heavy.append(row)
                episodes.append(dict(row, start=start, end=now, peak=runs[key][1]))
        self.runs = runs

        alerts = {}
        temp = metrics.get("cpu_temp")
        if temp is not None and temp > cfg["hot_cpu_c"]:
            if self.hot_since is None:
                self.hot_since = now
            if now - self.hot_since >= cfg["hot_seconds"]:
                alerts["hot"] = tr(
                    "CPU {temperature:.0f} °C. Температура выше {threshold:g} °C "
                    "уже {seconds} с. Снизьте нагрузку и проверьте вентиляцию.",
                    "CPU at {temperature:.0f} °C. The temperature has stayed above {threshold:g} °C "
                    "for {seconds} s. Reduce the workload and check airflow.",
                ).format(
                    temperature=temp, threshold=cfg["hot_cpu_c"], seconds=int(now - self.hot_since)
                )
        else:
            self.hot_since = None
        charge = metrics.get("battery_percent")
        load = max(metrics.get("cpu") or 0, metrics.get("gpu_load") or 0)
        if (unplugged and charge is not None and charge < cfg["low_battery_pct"]
                and load >= cfg["high_load_pct"]):
            alerts["battery"] = tr(
                "Осталось {charge:.0f}% заряда при высокой нагрузке. Сохраните работу и подключите питание.",
                "{charge:.0f}% battery remaining under heavy load. Save your work and plug in.",
            ).format(charge=charge)
        for kind in list(alerts):
            last = self.last_alerts.get(kind)
            if last is not None and 0 <= now - last < cfg["notification_cooldown_seconds"]:
                del alerts[kind]
            else:
                self.last_alerts[kind] = now
        return heavy, episodes, battery, alerts
