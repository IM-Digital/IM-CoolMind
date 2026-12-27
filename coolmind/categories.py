"""Классификация по имени, признакам роли и известным записям автозагрузки."""

from .i18n import tr


BROWSERS = {
    "msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe",
    "vivaldi.exe", "browser.exe", "chromium.exe", "waterfox.exe",
}
GROUPS = {
    "defender": {"msmpeng.exe", "nissrv.exe", "mpsigstub.exe", "mpcmdrun.exe", "mssense.exe"},
    "update": {"tiworker.exe", "trustedinstaller.exe", "mousocoreworker.exe",
               "usoclient.exe", "wuauclt.exe", "wusa.exe", "musnotification.exe"},
    "search": {"searchindexer.exe", "searchprotocolhost.exe", "searchfilterhost.exe"},
    "teams": {"teams.exe", "ms-teams.exe", "msteams.exe", "teamsclassic.exe"},
    "discord": {"discord.exe", "discordptb.exe", "discordcanary.exe"},
    "onedrive": {"onedrive.exe", "filesynchelper.exe", "onedrivestandaloneupdater.exe"},
    "system": {"system", "registry", "memory compression", "dwm.exe", "svchost.exe",
               "csrss.exe", "lsass.exe", "services.exe", "explorer.exe", "wininit.exe"},
}
TEXT = {
    "browser": (
        ("Браузер", "Browser"),
        (
            "Проверьте вкладки и расширения в диспетчере задач браузера. Включите выгрузку неактивных вкладок.",
            "Check tabs and extensions in the browser's task manager. Enable unloading of inactive tabs.",
        ),
    ),
    "tab": (
        ("Браузер / вкладка или фрейм", "Browser / tab or frame"),
        (
            "Этот процесс рисует веб-страницы. Сопоставьте PID в диспетчере задач браузера и приостановите "
            "ненужное видео. Один процесс может обслуживать несколько вкладок.",
            "This process renders web pages. Match its PID in the browser's task manager and pause any "
            "videos you aren't watching. One process can handle multiple tabs.",
        ),
    ),
    "defender": (
        ("Защитник Windows", "Microsoft Defender"),
        (
            "Возможно, идёт проверка файлов. Дождитесь её окончания. Защиту оставьте включённой.",
            "A file scan may be running. Let the scan finish and keep protection enabled.",
        ),
    ),
    "update": (
        ("Обновления Windows", "Windows Update"),
        (
            "Процесс связан с обслуживанием Windows. Проверьте ход установки в Центре обновления Windows "
            "и дайте ей завершиться.",
            "This process is part of Windows maintenance. Check the installation progress in Windows Update "
            "and let it finish.",
        ),
    ),
    "search": (
        ("Индексирование", "Indexing"),
        (
            "Поиск обновляет индекс файлов. Если нагрузка повторяется, проверьте состав индексируемых "
            "папок в параметрах поиска.",
            "Windows Search is updating its file index. If the load recurs, review the folders included "
            "in the index in Search settings.",
        ),
    ),
    "teams": (
        ("Teams", "Teams"),
        (
            "Видеосвязь и эффекты требуют ресурсов. Отключите размытие фона или камеру, когда они не нужны.",
            "Video calls and effects use system resources. Turn off background blur or your camera when "
            "you don't need them.",
        ),
    ),
    "discord": (
        ("Discord", "Discord"),
        (
            "Проверьте трансляции, оверлей и видеосвязь. Остановите ненужную демонстрацию экрана.",
            "Check active streams, the overlay, and video calls. Stop sharing your screen if you no longer need to.",
        ),
    ),
    "onedrive": (
        ("OneDrive", "OneDrive"),
        (
            "Синхронизация крупных папок может нагружать систему. Проверьте очередь и оставьте массовую "
            "загрузку на время работы от сети.",
            "Syncing large folders can increase system load. Check the sync queue and wait until you're "
            "plugged in to transfer large batches of files.",
        ),
    ),
    "system": (
        ("Windows", "Windows"),
        (
            "Это компонент Windows. Проверьте обновления и активные операции в Диспетчере задач. "
            "Не останавливайте системные службы.",
            "This is a Windows component. Check for updates and look for active tasks in Task Manager. "
            "Leave system services running.",
        ),
    ),
    "other": (
        ("Приложение", "App"),
        (
            "Проверьте, какая задача выполняется в приложении. Перенесите длительную обработку "
            "на время работы от сети.",
            "Check what the app is doing. Save long-running tasks for when you're plugged in.",
        ),
    ),
}


def classify(name, *, renderer=False, startup=False, update_service=False):
    name = name.casefold()
    if name in BROWSERS:
        kind = "tab" if renderer else "browser"
    elif name == "svchost.exe" and update_service:
        kind = "update"
    else:
        kind = next((k for k, names in GROUPS.items() if name in names), "other")
    return kind + ("+startup" if startup else "")


def describe(code):
    category_text, advice_text = TEXT.get(code.split("+")[0], TEXT["other"])
    category, advice = tr(*category_text), tr(*advice_text)
    if code.endswith("+startup"):
        category += tr(" / Автозагрузка", " / Startup")
        advice += tr(
            " Если запуск при входе не нужен, проверьте раздел автозагрузки в Диспетчере задач.",
            " If you don't need this app to run when you sign in, check Startup apps in Task Manager.",
        )
    return {"category": category, "advice": advice}
