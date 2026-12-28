"""Окно настроек запускается отдельно от фонового монитора."""

from .config import LIMITS, initial_language, read_config, save_config, validate
from .i18n import set_language, tr


def merge_settings(baseline, current, entered):
    """Обновляем только изменённые поля и обнаруживаем конфликт правок."""
    result = dict(current)
    for key, value in entered.items():
        if value == baseline[key]:
            continue
        if current[key] != baseline[key] and current[key] != value:
            raise ValueError(key)
        result[key] = value
    return validate(result)


def run_settings(path):
    import tkinter as tk
    from tkinter import messagebox, ttk

    set_language(initial_language(path))
    root = tk.Tk()
    root.withdraw()
    root.title(tr("Настройки IM-CoolMind", "IM-CoolMind Settings"))
    root.minsize(570, 410)
    try:
        baseline = read_config(path)
    except (OSError, ValueError, RecursionError):
        messagebox.showerror(root.title(), tr(
            "Не удалось прочитать config.json. Проверьте файл и откройте настройки заново.",
            "Could not read config.json. Check the file and reopen Settings."), parent=root)
        root.destroy()
        return

    labels = {
        "interval_seconds": ("Интервал замеров, с", "Polling interval, s"),
        "retention_days": ("Хранение истории, дней", "History retention, days"),
        "heavy_cpu_pct": ("Порог нагрузки процесса, %", "Process CPU threshold, %"),
        "heavy_seconds": ("Длительная нагрузка, с", "Sustained CPU duration, s"),
        "hot_cpu_c": ("Порог температуры CPU, °C", "CPU temperature threshold, °C"),
        "hot_seconds": ("Длительность нагрева, с", "Heat duration, s"),
        "low_battery_pct": ("Низкий заряд, %", "Low battery, %"),
        "high_load_pct": ("Высокая нагрузка, %", "High usage threshold, %"),
        "notification_cooldown_seconds": ("Интервал между уведомлениями, с", "Notification cooldown, s"),
        "whitelist": ("Белый список", "Do not adjust"),
        "process_allowlist": ("Разрешённые процессы", "Eligible processes"),
    }
    shell = ttk.Frame(root, padding=16)
    shell.pack(fill="both", expand=True)
    notebook = ttk.Notebook(shell)
    notebook.pack(fill="both", expand=True)
    measurement = ttk.Frame(notebook, padding=12)
    automation = ttk.Frame(notebook, padding=12)
    notebook.add(measurement, text=tr("Мониторинг", "Monitoring"))
    notebook.add(automation, text=tr("Оптимизация", "Optimization"))
    numbers = {}
    for index, (key, (low, high)) in enumerate(LIMITS.items()):
        value = tk.StringVar(value=str(baseline[key]))
        numbers[key] = value
        ttk.Label(measurement, text=tr(*labels[key])).grid(row=index, column=0, sticky="w", pady=3)
        ttk.Entry(measurement, width=12, textvariable=value).grid(row=index, column=1, padx=10)
        hint = (tr("0 = без очистки, 1–365 дней", "0 = keep forever, 1–365 days")
                if key == "retention_days" else f"{low:g} – {high:g}")
        ttk.Label(measurement, text=hint).grid(row=index, column=2, sticky="w")

    ttk.Label(automation, wraplength=490, text=tr(
        "Эти разрешения действуют в режиме «Авто». Сам режим включается через меню трея.",
        "These permissions apply in Auto mode. Use the tray menu to enable Auto."
    )).pack(anchor="w", pady=(0, 8))
    switches = {}
    for key, label in (
        ("allow_process_changes", ("Разрешить менять приоритет и EcoQoS", "Allow priority and EcoQoS changes")),
        ("auto_power_plan", ("Разрешить менять план питания", "Allow power plan switching")),
    ):
        switches[key] = tk.BooleanVar(value=baseline[key])
        ttk.Checkbutton(automation, variable=switches[key], text=tr(*label)).pack(anchor="w", pady=2)
    lists = {}
    for key in ("whitelist", "process_allowlist"):
        ttk.Label(automation, text=tr(*labels[key])).pack(anchor="w", pady=(8, 2))
        widget = tk.Text(automation, height=3, width=56, wrap="word")
        widget.insert("1.0", "\n".join(baseline[key]))
        widget.pack(fill="x")
        lists[key] = widget
    ttk.Label(automation, wraplength=490, text=tr(
        "По одному имени .exe на строку. Пустой список разрешённых процессов не ограничивает выбор. Белый список имеет приоритет.",
        "Enter one .exe name per line. An empty eligible list imposes no extra limit. The do-not-adjust list takes priority."
    )).pack(anchor="w", pady=(8, 0))

    def save():
        entered = {key: value.get() for key, value in switches.items()}
        for key, var in numbers.items():
            try:
                raw = var.get().strip().replace(",", ".")
                entered[key] = int(raw) if key == "retention_days" else float(raw)
                validate(dict(baseline, **{key: entered[key]}))
            except (ValueError, OverflowError):
                low, high = LIMITS[key]
                messagebox.showerror(root.title(), tr(
                    "{field}. Допустимый диапазон {low:g}–{high:g}.",
                    "{field}. Allowed range {low:g}–{high:g}."
                ).format(field=tr(*labels[key]), low=low, high=high), parent=root)
                return
        for key, widget in lists.items():
            entered[key] = [line.strip() for line in widget.get("1.0", "end-1c").splitlines() if line.strip()]
            try:
                validate(dict(baseline, **{key: entered[key]}))
            except ValueError:
                messagebox.showerror(root.title(), tr(
                    "Проверьте имена .exe в списке «{field}». Указывайте имя без пути.",
                    "Check the .exe names in the {field} list. Enter names without paths."
                ).format(field=tr(*labels[key])), parent=root)
                return
        try:
            current = read_config(path)
            updated = merge_settings(baseline, current, entered)
            if (updated["retention_days"] != 0
                and (current["retention_days"] == 0 or updated["retention_days"] < current["retention_days"])
                and not messagebox.askyesno(
                root.title(), tr("Старые записи за пределами нового срока будут удалены. Сохранить?",
                                 "History older than the new limit will be removed. Save?"), parent=root
            )):
                return
            if updated != current:
                # Повторная проверка нужна после ожидания ответа в диалоге.
                if read_config(path) != current:
                    raise ValueError("config.json")
                save_config(path, updated)
        except (OSError, ValueError, RecursionError):
            messagebox.showerror(root.title(), tr(
                "Настройки изменились или недоступны. Откройте окно заново перед сохранением.",
                "Settings have changed or are unavailable. Reopen this window before saving."
            ), parent=root)
            return
        root.destroy()

    buttons = ttk.Frame(shell)
    buttons.pack(fill="x", pady=(12, 0))
    ttk.Button(buttons, text=tr("Сохранить", "Save"), command=save).pack(side="right")
    ttk.Button(buttons, text=tr("Отмена", "Cancel"), command=root.destroy).pack(side="right", padx=(0, 8))
    root.bind("<Escape>", lambda event: root.destroy())
    root.deiconify()
    root.mainloop()
