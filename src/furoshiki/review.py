"""Checks after writing (design.md 12) and the report a person reads before approving.

Leak findings get a score 0..100; from REVIEW_AT the report asks a person to look.
  free text      scored and looked at again during conversion (freetext.py); collected here
  kept columns   distinct values of columns left as they were, checked against every name replaced in the
                 project and the packs' patterns (a client name inside a 'keep' column is a leak)
  numbers        rank correlation between original and converted values (sample rows), for each replaced
                 or computed column and for the ratios between them (原価/売上 ...): |rho| >= 0.3 is a finding
The report kept in work/ shows original excerpts (it stays on this PC); the copy put next to the approved
files holds no original values.
"""
from __future__ import annotations

import itertools
import json
import time
from pathlib import Path

import polars as pl

from . import numbers, tables
from .freetext import REVIEW_AT, Dictionary
from .packs import PackSet, nfkc
from .policy import entry_for
from .state import Mapping, Project
from .tables import Source

RHO_LIMIT = 0.3
SAMPLE = 5000
MAX_KEEP_VALUES = 200_000
MONEY = {"金額", "単価"}


def _num(df: pl.DataFrame, c: str) -> list[float | None]:
    return df.select(numbers.number_expr(c)).to_series().to_list()


def _rho(a: list, b: list) -> float | None:
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 10:
        return None
    return round(numbers.rank_corr([p[0] for p in pairs], [p[1] for p in pairs]), 3)


def check(project: Project, pol: dict, srcs: list[Source], results: list, packs: PackSet) -> dict:
    mapping = Mapping(project)
    dictionary = Dictionary(mapping, packs)
    findings: list[dict] = [f for r in results for f in r.findings]
    num_rows: list[dict] = []
    for src, r in zip(srcs, results):
        entry = entry_for(pol, src)
        cols = entry["columns"]
        out_path = project.out_dir / r.output
        out_src = next((s for s in tables.sources(out_path) if s.id == src.id or s.format == "csv"), None)
        if out_src is None:
            findings.append({"table": src.id, "column": "", "score": 100, "what": "出力", "why": "出力が見つからない", "done": ""})
            continue
        out_names = set(tables.scan(out_src, project.work / "check").collect_schema().names())
        orig_names = set(tables.scan(src, project.work).collect_schema().names())
        cols = {c: spec for c, spec in cols.items() if c in out_names and c in orig_names}   # forms: items may differ
        # kept columns
        for c, spec in cols.items():
            if spec["method"] != "keep":
                continue
            vals = tables.scan(out_src, project.work / "check").select(pl.col(c).unique().head(MAX_KEEP_VALUES)).collect(
                engine="streaming")[c].to_list()
            hits = []
            for v in vals:
                if not v:
                    continue
                t = nfkc(v)
                if dictionary.regex and dictionary.regex.search(t):
                    hits.append(v)
                elif any(True for _ in packs.find(t)):
                    hits.append(v)
            filled = [v for v in vals if v]
            if len(filled) > 20 and sum(numbers.is_number(v) for v in filled) >= 0.95 * len(filled):
                findings.append({"table": src.id, "column": c, "score": 60, "what": "そのままの列",
                                 "why": f"数値の列をそのまま残している（{len(filled)} 種類以上の値）",
                                 "original": "", "converted": "（そのまま）",
                                 "done": "そのまま（隠すなら方針で「数値を置き換える」に）"})
            if hits:
                findings.append({"table": src.id, "column": c, "score": 90, "what": "そのままの列",
                                 "why": f"置き換えた名前や番号の形が {len(hits)} 種類の値に含まれている",
                                 "original": "、".join(hits[:5]), "converted": "（そのまま）",
                                 "done": "そのまま（方針で「ラベル」などに変えてください）"})
        # numbers
        targets = [c for c, spec in cols.items() if spec["method"] in ("replace", "compute")]
        if not targets:
            continue
        orig = tables.sample_frame(src, project.work, SAMPLE)
        conv = tables.sample_frame(out_src, project.work / "check", SAMPLE)
        o = {c: _num(orig, c) for c in targets}
        n = {c: _num(conv, c) for c in targets}
        for c in targets:
            rho = _rho(o[c], n[c])
            num_rows.append({"table": src.id, "name": c, "rho": rho})
        money = [c for c in targets if cols[c].get("kind") in MONEY][:8]
        for a, b in itertools.combinations(money, 2):
            ro = [x / y if x is not None and y not in (None, 0) else None for x, y in zip(o[a], o[b])]
            rc = [x / y if x is not None and y not in (None, 0) else None for x, y in zip(n[a], n[b])]
            num_rows.append({"table": src.id, "name": f"{a} ÷ {b}", "rho": _rho(ro, rc)})
        for row in num_rows:
            if row["table"] == src.id and row["rho"] is not None and abs(row["rho"]) >= RHO_LIMIT:
                findings.append({"table": src.id, "column": row["name"], "score": 70, "what": "数値",
                                 "why": f"元の値と大小の順が似ている（順位相関 {row['rho']}）",
                                 "done": "そのまま（方針の案を作り直すと、別の置き換え方を選び直します）"})
    findings.sort(key=lambda f: -f["score"])
    return {"findings": findings, "numbers": num_rows}


def build(project: Project, pol: dict, srcs: list[Source], results: list, packs: PackSet, llm_model: str | None) -> dict:
    chk = check(project, pol, srcs, results, packs)
    review = [f for f in chk["findings"] if f["score"] >= REVIEW_AT and f.get("done") != "丸ごと伏せた"]
    ft = [r.freetext for r in results if r.freetext]
    rep = {
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project": project.name, "llm": llm_model or "なし", "freetext_mode": pol.get("freetext", {}).get("mode", "mask"),
        "tables": [r.__dict__ | {"findings": None} for r in results],
        "summary": {
            "tables": len(results), "rows": sum(r.rows for r in results), "seconds": round(sum(r.seconds for r in results), 2),
            "to_review": len(review),
            "masked_texts": sum(v.get("masked", 0) for f in ft for v in f.values()),
            "asked_llm": sum(v.get("asked", 0) for f in ft for v in f.values()),
            "numbers_checked": len([x for x in chk["numbers"] if x["rho"] is not None]),
            "numbers_hidden": len([x for x in chk["numbers"] if x["rho"] is not None and abs(x["rho"]) < RHO_LIMIT]),
            "max_rho": max([abs(x["rho"]) for x in chk["numbers"] if x["rho"] is not None], default=None),
        },
        "findings": chk["findings"],
        "numbers": chk["numbers"],
    }
    (project.work / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


def load(project: Project) -> dict | None:
    p = project.work / "report.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def markdown(rep: dict) -> str:
    """The report without any original value, to put next to the approved files."""
    s = rep["summary"]
    lines = [f"# furoshiki 変換の報告（{rep['project']}）", "",
             f"- 作成: {rep['created']}　LLM: {rep['llm']}　自由記述: {rep['freetext_mode']}",
             f"- 表 {s['tables']} 個・{s['rows']:,} 行・{s['seconds']} 秒",
             f"- 数値と比: {s['numbers_hidden']}/{s['numbers_checked']} が元の順と似ていない（|順位相関| < {RHO_LIMIT}、最大 {s['max_rho']}）",
             f"- 自由記述: LLM に聞いた {s['asked_llm']} 件、疑いが残り丸ごと伏せた {s['masked_texts']} 件",
             f"- 人が確かめた要確認の項目: {s['to_review']} 件", "", "## 表ごとの変換", ""]
    for t in rep["tables"]:
        lines += [f"### {t['table']}（{t['rows']:,} 行）", ""]
        lines += [f"- {c}: {w}" for c, w in t["columns"].items()]
        lines += [f"- 注: {n}" for n in t.get("notes", [])]
        lines.append("")
    lines += ["この報告には元の値を含めていません。対応表と鍵は変換した PC の中にだけあります。", ""]
    return "\n".join(lines)


def write_exit_copy(rep: dict, dst: Path) -> None:
    (dst / "furoshiki-report.md").write_text(markdown(rep), encoding="utf-8")
