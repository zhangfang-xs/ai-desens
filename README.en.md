# AI Desens Helper (AI 脱敏助手)

Before you hand a spreadsheet or document to an AI, replace the names, companies, phone numbers, ID numbers, bank accounts and so on with codes. When the AI hands the edited file back, put the real values back with one click.

Everything runs on your own Windows PC. Nothing is uploaded. It is built for finance and analysis people who use ChatGPT, Claude Code, Codex, Kimi, Cursor and similar tools on company data. The UI and detection rules are Chinese.

[中文说明](README.md)

## How it works

1. Right-click files → "脫敏給 AI" (or drop them on the desktop icon). Several files or a whole folder at once are fine.
2. A local web page shows what was replaced; uncertain items are highlighted. Give the AI the copies in the masking workspace.
3. Right-click the AI's output → "還原" to restore the real values. Chat text can be restored on the text page.

| Original | What the AI sees |
|---|---|
| 张三 | `[人名_001]` |
| 北京宏达餐饮管理有限公司 | `[公司_001]` |
| 宏达 (short name of the same company) | `[公司_001简称]` |
| 13800138000 | `[手机_001]` |

The same value always gets the same code, so the AI can still group and compare. Amounts and (by default) dates are left alone.

## Formats

Mask: `.xlsx` `.xlsm` (formulas, sheet names, comments and styles kept), `.xls` (converted through local Excel/WPS), `.docx`, `.csv` `.tsv` `.txt` `.md`, `.pdf` (text output only).
Restore: the Office formats above plus `.pptx`, and text formats such as `.json` `.html` `.py` `.sql`.

## Security notes

- The code table lives only on this PC, encrypted with Windows DPAPI (optional start-up password). Export an encrypted backup before changing PCs.
- Let the AI agent work only inside the masking workspace. Restored files go to a folder outside it.
- Text you type into a chat box is not masked.
- Logs contain counts only. The web UI listens on `127.0.0.1` and needs a token.

## Install

Download `AI-Desens-<version>.zip` from [Releases](../../releases), unzip it somewhere permanent and run `安裝.cmd` (no admin rights needed). The package contains only the official embeddable Python, this project's `.py`/web files, and two pure-Python libraries (xlrd, pypdf) — no custom binaries, so it runs with Smart App Control on.

## Develop

Windows, Python 3.12:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -m "not slow"
```

Tests point the data folder at a temp directory (`DESENS_HOME`). Packaging: see `build/build_zip.py`; pushing a `v*` tag builds and publishes a release through GitHub Actions.

## License

[MIT](LICENSE). The traditional→simplified table comes from [OpenCC](https://github.com/BYVoid/OpenCC) (Apache-2.0). Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
