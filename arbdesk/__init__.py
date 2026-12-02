"""ArbDesk by BYTtrade: crypto arbitrage terminal and trading journal (Python + bytx)."""
__version__ = "0.3.0"  # одна версия окна и веба (V-13); package.json — та же
BIG_ORDER = {"usd": 1000.0, "share": 0.5}  # крупный ордер (от суммы или доли доступного) — подтверждение всегда; окно и веб (hello)
DIST = "free-crypto-arbitrage-scanner"  # имя пакета на PyPI: по нему идёт самообновление панели


def pro(name: str):
    """Модуль Pro (`arbdesk.<name>`) или None: в публичной сборке его файла нет — вкладка и команды просто выключены.

    Ядро подключает Pro только так, не прямым импортом (граница проверяется tools/export_public.py).
    Ошибка импорта внутри существующего Pro-модуля не глушится."""
    import importlib

    full = f"{__name__}.{name}"
    try:
        return importlib.import_module(full)
    except ModuleNotFoundError as exc:
        if not exc.name or not (full + ".").startswith(exc.name + "."):
            raise
        return None
