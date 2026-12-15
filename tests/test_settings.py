import pytest

from desens import settings
from desens.paths import default_workspace
from desens.types import CATEGORIES


def test_defaults():
    s = settings.load()
    assert s.enabled == set(CATEGORIES)
    assert s.label_style == "sc" and s.mask_dates is False and s.ollama_enabled is False
    assert s.workspace == str(default_workspace())
    assert s.idle_minutes == 30
    assert "姓名" in s.header_keywords["person"]


def test_save_and_reload(_desens_home):
    s = settings.load()
    s.label_style = "tc"
    s.enabled.discard("address")
    settings.save(s)
    t = settings.load()
    assert t.label_style == "tc" and "address" not in t.enabled
    assert (_desens_home / "settings.json").exists()


def test_settings_reject_remote_ollama():
    s = settings.load()
    s.ollama_url = "http://10.0.0.5:11434"
    with pytest.raises(ValueError):
        settings.save(s)
    s.ollama_url = "http://localhost:11434"
    settings.save(s)


def test_corrupt_settings_falls_back(_desens_home):
    _desens_home.mkdir(parents=True, exist_ok=True)
    (_desens_home / "settings.json").write_text("{bad", "utf-8")
    assert settings.load().label_style == "sc"
