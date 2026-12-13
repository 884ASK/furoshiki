"""Forms (帳票): finding the parts of a quotation, converting it in place, removing what is outside the values."""
import io
import zipfile
from datetime import datetime

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment

from furoshiki import forms, pipeline, tables
from furoshiki.state import Project


def make_quote(path, n, customer="株式会社北斗精密", person="加藤 誠", parts=("HK-2041-B", "KS-0664", "MW3302B")):
    wb = Workbook()
    ws = wb.active
    ws.title = "御見積書"
    wb.properties.creator = "清水 拓也"
    ws.merge_cells("B2:G2")
    ws["B2"] = "御 見 積 書"
    ws["B4"] = f"{customer} 御中"
    ws["B5"] = f"{person} 様"
    ws["F4"] = "見積番号"; ws["G4"] = f"Q2026-{n:04d}"
    ws["F5"] = "見積日"; ws["G5"] = datetime(2026, 11, 4); ws["G5"].number_format = "yyyy/mm/dd"
    ws["B7"] = "件名"; ws["C7"] = "北斗様向け 量産部品 御見積"
    ws["E9"] = "愛知県豊明市栄町南舘3-17"
    ws["E11"] = "担当：清水 拓也"
    for j, h in enumerate(["No", "品番", "品名", "数量", "単価", "金額"]):
        ws.cell(row=15, column=1 + j, value=h)
    for k, part in enumerate(parts):
        r = 16 + k
        ws.cell(row=r, column=1, value=k + 1); ws.cell(row=r, column=2, value=part)
        ws.cell(row=r, column=3, value=f"部品{k}"); ws.cell(row=r, column=4, value=10 * (k + 1))
        ws.cell(row=r, column=5, value=[420, 1180, 2650][k]); ws.cell(row=r, column=6, value=f"=D{r}*E{r}")
    ws["E21"] = "合計"; ws["F21"] = f"=SUM(F16:F{15 + len(parts)})"
    ws["B23"] = "備考"; ws["C23"] = "加藤様ご指示の HK-2041-B は JIS B 1176 対応品です。"
    ws["G4"].comment = Comment("値引き 5% まで可と北斗の加藤さんに伝達済み", "清水")
    ws.row_dimensions[30].hidden = True
    ws["B30"] = "社外秘 原価率 62%"
    hs = wb.create_sheet("原価計算")
    hs.sheet_state = "hidden"
    hs.append(["品番", "原価"])
    hs.append([parts[0], 280])
    ws["H16"] = "='原価計算'!B2"
    wb.save(path)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FUROSHIKI_DATA", str(tmp_path / "data"))
    inbox = tmp_path / "data" / "in"
    inbox.mkdir(parents=True)
    make_quote(inbox / "quote_0031.xlsx", 31)
    make_quote(inbox / "quote_0032.xlsx", 32, "丸和工業株式会社", "佐藤 健太", ("KS-0664", "AB-1000", "MW3302B"))
    return inbox


def test_sheet_kind(env):
    assert [s.format for s in tables.sources(env / "quote_0031.xlsx")] == ["form"]
    wb = Workbook()
    wb.active.append(["品番", "数量"])
    for i in range(5):
        wb.active.append([f"P-{i}", i])
    assert not forms.is_form_sheet(wb.active)


def test_layout(env):
    lay = forms.read(env / "quote_0031.xlsx", "御見積書", forms.label_packs())
    items = lay.by_name()
    assert items["明細:品番"].values == ["HK-2041-B", "KS-0664", "MW3302B"]
    assert items["明細:単価"].cells == ["E16", "E17", "E18"]
    assert "明細:金額" not in items and "F16" in lay.formulas            # formulas stay formulas
    assert items["見積番号"].values == ["Q2026-0031"]
    assert items["@B4"].values == ["株式会社北斗精密"] and items["@B4"].suffix == " 御中"
    assert items["担当"].prefix == "担当：" and items["担当"].values == ["清水 拓也"]
    assert "B2" in lay.labels                                              # the title is part of the form


def test_convert_quotes(env):
    p = Project.create("f1")
    pol = pipeline.propose(p, ["quote_0031.xlsx", "quote_0032.xlsx"], None)
    assert len(pol["files"]) == 1 and pol["files"][0]["match"] == "quote_*.xlsx#御見積書"   # one template
    cols = pol["files"][0]["columns"]
    assert cols["@B4"]["kind"] == "社名" and cols["明細:No"]["method"] == "keep"
    assert cols["明細:単価"]["scope"] == "単価"
    pipeline.run(p, None)
    out = p.out_dir / "quote_0031.xlsx"
    wb = load_workbook(out)
    assert wb.sheetnames == ["御見積書"] and wb.properties.creator == "furoshiki"
    ws = wb.active
    assert ws["B4"].value.endswith(" 御中") and "北斗" not in ws["B4"].value
    assert ws["F16"].value == "=D16*E16" and ws["F21"].value.startswith("=SUM(")
    assert ws["G4"].comment is None and ws["B30"].value is None and ws["H16"].value is None
    assert isinstance(ws["G5"].value, datetime) and ws["G5"].value != datetime(2026, 11, 4)
    assert ws["A16"].value == 1 and ws["E16"].value != 420
    with zipfile.ZipFile(out) as z:
        blob = " ".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
        assert not any(n.startswith("xl/media/") for n in z.namelist())
    for secret in ("北斗", "加藤", "清水", "Q2026-0031", "HK-2041-B", "豊明市", "原価計算", "62%"):
        assert secret not in blob, secret
    notes = " ".join(pipeline.last_run(p)[0]["notes"])
    assert "隠しシート" in notes and "コメント" in notes


def test_policy_screen_with_forms(env):
    from fastapi.testclient import TestClient
    from furoshiki.web.app import app
    import time

    def wait_job(c, name):
        for _ in range(200):
            j = c.get(f"/p/{name}/job").json()
            if j["state"] != "running":
                return j
            time.sleep(0.05)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    from urllib.parse import unquote
    r = c.post("/start", data={"inputs": ["quote_0031.xlsx", "quote_0032.xlsx"]}, follow_redirects=False)
    fw = unquote(r.headers["location"].split("/")[2])
    assert wait_job(c, fw)["state"] == "done"
    page = c.get(f"/p/{fw}/policy").text
    assert "quote_*.xlsx#御見積書" in page and "明細:品番" in page and "HK-2041-B" in page
    c.post(f"/p/{fw}/run", data={})
    assert wait_job(c, fw)["state"] == "done"
    page = c.get(f"/p/{fw}/result").text
    assert "隠しシート" in page and "コメント 1 個" in page
