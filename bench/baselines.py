#!/usr/bin/env python3
"""Deliberately weak conversions, to show the scorer (eval_conv.py) catches what it should.
  identity     copies the files unchanged              -> every secret left, nothing hidden
  scale        multiplies every money column by one factor    -> relations kept, but ratios (margins) fully visible
Usage: baselines.py SAMPLES_DIR OUT_DIR
"""
import csv
import io
import shutil
import sys
from pathlib import Path

FACTOR = 1.37
MONEY = {"単価", "金額", "原価単価", "原価金額", "粗利", "仕入単価"}   # only money: quantities stay, so 数量×単価=金額 still holds


def read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            pass
    raise ValueError(path)


def scale_csv(src: Path, dst: Path):
    text, enc = read_text(src)
    rows = list(csv.reader(io.StringIO(text)))
    head = rows[0]
    for r in rows[1:]:
        for i, v in enumerate(r):
            if head[i] not in MONEY:
                continue
            try:
                x = float(v)
            except ValueError:
                continue
            r[i] = f"{x * FACTOR:.2f}"
    with open(dst, "w", encoding=enc, newline="") as fh:
        csv.writer(fh).writerows(rows)


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    for name in ("identity", "scale"):
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.name == "truth.json":
                continue
            if name == "scale" and f.suffix == ".csv":
                scale_csv(f, d / f.name)
            else:
                shutil.copy(f, d / f.name)
        print("wrote", d)


if __name__ == "__main__":
    main()
