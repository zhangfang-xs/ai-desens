from pathlib import Path

from desens.paths import app_data_dir, synced_folder_name


def test_app_data_dir_uses_env(_desens_home):
    assert app_data_dir() == _desens_home and _desens_home.is_dir()


def test_synced_onedrive_env(tmp_path, monkeypatch):
    od = tmp_path / "MyCloud"
    od.mkdir()
    monkeypatch.setenv("OneDrive", str(od))
    assert synced_folder_name(od / "x" / "y") == "OneDrive"


def test_synced_marker_in_path(tmp_path, monkeypatch):
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(v, raising=False)
    assert synced_folder_name(tmp_path / "百度网盘" / "工作") == "百度网盘"
    assert synced_folder_name(tmp_path / "plain" / "folder") is None
