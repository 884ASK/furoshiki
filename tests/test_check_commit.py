import importlib.util
import sqlite3
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_commit", Path(__file__).resolve().parent.parent / "scripts" / "check_commit.py")
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)


def test_blocks_data_folder_and_data_files_outside_bench(monkeypatch, tmp_path):
    monkeypatch.setattr(cc, "ROOT", tmp_path)
    probs = cc.check([("data/raw/x.csv", b"a"), ("src/x.xlsx", b"a"), ("bench/samples/x.csv", b"a"), ("src/ok.py", b"print(1)")])
    assert any(p.startswith("data/raw/x.csv") for p in probs)
    assert any(p.startswith("src/x.xlsx") for p in probs)
    assert not any(p.startswith(("bench/", "src/ok.py")) for p in probs)


def test_blocks_keys(monkeypatch, tmp_path):
    monkeypatch.setattr(cc, "ROOT", tmp_path)
    # built at run time so this file itself does not trip the check
    assert cc.check([("a.md", b"-----BEGIN OPENSSH " + b"PRIVATE KEY-----\n")])
    assert cc.check([("a.py", b"api_" + b"key = '" + b"abcdefghijklmnopqrstuvwxyz123456'")])
    assert not cc.check([("a.py", b"api_key = ''  # set in the settings screen")])


def test_blocks_original_values_from_mapping(monkeypatch, tmp_path):
    monkeypatch.setattr(cc, "ROOT", tmp_path)
    db = tmp_path / "data" / "projects" / "p1"
    db.mkdir(parents=True)
    con = sqlite3.connect(db / "state.sqlite")
    con.execute("CREATE TABLE mapping (original TEXT, label TEXT)")
    con.execute("INSERT INTO mapping VALUES ('本物商事株式会社', '社名_001'), ('AB', '略_1')")
    con.commit(); con.close()
    assert cc.check([("docs/note.md", "メモ: 本物商事株式会社".encode())])
    assert not cc.check([("docs/note.md", "AB だけなら短すぎて照合しない".encode())])
