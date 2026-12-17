import json
import winreg

import pytest

from desens import install

HIVE = r"Software\DesensTest\Classes"


@pytest.fixture
def env(tmp_path):
    from desens import settings
    s = settings.load()
    s.workspace = str(tmp_path / "ws")       # 別在真實用戶目錄下建工作區
    settings.save(s)
    root = tmp_path / "AI脫敏 助手"
    (root / "python").mkdir(parents=True)
    (root / "python" / "pythonw.exe").write_bytes(b"")
    (root / "python" / "python.exe").write_bytes(b"")
    desk, sendto = tmp_path / "desk", tmp_path / "sendto"
    desk.mkdir()
    sendto.mkdir()
    progs = tmp_path / "programs"
    progs.mkdir()
    real = install.known_folder

    def fake(name):                        # 測試不碰真實的開始菜單
        return progs if name == "programs" else real(name)
    install.known_folder = fake
    yield root, desk, sendto
    install.known_folder = real
    install._delete_tree(winreg.HKEY_CURRENT_USER, r"Software\DesensTest")


def _q(path, name=""):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
        return winreg.QueryValueEx(k, name)[0]


def test_install_registers_everything(env, _desens_home):
    root, desk, sendto = env
    steps = install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    assert steps
    pyw = str(root / "python" / "pythonw.exe")
    for base in ("*", "Directory"):
        assert _q(rf"{HIVE}\{base}\shell\AIDesens.Mask\command") == f'"{pyw}" -m desens mask "%1"'
        assert _q(rf"{HIVE}\{base}\shell\AIDesens.Mask", "MUIVerb") == "脫敏給 AI"
        assert _q(rf"{HIVE}\{base}\shell\AIDesens.Restore\command") == f'"{pyw}" -m desens restore "%1"'
        assert _q(rf"{HIVE}\{base}\shell\AIDesens.Restore", "MUIVerb") == "還原（AI 脫敏助手）"
    assert {p.name for p in desk.iterdir()} == {"脫敏給 AI.lnk", "還原（AI 脫敏助手）.lnk", "AI 脫敏助手.lnk"}
    assert {p.name for p in sendto.iterdir()} == {"脫敏給 AI.lnk", "還原（AI 脫敏助手）.lnk"}
    lnk = install.read_shortcut(desk / "脫敏給 AI.lnk")
    assert lnk == (pyw, "-m desens mask")
    assert json.loads((_desens_home / "install.json").read_text("utf-8"))["root"] == str(root)


def test_install_twice_is_fine(env):
    root, desk, sendto = env
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    assert len(list(desk.iterdir())) == 3


def test_uninstall_removes_but_keeps_vault(env, _desens_home):
    root, desk, sendto = env
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    (_desens_home / "vault.dat").write_bytes(b"x")
    install.uninstall(root, remove_data=False, hive_root=HIVE, desktop=desk, sendto=sendto)
    with pytest.raises(OSError):
        _q(rf"{HIVE}\*\shell\AIDesens.Mask\command")
    assert not list(desk.iterdir()) and not list(sendto.iterdir())
    assert (_desens_home / "vault.dat").exists() and not (_desens_home / "install.json").exists()


def test_uninstall_remove_data(env, _desens_home):
    root, desk, sendto = env
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    (_desens_home / "vault.dat").write_bytes(b"x")
    install.uninstall(root, remove_data=True, hive_root=HIVE, desktop=desk, sendto=sendto)
    assert not _desens_home.exists()


def test_uninstall_leaves_user_shortcuts(env):
    root, desk, sendto = env
    (desk / "我的文件.lnk").write_bytes(b"x")
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    install.uninstall(root, hive_root=HIVE, desktop=desk, sendto=sendto)
    assert [p.name for p in desk.iterdir()] == ["我的文件.lnk"]


def test_known_folders():
    assert install.known_folder("desktop").exists()
    assert install.known_folder("sendto").exists()


def test_install_puts_clip_shortcuts(env, tmp_path):
    root, desk, sendto = env
    progs = tmp_path / "programs"
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto, programs=progs)
    folder = progs / "AI 脫敏助手"
    assert {p.name for p in folder.iterdir()} == {"AI 脫敏助手.lnk", "剪貼板脫敏.lnk", "剪貼板還原.lnk"}
    pyw = str(root / "python" / "pythonw.exe")
    assert install.read_shortcut(folder / "剪貼板脫敏.lnk") == (pyw, "-m desens clip mask")
    assert install.read_shortcut(folder / "剪貼板還原.lnk") == (pyw, "-m desens clip restore")
    assert install.read_hotkey(folder / "剪貼板脫敏.lnk") == 0x0644
    assert install.read_hotkey(folder / "剪貼板還原.lnk") == 0x0652
    assert install.read_hotkey(folder / "AI 脫敏助手.lnk") == 0
    install.uninstall(root, hive_root=HIVE, desktop=desk, sendto=sendto, programs=progs)
    assert not folder.exists()


def test_apply_hotkeys_rewrites(env, tmp_path):
    root, desk, sendto = env
    progs = tmp_path / "programs"
    assert install.apply_hotkeys("Ctrl+Alt+D", "Ctrl+Alt+R", programs=progs) is False     # 沒裝過
    install.install(root, hive_root=HIVE, desktop=desk, sendto=sendto, programs=progs)
    assert install.apply_hotkeys("Ctrl+Shift+M", "", programs=progs) is True
    folder = progs / "AI 脫敏助手"
    assert install.read_hotkey(folder / "剪貼板脫敏.lnk") == 0x034D
    assert install.read_hotkey(folder / "剪貼板還原.lnk") == 0
    assert install.read_shortcut(folder / "剪貼板還原.lnk")[1] == "-m desens clip restore"


def test_known_folder_programs():
    install.known_folder("programs")       # 真實的系統文件夾能取到（只讀，不寫）
