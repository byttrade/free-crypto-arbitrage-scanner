import pytest

from arbdesk.flow import cfg, sub


@pytest.fixture(autouse=True)
def _clean_flow():
    """Состояние FLOW — модульное: каждый тест с нуля, настройки перечитываются из своего DATA_DIR."""
    sub._markets.clear(), sub._subs.clear(), sub._sending.clear()
    cfg.reset()
    yield
    sub._markets.clear(), sub._subs.clear(), sub._sending.clear()
    cfg.reset()
