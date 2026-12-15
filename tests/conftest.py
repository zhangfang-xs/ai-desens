import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
if os.environ.get("DESENS_VENDOR"):                 # xlrd、pypdf 放在別處時（也可以直接 pip 裝進環境）
    sys.path.insert(0, os.environ["DESENS_VENDOR"])

from desens.detect import DetectContext  # noqa: E402
from desens.detect.names import default_allowlist  # noqa: E402
from desens.settings import _default_keywords  # noqa: E402
from desens.types import CATEGORIES  # noqa: E402

S = "请帮我计算：北京宏达餐饮管理有限公司的采购员张三（手机号13800138000），10月采购额为120000元"
NOW = datetime(2026, 12, 4, 10, 0)


@pytest.fixture(autouse=True)
def _desens_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("DESENS_HOME", str(home))
    monkeypatch.setenv("DESENS_NO_OPEN", "1")
    monkeypatch.setenv("DESENS_NO_OFFICE", "1")   # 普通測試不叫 Excel；要叫的測試自己刪掉這個變量
    return home


@pytest.fixture(autouse=True, scope="session")
def _no_real_workspace():
    """整套測試跑完後，用戶目錄下不能多出工作區文件夾。"""
    from desens.paths import default_workspace
    restored = default_workspace().parent / "AI脫敏已還原"
    existed = default_workspace().exists(), restored.exists()
    yield
    assert existed[0] or not default_workspace().exists(), "測試在真實用戶目錄下建了工作區"
    assert existed[1] or not restored.exists(), "測試在真實用戶目錄下建了還原文件夾"


@pytest.fixture(scope="session")
def fx(tmp_path_factory):
    import make_fixtures
    return make_fixtures.build(tmp_path_factory.mktemp("fx"))


@pytest.fixture
def vault(tmp_path):
    from desens.vault import Vault
    return Vault.open(tmp_path / "v.dat")


def make_ctx(**kw):
    base = dict(enabled=set(CATEGORIES), names={}, allow=default_allowlist(), header_keywords=_default_keywords())
    base.update(kw)
    return DetectContext(**base)


@pytest.fixture
def ctx():
    return make_ctx
