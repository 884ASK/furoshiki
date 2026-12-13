import csv
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FUROSHIKI_DATA", str(tmp_path / "data"))
    from furoshiki.web.app import app
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    return c


def wait_job(c, name):
    for _ in range(200):
        j = c.get(f"/p/{name}/job").json()
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def start(c, inputs):
    """Press 変換する: returns the project made for it, after its policy is ready."""
    from urllib.parse import unquote
    r = c.post("/start", data={"inputs": inputs}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/wait")
    name = unquote(r.headers["location"].split("/")[2])
    assert wait_job(c, name)["state"] == "done"
    return name


def upload(c, name, text):
    return c.post("/upload", files={"files": (name, text.encode("utf-8"), "text/csv")})


def test_whole_flow(client, tmp_path):
    rows = [["得意先名", "数量", "単価", "金額", "備考"]] + [[f"株式会社テスト{i % 3}", i + 1, 100 + i, (i + 1) * (100 + i), "テスト0の件"] for i in range(20)]
    page = upload(client, "t.csv", "\n".join(",".join(map(str, r)) for r in rows)).text
    assert "t.csv" in page and "いま置いた" in page and "変換する" in page
    name = start(client, ["t.csv"])
    assert name.endswith("_t")
    page = client.get(f"/p/{name}/policy").text
    assert "変換の方針" in page and "得意先名" in page and "社名_0001" in page and "計算し直す" in page
    # a person changes a column; OK saves and converts
    r = client.post(f"/p/{name}/policy", data={"then": "run", "freetext_mode": "mask", "f0|備考|kind": "自由記述", "f0|備考|method": "drop"},
                    follow_redirects=False)
    assert r.headers["location"].endswith("/wait")
    assert wait_job(client, name)["state"] == "done"
    res = client.get(f"/p/{name}/result").text
    assert "社名_0001" in res and "列ごと消す" in res and "フォルダに出力" in res and "方針からやり直す" in res
    converted = res.split("<h2>変換後のデータ</h2>")[1].split("<summary>元のデータ</summary>")[0]
    assert "テスト0" not in converted
    assert "株式会社テスト0" in res.split("<summary>元のデータ</summary>")[1]            # the original, on this screen only
    assert "出力しました" in client.post(f"/p/{name}/approve", data={}).text
    out = list(csv.reader(open(tmp_path / "data" / "out" / name / "t.csv", encoding="utf-8")))
    assert out[0] == ["得意先名", "数量", "単価", "金額"]
    assert "出力済み" in client.get("/").text


def test_save_only_and_back_to_the_policy(client):
    upload(client, "t.csv", "得意先名,数量\n株式会社テスト,1\n株式会社テスト2,2\n")
    name = start(client, ["t.csv"])
    r = client.post(f"/p/{name}/policy", data={"then": "", "freetext_mode": "mask"})
    assert "保存しました" in r.text
    assert client.get(f"/p/{name}", follow_redirects=False).headers["location"].endswith("/policy")


def test_other_sites_cannot_post(client):
    r = client.post("/start", data={"inputs": ["x"]}, headers={"origin": "https://evil.example"}, follow_redirects=False)
    assert r.status_code == 403


def test_only_local_host_names(tmp_path, monkeypatch):
    monkeypatch.setenv("FUROSHIKI_DATA", str(tmp_path / "data"))
    from furoshiki.web.app import app
    assert TestClient(app, base_url="http://evil.example").get("/").status_code == 403


def test_upload_rejects_other_files(client):
    r = client.post("/upload", files={"files": ("x.exe", b"MZ", "application/octet-stream")})
    assert "CSV・TSV・xlsx だけ" in r.text


def test_nothing_chosen(client):
    assert "1つ以上選んで" in client.post("/start", data={}).text


def test_look_of_labels_on_policy_screen(client):
    rows = [["得意先名", "品番", "数量"]] + [[f"株式会社テスト{i % 3}", f"OZA60{i % 4}-00{i % 3}az", i + 1] for i in range(20)]
    upload(client, "t.csv", "\n".join(",".join(map(str, r)) for r in rows))
    name = start(client, ["t.csv"])
    page = client.get(f"/p/{name}/policy").text
    assert "変換後の見た目" in page and "品番_0001" in page
    client.post(f"/p/{name}/policy", data={"then": "run", "freetext_mode": "mask", "realistic_shown": "1",
                                           "real|社名": "1", "real|品番": "1"})
    assert wait_job(client, name)["state"] == "done"
    page = client.get(f"/p/{name}/result").text
    converted = page.split("<h2>変換後のデータ</h2>")[1].split("<summary>元のデータ</summary>")[0]
    assert "社名_" not in converted and "株式会社" in converted and "テスト" not in converted
    import re
    assert "OZA" not in converted and re.search(r"[A-Z]{3}\d{3}-\d{3}[a-z]{2}", converted)


def test_japanese_names(client):
    upload(client, "受発注.csv", "得意先名,数量\n株式会社テスト,1\n株式会社テスト2,2\n")
    name = start(client, ["受発注.csv"])
    assert name.endswith("_受発注")
    client.post(f"/p/{name}/policy", data={"then": "run", "freetext_mode": "mask"})
    assert wait_job(client, name)["state"] == "done"
    assert name in client.get("/").text and "社名_0001" in client.get(f"/p/{name}/result").text
    assert start(client, ["受発注.csv"]) == name + "_2"          # the same day and file: a new name
