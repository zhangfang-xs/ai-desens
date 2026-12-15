"""打發布包：python build/build_zip.py --version 1.0.2 --python-zip python-3.12.10-embed-amd64.zip --vendor vendor

--python-zip：python.org 下載的 Windows 便攜版（embeddable package）zip；
--vendor：pip install --target vendor xlrd==2.0.1 pypdf 裝好的目錄；生成使用說明 PDF 要本機有 Edge。

包裡只有：Python 官方便攜版（原樣）＋ 我們的 .py/網頁/數據文件 ＋ 純 Python 的 xlrd、pypdf ＋ 兩個 .cmd ＋ 使用說明.pdf。
任何不屬於官方便攜版的 .pyd/.dll/.exe 都會讓打包失敗。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PY = os.environ.get("DESENS_PYTHON_ZIP", "python-3.12.10-embed-amd64.zip")
DEFAULT_VENDOR = os.environ.get("DESENS_VENDOR", str(ROOT / "vendor"))
NAME = "AI脫敏助手"
BINARY = {".pyd", ".dll", ".exe"}


def find_edge() -> Path:
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(p).exists():
            return Path(p)
    raise SystemExit("找不到 Edge，無法生成使用說明 PDF")


def make_pdf(html: Path, pdf: Path) -> None:
    pdf = pdf.resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
        r = subprocess.run([str(find_edge()), "--headless=new", "--disable-gpu", "--no-first-run",
                            "--no-default-browser-check", "--no-pdf-header-footer", f"--user-data-dir={prof}",
                            f"--print-to-pdf={pdf}", html.resolve().as_uri()],
                           capture_output=True, text=True, errors="replace", timeout=180)
        for _ in range(120):          # Edge 的啟動程序可能先退出，PDF 稍後才寫完
            if pdf.exists() and pdf.stat().st_size >= 10_000:
                time.sleep(1)
                break
            time.sleep(0.5)
    if not pdf.exists() or pdf.stat().st_size < 10_000:
        print(f"Edge exit={r.returncode}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}", file=sys.stderr)
        raise SystemExit("使用說明 PDF 沒生成出來")


def build(version: str, out: Path, py_zip: Path, vendor: Path) -> Path:
    stage = out / f"{NAME}-{version}"
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "python").mkdir(parents=True)
    with zipfile.ZipFile(py_zip) as z:
        z.extractall(stage / "python")
        official = {Path(n).name.lower() for n in z.namelist()}
    pth = next((stage / "python").glob("python*._pth"))
    pth.write_text("python312.zip\n.\n..\\app\n..\\lib\n", "ascii")

    shutil.copytree(ROOT / "app" / "desens", stage / "app" / "desens",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (stage / "lib").mkdir()
    versions = []
    for pkg in ("xlrd", "pypdf"):
        shutil.copytree(vendor / pkg, stage / "lib" / pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        info = next(vendor.glob(f"{pkg}-*.dist-info"))
        shutil.copytree(info, stage / "lib" / info.name)
        versions.append(info.name.replace(".dist-info", ""))
    (stage / "lib" / "VERSIONS.txt").write_text("\n".join(versions) + "\n", "utf-8")
    for f in ("安裝.cmd", "卸載.cmd"):
        data = (ROOT / "build" / f).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        (stage / f).write_bytes(data)
    make_pdf(ROOT / "docs" / "使用說明.html", stage / "使用說明.pdf")

    bad = [p for p in stage.rglob("*") if p.suffix.lower() in BINARY
           and not (p.parent == stage / "python" and p.name.lower() in official)]
    if bad:
        raise SystemExit("包裡有不允許的程序文件：" + ", ".join(str(p.relative_to(stage)) for p in bad))

    zpath = out / f"{NAME}-{version}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                z.write(p, Path(stage.name) / p.relative_to(stage))
    return zpath


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--python-zip", default=DEFAULT_PY)
    ap.add_argument("--vendor", default=DEFAULT_VENDOR)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    z = build(a.version, out, Path(a.python_zip), Path(a.vendor))
    h = hashlib.sha256(z.read_bytes()).hexdigest()
    print(f"{z}\n大小 {z.stat().st_size / 1024 / 1024:.1f} MB\nSHA-256 {h}")


if __name__ == "__main__":
    sys.exit(main())
