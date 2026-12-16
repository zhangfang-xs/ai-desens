"""報告裡「可能漏掉的」：副本裡沒換掉、看起來像人名的詞（只提示，不替換）。"""
import json
from pathlib import Path

from conftest import NOW
from desens import settings
from desens.batch import mask_paths
from desens.detect.guess import guess_names

CORPUS = json.loads((Path(__file__).parent / "fixtures" / "guess_corpus.json").read_text("utf-8"))


def test_corpus_recall_and_noise():
    found = expected = noise = chars = 0
    for item in CORPUS:
        got = {w for w, _ in guess_names(item["text"], set(), set())}
        expected += len(item["names"])
        found += sum(1 for n in item["names"] if n in got)
        noise += sum(1 for w in got if w not in item["names"])
        chars += len(item["text"])
    assert found / expected >= 0.8, (found, expected)
    assert noise / chars * 1000 <= 3, noise


def test_codes_and_known_excluded():
    assert guess_names("[人名_001]和李建国开会，李建国说", set(), {"李建国"}) == []


def test_allow_excluded():
    assert guess_names("今天和李建国开会，李建国说", {"李建国"}, set()) == []


def test_batch_lists_guesses(tmp_path, vault):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    f = tmp_path / "a.txt"
    f.write_text("今天和李建国开会，李建国说下周交。", "utf-8")
    r = mask_paths([f], vault, s, NOW)
    assert ["李建国", "person", "a.txt", "guess"] in [list(x) for x in r.suggestions]
    assert "李建国" in Path(r.files[0].output).read_text("utf-8")      # 只提示，不換


def test_suggestion_cap():
    sn = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任"
    text = "，".join(f"{s}德{chr(0x4e00 + 200 + i)}说好" for i, s in enumerate(sn))
    assert len(guess_names(text, set(), set())) <= 30
