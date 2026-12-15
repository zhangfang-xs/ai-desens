# 参与开发

欢迎提问题、提改进。识别漏了、认错了，请在 issue 里用**虚构的**例子描述（别贴真实客户数据）。

## 准备环境（Windows，Python 3.12）

```powershell
git clone https://github.com/zhangfang-xs/ai-desens.git
cd ai-desens
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
```

## 改完要过的检查（和 CI 一样）

```powershell
.venv\Scripts\python -m pytest -m "not slow"
```

- 先写一条会失败的测试，再改代码。
- 测试数据只用虚构的人名、公司、号码（见 `tests/fixtures/`）。
- 安装包里不能有自己编译的 `.pyd` `.dll` `.exe`：新依赖必须是纯 Python。
- `slow` 测试（5 万行性能、调用真 Excel）在本机有 Office 时跑：`python -m pytest -m slow`。
- `.ps1` 文件要存成带 BOM 的 UTF-8，否则 Windows PowerShell 5.1 会读坏中文。
