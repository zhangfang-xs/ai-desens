import pytest

from desens import hotkeys, settings


def test_parse_default():
    assert hotkeys.parse("Ctrl+Alt+D") == 0x0644
    assert hotkeys.parse("ctrl + alt + r") == 0x0652
    assert hotkeys.parse("Ctrl+Shift+F5") == (0x03 << 8) | 0x74
    assert hotkeys.parse("Alt+F9") == (0x04 << 8) | 0x78
    assert hotkeys.parse("") == 0


def test_format_roundtrip():
    assert hotkeys.format(0x0644) == "Ctrl+Alt+D"
    assert hotkeys.format(hotkeys.parse("Shift+Alt+7")) == "Shift+Alt+7"
    assert hotkeys.format(0) == ""


@pytest.mark.parametrize("bad", ["Ctrl+D", "Alt+中", "Ctrl+Alt+", "D", "Ctrl+Alt+DD", "Win+Alt+D", "F5"])
def test_parse_rejects(bad):
    with pytest.raises(ValueError):
        hotkeys.parse(bad)


def test_settings_defaults():
    s = settings.load()
    assert (s.hotkey_mask, s.hotkey_restore) == ("Ctrl+Alt+D", "Ctrl+Alt+R")


def test_settings_rejects_same_hotkeys():
    s = settings.load()
    s.hotkey_restore = "ctrl+alt+d"
    with pytest.raises(ValueError, match="不能一樣"):
        settings.save(s)


def test_settings_rejects_bad_hotkey():
    s = settings.load()
    s.hotkey_mask = "Ctrl+D"
    with pytest.raises(ValueError):
        settings.save(s)


def test_settings_normalizes_hotkey():
    s = settings.load()
    s.hotkey_mask = "ctrl + shift + m"
    settings.save(s)
    assert settings.load().hotkey_mask == "Ctrl+Shift+M"
