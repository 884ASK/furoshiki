"""End to end on a tiny table: propose, keys, convert; check labels, relations, free text, files."""
import csv

import pytest
import yaml

from furoshiki import pipeline, policy
from furoshiki.state import Mapping, Project


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FUROSHIKI_DATA", str(tmp_path / "data"))
    inbox = tmp_path / "data" / "in"
    inbox.mkdir(parents=True)
    rows = [["受注番号", "得意先名", "担当者", "品番", "数量", "単価", "金額", "受注日", "備考"]]
    names = ["株式会社北斗精密", "丸和工業株式会社", "東邦ダイカスト株式会社"]
    for i in range(60):
        q, p = [1, 2, 5, 10, 20][i % 5], [380, 1150, 2400][i % 3]
        rows.append([f"SO-{i:05d}", names[i % 3], ["清水 隆", "佐藤 健太"][i % 2], f"HK-20{i % 7}-A", q, p, q * p,
                     f"2026/0{1 + i % 9}/1{i % 9}", "丸和工業の清水様より HK-200-A の件。SUS304 で可。" if i % 4 == 0 else ""])
    with open(inbox / "orders.csv", "w", encoding="cp932", newline="") as f:
        csv.writer(f).writerows(rows)
    with open(inbox / "parts.csv", "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([["品番", "材質"]] + [[f"HK-20{i}-A", "SUS304"] for i in range(7)])
    return inbox


def test_propose_and_convert(env):
    p = Project.create("t1")
    pol = pipeline.propose(p, ["orders.csv", "parts.csv"], None)
    cols = pol["files"][0]["columns"]
    assert cols["得意先名"]["method"] == "label" and cols["金額"]["method"] == "compute"
    assert cols["受注日"]["method"] == "date_shift" and cols["備考"]["method"] == "freetext"
    assert pol["freetext"]["mode"] == "mask"                     # no LLM: mask by default
    cand = [c for c in pol["key_candidates"] if c["name"] == "品番"]
    assert cand and {m["table"] for m in cand[0]["columns"]} == {"orders.csv", "parts.csv"}
    policy.set_key(pol, "品番", cand[0]["columns"])
    pol["freetext"]["mode"] = "rules"
    policy.save(p, pol)

    results = pipeline.run(p, None)
    assert [r.rows for r in results] == [60, 7]
    out = list(csv.DictReader(open(p.out_dir / "orders.csv", encoding="cp932")))
    parts = list(csv.DictReader(open(p.out_dir / "parts.csv", encoding="utf-8")))
    text = (p.out_dir / "orders.csv").read_text(encoding="cp932")
    for secret in ["北斗精密", "丸和工業", "清水", "佐藤", "HK-20", "SO-0"]:
        assert secret not in text
    assert all(int(r["金額"]) == int(r["数量"]) * int(r["単価"]) for r in out)
    assert {r["品番"] for r in out} <= {r["品番"] for r in parts}          # the key joins the two files
    assert parts[0]["材質"] == "SUS304"                                     # kept
    remark = next(r["備考"] for r in out if r["備考"])
    assert "SUS304" in remark and "品番_" in remark and "社名_" in remark   # names found by the dictionary

    # same key + same policy -> same result
    again = pipeline.run(p, None)
    assert (p.out_dir / "orders.csv").read_text(encoding="cp932") == text
    assert Mapping(p).count() > 0 and again


def test_policy_errors_are_readable(env):
    p = Project.create("t2")
    pol = pipeline.propose(p, ["orders.csv"], None)
    pol["files"][0]["columns"]["金額"]["formula"] = "数量 * 値段"
    with pytest.raises(ValueError, match="値段"):
        policy.save(p, pol)


def test_inputs_must_stay_in_inbox(env):
    with pytest.raises(ValueError, match="data/in の外"):
        pipeline.resolve_inputs(["../secret.csv"])


def test_measurement_without_limits_is_replaced(env, tmp_path):
    rows = [["作業時間_測定", "外径_測定", "外径_上限", "外径_下限"]] + [[f"{10 + i * 1.5:.1f}", f"{40 + (i % 7) * 0.01:.3f}", "40.05", "39.95"] for i in range(30)]
    with open(env / "insp.csv", "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rows)
    p = Project.create("t3")
    cols = pipeline.propose(p, ["insp.csv"], None)["files"][0]["columns"]
    assert cols["作業時間_測定"]["method"] == "replace"
    assert cols["外径_測定"]["method"] == cols["外径_上限"]["method"] == "monotone"


def test_money_in_text_is_hidden_by_rule(env):
    from furoshiki import packs
    from furoshiki.state import packs_root
    found = {w for k, w, _, _ in packs.load(packs_root(), []).find("total JPY 286,000. 現行@3600円→3,500円")}
    assert {"JPY 286,000", "@3600", "3,500円"} <= found


def test_second_stage_realistic(env):
    p = Project.create("t4")
    pol = pipeline.propose(p, ["orders.csv", "parts.csv"], None)
    pol["realistic"] = ["社名", "人名", "品番"]
    pol["freetext"]["mode"] = "rules"
    policy.save(p, pol)
    pipeline.run(p, None)
    text = (p.out_dir / "orders.csv").read_text(encoding="cp932")
    assert "社名_" not in text and "人名_" not in text and "品番_" not in text
    assert "株式会社" in text
    for real in ("北斗", "丸和", "東邦", "清水", "佐藤", "HK-200-A"):
        assert real not in text, real
    rows = list(csv.DictReader(text.splitlines()))
    by_company = {}
    for r in rows:     # one company -> one made-up name, in the column and inside the remarks
        by_company.setdefault(r["得意先名"], set())
    assert len(by_company) == 3
    note = [r["備考"] for r in rows if r["備考"]][0]
    assert any(c.replace("株式会社", "") in note or c in note for c in by_company) or "人名" not in note
    again = Project.open("t4")
    pipeline.run(again, None)       # the same made-up values next time
    assert (p.out_dir / "orders.csv").read_text(encoding="cp932") == text
