from datetime import datetime, timedelta

from desens import settings
from desens.server import STATIC
from test_server import call, srv  # noqa: F401 — 夾具

NOW = datetime(2026, 12, 16, 12, 0)


def _s(days_ago, count):
    s = settings.Settings()
    s.backup_ref_at = (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")
    s.backup_ref_count = count
    return s


def test_due_after_30_days_with_new():
    assert settings.backup_due(_s(31, 10), 11, NOW) == {"days": 31, "added": 1}
    assert settings.backup_due(_s(31, 10), 10, NOW) is None
    assert settings.backup_due(_s(29, 10), 50, NOW) is None


def test_due_after_200_new():
    assert settings.backup_due(_s(1, 100), 301, NOW) == {"days": 1, "added": 201}
    assert settings.backup_due(_s(1, 100), 300, NOW) is None


def test_no_reference_yet():
    assert settings.backup_due(settings.Settings(), 500, NOW) is None


def test_start_sets_reference(srv):  # noqa: F811
    s = settings.load()
    assert s.backup_ref_at and s.backup_ref_count == 0
    assert call(srv, "GET", "/api/status")[1]["backup_due"] is None


def test_export_resets(srv, tmp_path):  # noqa: F811
    call(srv, "POST", "/api/text/mask", {"text": "联系人：张三，手机13800138000"})
    assert call(srv, "POST", "/api/backup/export", {"path": str(tmp_path / "b.bak"), "password": "x"})[0] == 200
    s = settings.load()
    assert s.backup_at and s.backup_ref_count == 2 and s.backup_reminded is True
    st = call(srv, "GET", "/api/status")[1]
    assert st["backup_due"] is None and st["backup_at"] == s.backup_at


def _make_due(srv):  # noqa: F811
    s = settings.load()
    s.backup_ref_at = (datetime.now() - timedelta(days=40)).isoformat(timespec="seconds")
    settings.save(s)
    srv.app.settings = s
    call(srv, "POST", "/api/text/mask", {"text": "联系人：张三"})


def test_snooze_only_this_run(srv):  # noqa: F811
    _make_due(srv)
    due = call(srv, "GET", "/api/status")[1]["backup_due"]
    assert due and due["days"] >= 40 and due["added"] == 1
    assert call(srv, "POST", "/api/backup/snooze", {})[0] == 200
    assert call(srv, "GET", "/api/status")[1]["backup_due"] is None
    assert settings.load().backup_ref_count == 0            # 只關這一次：起點沒變


def test_static_backup_banner():
    js = (STATIC / "app.js").read_text("utf-8")
    assert "backup/snooze" in js and "backup_due" in js and "上次備份" in js


def test_import_does_not_trigger_reminder(srv, tmp_path):  # noqa: F811
    from desens.vault import Vault
    other = Vault.open(tmp_path / "other" / "vault.dat")
    for i in range(250):
        other.code_for("person", f"测试{i:03d}号")
    other.export_backup(tmp_path / "o.bak", "pw")
    assert call(srv, "POST", "/api/backup/import", {"path": str(tmp_path / "o.bak"), "password": "pw"})[1]["ok"]
    assert call(srv, "GET", "/api/status")[1]["backup_due"] is None


def test_static_no_false_never_backed_up():
    js = (STATIC / "app.js").read_text("utf-8")
    assert "還沒備份過" not in js and "還沒有備份過" not in js
