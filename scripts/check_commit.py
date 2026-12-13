#!/usr/bin/env python3
"""Pre-commit check: stop commits that would put real data, client data or keys into Git.

Runs on the host with the standard library only (no Docker needed). Checks the staged files:
  1. nothing under data/ (real data, projects, keys, mapping tables)
  2. no data files (csv, tsv, xlsx, sqlite, parquet ...) outside bench/ (only synthetic test data lives there)
  3. no key-like text (private keys, API tokens)
  4. no original value from any project's mapping table (data/projects/*/state.sqlite, table mapping(original))
Usage: check_commit.py            (checks the staged files; used by .githooks/pre-commit)
       check_commit.py FILE...    (checks these files as they are on disk)
A human can bypass with `git commit --no-verify` after reading the message.
"""
from __future__ import annotations

import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".ods", ".parquet", ".sqlite", ".sqlite3", ".db", ".gguf", ".key", ".pem"}
DATA_OK_UNDER = ("bench/",)
KEY_PATTERNS = [
    (re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "秘密鍵"),
    (re.compile(rb"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}"), "API キーらしい文字列"),
    (re.compile(rb"\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"), "GitHub のトークン"),
    (re.compile(rb"\bAKIA[0-9A-Z]{16}\b"), "AWS のキー"),
    (re.compile(rb"(?i)(?:api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?[A-Za-z0-9/+_-]{24,}"), "キーらしい代入"),
]
MIN_VALUE_LEN = 4   # shorter original values match too often by chance


def staged() -> list[tuple[str, bytes]]:
    names = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], cwd=ROOT,
                           capture_output=True, check=True).stdout.decode().split("\0")
    out = []
    for n in filter(None, names):
        blob = subprocess.run(["git", "show", f":{n}"], cwd=ROOT, capture_output=True).stdout
        out.append((n, blob))
    return out


def original_values() -> set[bytes]:
    vals: set[bytes] = set()
    for db in (ROOT / "data" / "projects").glob("*/state.sqlite"):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            for (v,) in con.execute("SELECT original FROM mapping"):
                if isinstance(v, str) and len(v) >= MIN_VALUE_LEN:
                    vals.add(v.encode("utf-8"))
            con.close()
        except sqlite3.Error:
            continue   # no mapping table yet
    return vals


def check(files: list[tuple[str, bytes]]) -> list[str]:
    problems = []
    originals = original_values()
    for name, blob in files:
        p = name.replace("\\", "/")
        if p.startswith("data/"):
            problems.append(f"{p}: data/ の中のファイルは Git に入れません")
            continue
        if Path(p).suffix.lower() in DATA_EXT and not p.startswith(DATA_OK_UNDER):
            problems.append(f"{p}: データのファイルは bench/（架空のデータ）の外に置けません")
        for rx, what in KEY_PATTERNS:
            if rx.search(blob):
                problems.append(f"{p}: {what}が含まれています")
        for v in originals:
            if v in blob:
                problems.append(f"{p}: 案件の対応表にある本物の値が含まれています（{len(v.decode('utf-8'))} 文字の値）")
                break
    return problems


def main() -> int:
    files = [(f, Path(f).read_bytes()) for f in sys.argv[1:]] if len(sys.argv) > 1 else staged()
    problems = check(files)
    if problems:
        print("コミットを止めました（furoshiki のコミット前の検査）:", file=sys.stderr)
        for x in problems:
            print("  - " + x, file=sys.stderr)
        print("本当に問題がなければ、人が確かめてから git commit --no-verify で通せます。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
