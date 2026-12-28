"""Локальная история и агрегирование без выгрузки всех замеров в память."""

from calendar import monthrange
from collections import deque
from datetime import date, datetime, time, timedelta
import json
import sqlite3

from .analysis import day_parts, valid_gap
from .categories import describe
from .i18n import report_language
from .sensors import localize_power_mode


def midnight(day):
    return datetime.combine(day, time.min).timestamp()


def months_before(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def leaders(rows, measured=True):
    # Один процесс может одновременно входить в оба списка.
    cpu = sorted(rows, key=lambda r: (-r["cpu"], -r["ram_mb"]))[:10] if measured else []
    ram = sorted(rows, key=lambda r: -r["ram_mb"])[:10]
    return {r["pid"]: r for r in cpu + ram}.values()


class History:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=3)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA auto_vacuum = INCREMENTAL;
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;
            PRAGMA cache_size = -1536;
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS samples(
                id INTEGER PRIMARY KEY, ts REAL NOT NULL, cpu REAL, ram REAL,
                cpu_temp REAL, gpu_temp REAL, battery_seconds REAL, info TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_time ON samples(ts);
            CREATE TABLE IF NOT EXISTS leaders(
                sample INTEGER REFERENCES samples(id) ON DELETE CASCADE,
                pid INTEGER, created REAL, name TEXT, code TEXT, cpu REAL, ram_mb REAL,
                PRIMARY KEY(sample, pid)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS episodes(
                pid INTEGER, created REAL, name TEXT, code TEXT,
                start REAL, end REAL, peak REAL, PRIMARY KEY(pid, created, start)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS alerts(kind TEXT PRIMARY KEY, ts REAL);
        """)
        self.last_cleanup = None

    def close(self):
        self.db.close()

    def last_alerts(self):
        return dict(self.db.execute("SELECT kind, ts FROM alerts"))

    def save(self, now, metrics, rows, episodes, battery, alerts, days):
        with self.db:
            if self.last_cleanup is None or abs(now - self.last_cleanup) >= 3600:
                self.prune(now, days)
            extra = {k: v for k, v in metrics.items() if k not in ("cpu", "ram", "cpu_temp", "gpu_temp")}
            sample = self.db.execute(
                "INSERT INTO samples(ts,cpu,ram,cpu_temp,gpu_temp,battery_seconds,info) VALUES(?,?,?,?,?,?,?)",
                (now, metrics.get("cpu"), metrics.get("ram"), metrics.get("cpu_temp"),
                 metrics.get("gpu_temp"), battery if metrics.get("plugged") is not None else None,
                 json.dumps(extra, ensure_ascii=False, allow_nan=False, separators=(",", ":"))),
            ).lastrowid
            measured = metrics.get("cpu") is not None
            self.db.executemany(
                "INSERT INTO leaders VALUES(?,?,?,?,?,?,?)",
                ((sample, r["pid"], r["created"], r["name"], r["code"],
                  r["cpu"] if measured else None, r["ram_mb"]) for r in leaders(rows, measured)),
            )
            self.db.executemany("""
                INSERT INTO episodes VALUES(:pid,:created,:name,:code,:start,:end,:peak)
                ON CONFLICT(pid,created,start) DO UPDATE SET end=excluded.end,peak=excluded.peak
                """, episodes)
            self.db.executemany("INSERT OR REPLACE INTO alerts VALUES(?,?)",
                                ((key, now) for key in alerts))

    def prune(self, now, days):
        if days == 0:
            self.last_cleanup = now
            return
        cutoff = now - days * 86400
        # Небольшие транзакции ограничивают размер WAL при уменьшении срока хранения.
        while True:
            with self.db:
                count = self.db.execute("""
                    DELETE FROM samples WHERE id IN
                    (SELECT id FROM samples WHERE ts < ? ORDER BY ts LIMIT 1000)
                    """, (cutoff,)).rowcount
            if count < 1000:
                break
        self.db.execute("DELETE FROM episodes WHERE end < ?", (cutoff,))
        self.db.execute("DELETE FROM alerts WHERE ts < ?", (cutoff,))
        self.db.execute("PRAGMA incremental_vacuum(512)")
        self.last_cleanup = now

    def latest(self):
        row = self.db.execute("SELECT * FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
        if not row:
            return {}
        return dict(json.loads(row["info"]), **{k: row[k] for k in ("cpu", "ram", "cpu_temp", "gpu_temp")})

    def tops(self, start, end):
        # Одна группировка для двух таблиц. Пики могли наблюдаться в разное время.
        sql = """
            WITH peaks AS (
                SELECT pid,created,name,code,MAX(l.cpu) AS cpu,MAX(l.ram_mb) AS ram_mb
                FROM samples s JOIN leaders l ON s.id=l.sample
                WHERE s.ts BETWEEN ? AND ? GROUP BY pid,created
            )
            SELECT 'cpu' AS kind,* FROM (SELECT * FROM peaks WHERE cpu IS NOT NULL
                                        ORDER BY cpu DESC, name, pid LIMIT 10)
            UNION ALL
            SELECT 'ram' AS kind,* FROM (SELECT * FROM peaks ORDER BY ram_mb DESC, name, pid LIMIT 10)
        """
        rows = [dict(r, **describe(r["code"])) for r in self.db.execute(sql, (start, end))]
        return [r for r in rows if r["kind"] == "cpu"], [r for r in rows if r["kind"] == "ram"]

    def episodes(self, start, end):
        grouped = {}
        for row in self.db.execute("SELECT * FROM episodes WHERE end>? AND start<?", (start, end)):
            for day, a, b in day_parts(max(row["start"], start), min(row["end"], end)):
                key = day, row["pid"], row["created"]
                entry = grouped.setdefault(key, dict(day=date.fromisoformat(day).strftime("%d.%m.%Y"),
                    pid=row["pid"], name=row["name"], seconds=0, cpu=0, **describe(row["code"])))
                entry["seconds"] += b - a
                entry["cpu"] = max(entry["cpu"], row["peak"])
        return sorted(grouped.values(), key=lambda x: -x["seconds"])

    def period(self, start, end, bucket):
        if bucket == 300:
            fmt = "%H:%M"
        elif bucket == 3600:
            fmt = "%d.%m %H:%M"
        else:
            fmt = "%d.%m.%Y"
        points = []
        sql = """
            SELECT CAST((ts-?)/? AS INT) AS slot, AVG(cpu) AS cpu, AVG(ram) AS ram,
                   AVG(cpu_temp) AS cpu_temp, AVG(gpu_temp) AS gpu_temp
            FROM samples WHERE ts BETWEEN ? AND ? GROUP BY slot ORDER BY slot
        """
        previous = None
        for row in self.db.execute(sql, (start, bucket, start, end)):
            stamp = start + row["slot"] * bucket
            while previous is not None and stamp > previous + bucket:
                previous += bucket
                points.append(dict(label=datetime.fromtimestamp(previous).strftime(fmt),
                                   cpu=None, ram=None, cpu_temp=None, gpu_temp=None))
            previous = stamp
            point = {"label": datetime.fromtimestamp(stamp).strftime(fmt)}
            for key in ("cpu", "ram", "cpu_temp", "gpu_temp"):
                point[key] = round(row[key], 2) if row[key] is not None else None
            points.append(point)
        top_cpu, top_ram = self.tops(start, end)
        battery = (self.battery(start, end, bucket == 3600) if bucket <= 3600
                   else self.long_battery(start, end, bucket))
        return dict(points=points, battery=battery, bucket=bucket,
                    top_cpu=top_cpu, top_ram=top_ram,
                    heavy=self.episodes(start, end))

    def heat(self, start, end, cfg):
        """Эпизоды CPU по текущему порогу, без склейки пропусков и пауз."""
        recent = deque(maxlen=30)
        number = 0
        has_readings = False
        episode = None
        threshold = cfg["hot_cpu_c"]
        minimum = cfg["hot_seconds"]

        def finish(item):
            nonlocal number
            if item and item["end"] - item["start"] >= minimum:
                recent.append(item)
                number += 1

        for ts, temp, interval, continues in self.db.execute("""
            SELECT ts, cpu_temp, json_extract(info, '$.poll_seconds'),
                   json_extract(info, '$.sample_continues')
            FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts, id
        """, (start, end)):
            has_readings |= temp is not None
            if temp is None or temp <= threshold:
                finish(episode)
                episode = None
                continue
            # Старые замеры не содержат интервал и признак перезапуска.
            interval = interval if interval is not None else cfg["interval_seconds"]
            if episode and (continues == 0 or not valid_gap(episode["end"], ts, interval)):
                finish(episode)
                episode = None
            if episode is None:
                episode = dict(start=ts, end=ts, peak=temp)
            else:
                episode["end"] = ts
                episode["peak"] = max(episode["peak"], temp)
        finish(episode)

        for entry in recent:
            entry["seconds"] = entry["end"] - entry["start"]
            entry["processes"] = [dict(row) for row in self.db.execute("""
                SELECT l.name, MAX(l.cpu) AS cpu
                FROM samples s JOIN leaders l ON l.sample = s.id
                WHERE s.ts BETWEEN ? AND ? AND l.cpu > 0
                GROUP BY l.name ORDER BY cpu DESC, l.name LIMIT 3
            """, (entry["start"], entry["end"]))]
        return dict(episodes=list(reversed(recent)), total=number,
                    has_readings=has_readings, threshold=threshold, minimum=minimum)

    def battery(self, start, end, weekly):
        fmt = "%d.%m" if weekly else "%H:00"
        result = {}
        for ts, seconds in self.db.execute("""
            SELECT ts,battery_seconds FROM samples WHERE ts BETWEEN ? AND ?
            AND battery_seconds IS NOT NULL ORDER BY ts
            """, (start, end)):
            here = datetime.fromtimestamp(ts)
            label = here.strftime(fmt)
            result.setdefault(label, 0.0)
            if not seconds:
                continue
            # При попадании замера на границу корзины делим время между ними.
            boundary = (midnight(here.date()) if weekly
                        else here.replace(minute=0, second=0, microsecond=0).timestamp())
            begin = max(start, ts - seconds)
            if begin < boundary:
                old = datetime.fromtimestamp(begin).strftime(fmt)
                result[old] = result.get(old, 0) + boundary - begin
            result[label] += ts - max(boundary, begin)
        return [dict(label=label, seconds=round(seconds, 2)) for label, seconds in result.items()]

    def long_battery(self, start, end, bucket):
        # Разносим измеренный отрезок по корзинам на границах периодов.
        sql = """
            WITH readings AS (
                SELECT CAST((ts - :start) / :bucket AS INT) AS slot,
                       ts, MAX(:start, ts - battery_seconds) AS begin
                FROM samples
                WHERE ts BETWEEN :start AND :end AND battery_seconds IS NOT NULL
            ), split AS (
                SELECT slot, ts - MAX(begin, :start + slot * :bucket) AS seconds FROM readings
                UNION ALL
                SELECT slot - 1, :start + slot * :bucket - begin FROM readings
                WHERE begin < :start + slot * :bucket
            )
            SELECT slot, SUM(seconds) AS seconds FROM split GROUP BY slot ORDER BY slot
        """
        return [
            dict(label=datetime.fromtimestamp(start + slot * bucket).strftime("%d.%m.%Y"),
                 seconds=round(seconds, 2))
            for slot, seconds in self.db.execute(sql, dict(start=start, end=end, bucket=bucket))
        ]

    def report(self, now, cfg, paused=False):
        here = datetime.fromtimestamp(now)
        day = here.date()
        day_seconds = 86400
        first, last = self.db.execute(
            "SELECT MIN(ts), MAX(ts) FROM samples WHERE ts <= ?", (now,)
        ).fetchone()
        first_day = midnight(datetime.fromtimestamp(first).date()) if first is not None else midnight(day)
        first_episode = self.db.execute(
            "SELECT MIN(start) FROM episodes WHERE start <= ?", (now,)
        ).fetchone()[0]
        if first_episode is not None:
            first_day = min(first_day, midnight(datetime.fromtimestamp(first_episode).date()))
        elapsed_days = max(1, (day - datetime.fromtimestamp(first_day).date()).days + 1)
        # До 366 точек даже при многолетней истории и отключённой очистке.
        all_bucket = day_seconds * max(1, (elapsed_days + 364) // 365)
        periods = {
            "today": (midnight(day), 300),
            "week": (midnight(day - timedelta(days=6)), 3600),
            "month": (midnight(months_before(day, 1)), day_seconds),
            "halfyear": (midnight(months_before(day, 6)), 7 * day_seconds),
            "year": (midnight(months_before(day, 12)), 7 * day_seconds),
            "all": (first_day, all_bucket),
        }
        language = cfg.get("language", "ru")
        with report_language(language):
            latest = self.latest()
            if "power_mode" in latest:
                latest["power_mode"] = localize_power_mode(latest["power_mode"])
            views, datasets, heat = {}, {}, {}
            for name, (requested, bucket) in periods.items():
                start = max(requested, first_day)
                key = (start, bucket)
                if key not in datasets:
                    datasets[key] = self.period(start, now, bucket)
                if start not in heat:
                    heat[start] = self.heat(start, now, cfg)
                coverage = None
                if first is not None:
                    recorded = self.db.execute(
                        "SELECT ts FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 1",
                        (start, now)
                    ).fetchone()
                    if recorded is not None:
                        coverage = [
                            datetime.fromtimestamp(stamp).strftime("%d.%m.%Y")
                            for stamp in (recorded[0], last)
                        ]
                views[name] = dict(datasets[key], heat=heat[start], coverage=coverage)
            return dict(generated=here.strftime("%d.%m.%Y %H:%M:%S"), mode=cfg["mode"], paused=paused,
                        language=language, heavy_cpu_pct=cfg["heavy_cpu_pct"],
                        heavy_seconds=cfg["heavy_seconds"], latest=latest,
                        retention_days=cfg["retention_days"], **views)
