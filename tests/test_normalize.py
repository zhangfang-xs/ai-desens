from desens.normalize import normalize, normalize_with_map


def test_normalize_variants_equal():
    assert normalize("張三") == normalize("张三") == normalize(" 张 三 ") == normalize("张三　")


def test_normalize_fullwidth():
    assert normalize("１３８００１３８０００") == "13800138000"


def test_normalize_keeps_latin_word_spaces():
    assert normalize("Acme  Trading Ltd") == "acme trading ltd"


def test_normalize_with_map_points_back():
    s = "联系人： 張 三"
    n, m = normalize_with_map(s)
    i = n.index("张三")
    assert s[m[i]] == "張" and s[m[i + 1]] == "三"


def test_fast_normalize_matches_mapped_version():
    for s in ["Ａcme　張 三 Ltd", "  經辦人：張 三  ", "a  b\tc", "張三\n李四", "１３８ 0013 8000", "", "   "]:
        assert normalize(s) == normalize_with_map(s)[0], s


def test_normalize_with_map_length_matches():
    s = "Ａcme　張 三 Ltd"
    n, m = normalize_with_map(s)
    assert len(n) == len(m)
    assert n == normalize(s)
