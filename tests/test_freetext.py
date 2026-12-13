from pathlib import Path

import pytest

from furoshiki import packs
from furoshiki.freetext import REVIEW_AT, Dictionary, FreeText, score
from furoshiki.llm import Answer
from furoshiki.state import Mapping, Project

ROOT = Path(__file__).resolve().parent.parent / "packs"


class FakeLLM:
    """Answers from a table: text fragment -> items. Records what it was asked."""
    available = True
    model = "fake"

    def __init__(self, table):
        self.table, self.asked = table, []

    def ask_many(self, prompts, schema=None, on_answer=None):
        out = []
        for i, p in enumerate(prompts):
            self.asked.append(p)
            text = p.rsplit("文章: ", 1)[1]
            items = [it for frag, its in self.table.items() if frag in text for it in its]
            a = Answer({"items": items}, 0.0)
            if on_answer:
                on_answer(i, a)
            out.append(a)
        return out


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FUROSHIKI_DATA", str(tmp_path))
    p = Project.create("ft")
    m = Mapping(p)
    m.labels("orders.csv:社名", ["丸和工業株式会社"], "社名", "社名_{n:04d}")
    m.labels("orders.csv:人名", ["清水 隆"], "人名", "人名_{n:04d}")
    return p, m, packs.load(ROOT, ["manufacturing"])


def test_mask(env):
    p, m, ps = env
    r = FreeText(m, ps, "orders.csv", "mask").convert(["丸和工業の件", "丸和工業の件", ""])
    assert list(r) == ["丸和工業の件"] and r["丸和工業の件"].text == "自由記述_0001"


def test_rules_use_dictionary_variants_and_mask_what_still_looks_like_a_name(env):
    p, m, ps = env
    r = FreeText(m, ps, "orders.csv", "rules").convert([
        "丸和工業の清水より HK-2041-A の件。SUS304 で可。",
        "東邦さんから値下げ要請。",
    ])
    a = r["丸和工業の清水より HK-2041-A の件。SUS304 で可。"]
    assert a.text == "社名_0001の人名_0001より 品番_0001 の件。SUS304 で可。" and not a.masked
    b = r["東邦さんから値下げ要請。"]          # 'さん' after an unknown name: still suspicious -> masked
    assert b.masked and b.text.startswith("自由記述_")


def test_llm_finds_short_names_ignores_invented_words_and_is_cached(env):
    p, m, ps = env
    fake = FakeLLM({"東邦さん": [{"text": "東邦", "type": "取引先名"}, {"text": "どこにもない社", "type": "取引先名"}],
                    "Contact: Tamura": [{"text": "Tamura", "type": "人名"}]})
    ft = FreeText(m, ps, "orders.csv", "llm", fake, cache=m.con)
    r = ft.convert(["東邦さんから値下げ要請。JIS B 1176 準拠。", "Sample sent. Contact: Tamura"])
    a = r["東邦さんから値下げ要請。JIS B 1176 準拠。"]
    assert a.text == "社名_0002さんから値下げ要請。JIS B 1176 準拠。" and a.asked and a.llm_unplaced == 1 and not a.masked
    assert "人名_0002" in r["Sample sent. Contact: Tamura"].text
    n = len(fake.asked)
    FreeText(m, ps, "orders.csv", "llm", fake, cache=m.con).convert(["東邦さんから値下げ要請。JIS B 1176 準拠。"])
    assert len(fake.asked) == n          # answered from the cache


def test_review_asks_again_then_masks(env):
    p, m, ps = env
    # first answer misses 北斗; the review question (which shows labels) finds it
    fake = FakeLLM({"社名_": [{"text": "北斗", "type": "取引先名"}]})
    r = FreeText(m, ps, "orders.csv", "llm", fake, cache=m.con).convert(["丸和工業と北斗さんの件"])
    x = r["丸和工業と北斗さんの件"]
    assert x.reviewed and not x.masked and "北斗" not in x.text


def test_score(env):
    p, m, ps = env
    d = Dictionary(m, ps, "orders.csv:")
    assert score("社名_0001の人名_0001より連絡", ps, d)[0] == 0
    assert score("丸和工業より連絡", ps, d)[0] >= REVIEW_AT                 # a replaced name is still there
    assert score("連絡先 tamura@x.example.jp", ps, d)[0] >= REVIEW_AT
    assert score("SUS304 と M8 で可", ps, d)[0] == 0                        # exclude words are fine


def test_words_that_only_look_like_honorifics(env):
    p, m, ps = env
    d = Dictionary(m, ps, "orders.csv:")
    assert score("前回同仕様。ISO 9001の検査成績書を添付。皆さんへ共有。", ps, d)[0] < REVIEW_AT
    assert score("北斗様より連絡", ps, d)[0] >= REVIEW_AT


def test_company_stem_variant():
    from furoshiki.freetext import variants
    assert "北斗" in variants("株式会社北斗精密", "社名") and "丸和" in variants("丸和工業株式会社", "社名")
    assert "東邦" in variants("東邦ダイカスト株式会社", "社名")


def test_address_pattern_and_katakana_stem():
    from furoshiki import packs
    from furoshiki.freetext import variants
    from furoshiki.state import packs_root
    found = {w for k, w, _, _ in packs.load(packs_root(), []).find("所在地 愛知県豊明市栄町南舘3-17 まで")}
    assert "愛知県豊明市栄町南舘3-17" in found
    assert "日進" in variants("日進ベアリング株式会社", "社名")
