#!/usr/bin/env python3
"""Score a conversion of the synthetic samples (bench/samples) against truth.json.

Independent of furoshiki's own code on purpose, so a bug is not shared by the converter and its judge.
Usage: eval_conv.py ORIG_DIR CONV_DIR [--json OUT]
  ORIG_DIR  the samples (with truth.json), CONV_DIR  the converted files (same file names)

Checks, per file:
  residue    secrets from truth.json still present anywhere in the file. For xlsx every part of the
             zip is searched (cells, hidden sheets, comments, document properties, drawings), and images are counted.
  relations  share of rows where each relation in truth.json still holds (to be kept: 100%)
  hiding     rank correlation (Spearman) between original and converted: each secret number column, and
             each ratio to be hidden (e.g. 原価/売上). Rows are matched by position. To pass: |rho| < 0.3
  monotone   share of rows whose pass/fail against the limits is unchanged (to be kept: 100%)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
import unicodedata
import zipfile
from pathlib import Path

import polars as pl
from openpyxl import load_workbook

RHO_LIMIT = 0.3


def nf(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def blob_and_images(path: Path) -> tuple[str, int]:
    """All text inside the file (NFKC), and the number of images."""
    if path.suffix.lower() == ".xlsx":
        parts, images = [], 0
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.startswith("xl/media/"):
                    images += 1
                elif n.endswith((".xml", ".rels", ".vml")):
                    xml = z.read(n).decode("utf-8", "replace")
                    parts.append(re.sub(r"<[^>]+>", " ", xml))
        import html
        return nf(html.unescape("\n".join(parts))), images
    return nf(read_text(path)), 0


def present(secret: str, blob: str) -> bool:
    """A number-only secret counts only as a whole number (8800 inside 3188004 is chance, not a leak)."""
    if re.fullmatch(r"[\d.,]+", secret):
        return re.search(rf"(?<![\d.]){re.escape(secret)}(?![\d])", blob) is not None
    return secret in blob


def table(path: Path) -> pl.DataFrame:
    """A simple table (header in the first row) as strings."""
    if path.suffix.lower() == ".xlsx":
        ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
        rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
        w = len(rows[0])
        rows = [(r + [""] * w)[:w] for r in rows]     # trailing empty cells are not stored
        return pl.DataFrame(rows[1:], schema=rows[0], orient="row")
    rows = list(csv.reader(io.StringIO(read_text(path))))
    return pl.DataFrame(rows[1:], schema=rows[0], orient="row")


def num(df: pl.DataFrame, col: str) -> pl.Series:
    return df[col].str.replace_all(r"[,¥円\s]", "").cast(pl.Float64, strict=False)


def spearman(a: pl.Series, b: pl.Series) -> float | None:
    d = pl.DataFrame({"a": a, "b": b}).drop_nulls().filter(pl.col("a").is_finite() & pl.col("b").is_finite())
    if d.height < 5:
        return None
    r = d.select(pl.corr("a", "b", method="spearman")).item()
    return None if r is None or math.isnan(r) else round(r, 3)


def round_half_up(x: float, nd: int = 0) -> float:
    """Excel's ROUND (half away from zero), not Python's round-half-even."""
    s = 10 ** nd
    return math.copysign(math.floor(abs(x) * s + 0.5 + 1e-9), x) / s


def check_relation(formula: str, orig: pl.DataFrame, conv: pl.DataFrame) -> float:
    left, right = [x.strip() for x in formula.split("=", 1)]
    cols = sorted({c for c in conv.columns if re.search(rf"(?<![\w]){re.escape(c)}(?![\w])", formula)}, key=len, reverse=True)
    expr = right
    names = {}
    for i, c in enumerate(cols):
        expr = re.sub(rf"(?<![\w]){re.escape(c)}(?![\w])", f"v{i}", expr)
        names[f"v{i}"] = num(conv, c).to_list()
    target = num(conv, left).to_list()
    ok = n = 0
    for r in range(conv.height):
        env = {k: v[r] for k, v in names.items()}
        if target[r] is None or any(v is None for v in env.values()):
            continue
        n += 1
        try:
            val = eval(expr, {"__builtins__": {}, "round": round_half_up}, env)
        except ZeroDivisionError:
            continue
        ok += abs(val - target[r]) <= 0.5 + 1e-9 * abs(val)
    return round(ok / n, 4) if n else 0.0


def evaluate(orig_dir: Path, conv_dir: Path) -> dict:
    truth = json.loads((orig_dir / "truth.json").read_text(encoding="utf-8"))
    report = {"files": {}, "summary": {}}
    tot = {"must": [0, 0], "should": [0, 0]}
    for fname, spec in truth["files"].items():
        conv_path = conv_dir / fname
        fr: dict = {}
        report["files"][fname] = fr
        if not conv_path.exists():
            fr["missing"] = True
            continue
        blob, images = blob_and_images(conv_path)
        secrets = [s for s in truth["secrets"] if s["file"] == fname and len(nf(s["text"])) >= 2]
        left = [s for s in secrets if present(nf(s["text"]), blob)]
        for tier in tot:
            tot[tier][0] += sum(s["tier"] == tier for s in left)
            tot[tier][1] += sum(s["tier"] == tier for s in secrets)
        fr["residue"] = {"must": f"{sum(s['tier'] == 'must' for s in left)}/{sum(s['tier'] == 'must' for s in secrets)}",
                         "should": f"{sum(s['tier'] == 'should' for s in left)}/{sum(s['tier'] == 'should' for s in secrets)}",
                         "examples": [f"{s['text']}（{s['kind']}）" for s in left if s["tier"] == "must"][:8]}
        if spec.get("format") == "xlsx-form":
            fr["images"] = images
            # relations in forms are Excel formulas: they must still be there, at the same cells
            wo, wc = load_workbook(orig_dir / fname), load_workbook(conv_path)
            first = wo.worksheets[0].title
            fo = {c.coordinate: c.value for row in wo[first].iter_rows() for c in row
                  if isinstance(c.value, str) and c.value.startswith("=")}
            fc = {c.coordinate: c.value for row in wc[first].iter_rows() for c in row} if first in wc.sheetnames else {}
            fr["formulas_kept"] = f"{sum(fc.get(a) == f for a, f in fo.items())}/{len(fo)}"
            fr["sheets"] = wc.sheetnames
            continue
        orig, conv = table(orig_dir / fname), table(conv_path)
        if conv.height != orig.height:
            fr["rows"] = f"行数が違う: 元 {orig.height} / 変換後 {conv.height}"
            continue
        fr["relations"] = {f: check_relation(f, orig, conv) for f in (r["formula"] for r in spec.get("relations", []))}
        hiding = {}
        for c in spec.get("numeric_secret", []):
            if c in conv.columns:
                hiding[c] = spearman(num(orig, c), num(conv, c))
        for a, b in spec.get("hide_ratios", []):
            if a in conv.columns and b in conv.columns:
                hiding[f"{a}/{b}"] = spearman(num(orig, a) / num(orig, b), num(conv, a) / num(conv, b))
        fr["hiding"] = hiding
        mono = {}
        for m, lo, hi in spec.get("monotone", []):
            if all(c in conv.columns for c in (m, lo, hi)):
                po = ((num(orig, m) >= num(orig, lo)) & (num(orig, m) <= num(orig, hi))).to_list()
                pc = ((num(conv, m) >= num(conv, lo)) & (num(conv, m) <= num(conv, hi))).to_list()
                mono[m] = round(sum(x == y for x, y in zip(po, pc)) / len(po), 4)
        if mono:
            fr["monotone"] = mono
        for c in spec.get("monotone_changed", []):
            if c in conv.columns:   # order is kept on purpose; the values themselves must change
                same = (num(orig, c) == num(conv, c)).to_list()
                fr.setdefault("unchanged_share", {})[c] = round(sum(bool(x) for x in same) / len(same), 4)
    rels = [v for f in report["files"].values() for v in f.get("relations", {}).values()]
    hides = [abs(v) for f in report["files"].values() for v in f.get("hiding", {}).values() if v is not None]
    monos = [v for f in report["files"].values() for v in f.get("monotone", {}).values()]
    report["summary"] = {
        "residue_must": f"{tot['must'][0]}/{tot['must'][1]}", "residue_should": f"{tot['should'][0]}/{tot['should'][1]}",
        "relations_kept": f"{sum(v == 1.0 for v in rels)}/{len(rels)}",
        "hidden": f"{sum(v < RHO_LIMIT for v in hides)}/{len(hides)}", "max_abs_rho": max(hides) if hides else None,
        "monotone_kept": f"{sum(v == 1.0 for v in monos)}/{len(monos)}",
        "images_left": sum(f.get("images", 0) for f in report["files"].values()),
        "form_formulas_kept": [f["formulas_kept"] for f in report["files"].values() if "formulas_kept" in f],
        "missing_files": [k for k, f in report["files"].items() if f.get("missing")],
    }
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("orig"); ap.add_argument("conv"); ap.add_argument("--json")
    a = ap.parse_args()
    rep = evaluate(Path(a.orig), Path(a.conv))
    if a.json:
        Path(a.json).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    s = rep["summary"]
    print(f"残った秘密（必ず伏せる）: {s['residue_must']}   （伏せたい）: {s['residue_should']}")
    print(f"計算の関係が保たれた: {s['relations_kept']}   単調にそろった: {s['monotone_kept']}")
    print(f"隠せた数値・比（|順位相関| < {RHO_LIMIT}）: {s['hidden']}   最大 |ρ| = {s['max_abs_rho']}")
    print(f"残った画像: {s['images_left']}   出力がないファイル: {s['missing_files'] or 'なし'}")
    if s["form_formulas_kept"]:
        print(f"帳票の式が残った: {', '.join(s['form_formulas_kept'])}")
    for fname, f in rep["files"].items():
        if f.get("residue", {}).get("examples"):
            print(f"  {fname}: 残った例 {', '.join(f['residue']['examples'][:4])}")


if __name__ == "__main__":
    sys.exit(main())
