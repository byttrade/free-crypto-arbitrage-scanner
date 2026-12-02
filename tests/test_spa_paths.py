"""F-01 (независимая проверка 01.12): веб без входа не отдаёт файлы вне собранного интерфейса —
ни по абсолютному пути (//etc/hosts), ни через ../ (DATA_DIR: access.json, vault.json)."""
import asyncio

import pytest

from arbdesk import main

pytestmark = pytest.mark.skipif(not hasattr(main, "spa"), reason="веб не собран")


@pytest.mark.parametrize("path", ["/etc/hosts", "../../../../../../etc/hosts", "assets/../../main.py", "..%2F..%2Fetc%2Fhosts"])
def test_spa_stays_inside_web(path):
    r = asyncio.run(main.spa(path))
    assert str(r.path) == str(main.WEB / "index.html")


def test_spa_serves_own_files():
    f = next(p for p in main.WEB.rglob("*") if p.is_file() and p.name != "index.html")
    assert str(asyncio.run(main.spa(str(f.relative_to(main.WEB)))).path) == str(f)
