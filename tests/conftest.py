import pytest


@pytest.fixture(autouse=True)
def _own_keychain_entry(monkeypatch, tmp_path):
    """Запись связки ключей окна зависит от DATA_DIR: у тестов — своя, настоящая запись владельца не читается
    (иначе macOS спрашивает доступ, и тест висит)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))


@pytest.fixture(autouse=True)
def _vault_closed(monkeypatch, tmp_path):
    """Ключ хранилища одного теста не достаётся следующему: иначе токен Telegram из settings.save уйдёт в vault.json
    по пути по умолчанию (S2)."""
    from arbdesk import settings, vault
    monkeypatch.setattr(vault, "_k", None)
    monkeypatch.setattr(vault, "_tg", "")
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault-default.json")
    monkeypatch.setattr(settings, "_plain", False)
