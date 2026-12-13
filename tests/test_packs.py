from pathlib import Path

import pytest

from furoshiki import packs

ROOT = Path(__file__).resolve().parent.parent / "packs"


@pytest.fixture(scope="module")
def ps():
    return packs.load(ROOT, ["manufacturing"])


def test_base_is_always_on():
    assert [p.name for p in packs.load(ROOT).packs] == ["base"]


def test_unknown_pack_is_reported():
    with pytest.raises(ValueError, match="nothing"):
        packs.load(ROOT, ["nothing"])


@pytest.mark.parametrize("word", ["JIS B 1176", "ISO 9001", "SUS304", "M8", "M10x1.25", "24VDC", "RoHS", "UPS", "S45C", "IP67", "ＳＵＳ３０４"])
def test_standards_are_never_hidden(ps, word):
    assert ps.is_excluded(word)


def test_find_part_numbers_contacts_and_skip_standards(ps):
    found = {(k, t) for k, t, _, _ in ps.find("北斗の田村より ＨＫ－２０４１－Ａ の件。SUS304、M8。連絡は tamura@hokuto.example.jp / 0566-12-3456")}
    assert ("品番", "HK-2041-A") in found          # full-width is normalized
    assert ("メール", "tamura@hokuto.example.jp") in found
    assert ("電話番号", "0566-12-3456") in found
    assert not any(t in ("SUS304", "M8") for _, t in found)


def test_column_hints(ps):
    assert ps.column_kinds("得意先名")[0] == "社名"
    assert ps.column_kinds("Part No.")[0] == "品番"
    assert "測定値" in ps.column_kinds("外径_測定")
    assert ps.column_kinds("col_B") == []


def test_a_pack_is_just_a_folder(tmp_path):
    d = tmp_path / "client_x"
    d.mkdir()
    (d / "names.txt").write_text("# 客先の言葉\nヒミツ商事\n", encoding="utf-8")
    (d / "exclude.txt").write_text("ABC-123\n", encoding="utf-8")
    p = packs.load(tmp_path, ["client_x"])
    assert ("名前", "ヒミツ商事") in {(k, t) for k, t, _, _ in p.find("ヒミツ商事 御中")}
    assert p.is_excluded("abc-123")


def test_bad_regex_names_the_file(tmp_path):
    d = tmp_path / "bad"
    d.mkdir()
    (d / "patterns.yaml").write_text("- kind: x\n  regex: '('\n", encoding="utf-8")
    with pytest.raises(ValueError, match="patterns.yaml"):
        packs.load(tmp_path, ["bad"])


def test_projects_use_every_pack_unless_left_out():
    assert [p.name for p in packs.load_all(ROOT).packs] == ["base", "manufacturing"]
    assert [p.name for p in packs.load_all(ROOT, ["manufacturing"]).packs] == ["base"]
    assert [p.name for p in packs.load_all(ROOT, ["base"]).packs] == ["base", "manufacturing"]   # always stays
    with pytest.raises(ValueError):
        packs.load_all(ROOT, ["nothing"])
