"""The conversion itself (design.md 1): applies a confirmed policy to the tables.

Two passes so free text can find names replaced in any table:
  A. for every table, give labels to the values of label/key columns (mapping table, SQLite)
  B. per table: numbers (replace, compute, monotone), dates, free text, labels, drop -> write
CSV is streamed with Polars; every value is text in and text out.
"""
from __future__ import annotations

import shutil
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from . import forms, numbers, relations, tables
from .freetext import Dictionary, FreeText
from .packs import PackSet
from .policy import entry_for, label_format
from .realistic import Realistic
from .state import Mapping, Project
from .tables import Source

N = "__n__"     # prefix of the helper columns holding numbers


@dataclass
class TableResult:
    table: str
    output: str
    rows: int = 0
    seconds: float = 0.0
    columns: dict[str, str] = field(default_factory=dict)       # column -> what was done (for the report)
    freetext: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def _table_name(src: Source, entry: dict) -> str:
    """Labels are numbered per table; the forms of one template count as one table."""
    return entry["match"] if src.format == "form" else src.id


def _label_scope(table: str, c: dict) -> tuple[str, str, str]:
    """(scope, kind, label format) of a label/key column."""
    if c["method"] == "key":
        return f"key:{c['key']}", c.get("kind", c["key"]), label_format(c["key"])
    kind = c.get("kind", "その他")
    return f"{table}:{kind}", kind, label_format(kind)


def run(project: Project, pol: dict, srcs: list[Source], packs: PackSet, llm=None,
        progress=lambda msg, frac=None: None) -> list[TableResult]:
    mapping = Mapping(project)
    if project.out_dir.exists():
        shutil.rmtree(project.out_dir)
    project.out_dir.mkdir(parents=True)
    plan = []
    for src in srcs:
        entry = entry_for(pol, src)
        if entry is None:
            raise ValueError(f"{src.id} の方針がありません。方針を作り直してください")
        plan.append((src, entry))

    # ---- A. labels for label/key columns, over all tables ----------------------------------
    label_maps: dict[tuple[str, str], dict[str, str]] = {}
    for i, (src, entry) in enumerate(plan):
        progress(f"{src.id}: 名前と番号にラベルを付けています", i / (2 * len(plan)))
        cols = {n: c for n, c in entry["columns"].items() if c["method"] in ("label", "key")}
        if not cols:
            continue
        lf = tables.scan(src, project.work)
        missing = [n for n in cols if n not in lf.collect_schema().names()]
        if missing and src.format == "form":      # an item this form does not have (another file of the template)
            cols = {n: c for n, c in cols.items() if n not in missing}
        elif missing:
            raise ValueError(f"{src.id} に列 {', '.join(missing)} がありません（方針と中身が合いません）")
        uniq = lf.select([pl.col(n).unique().implode() for n in cols]).collect(engine="streaming")
        for n, c in cols.items():
            scope, kind, fmt = _label_scope(_table_name(src, entry), c)
            label_maps[(src.id, n)] = mapping.labels(scope, uniq[n][0].to_list(), kind, fmt)

    # ---- B. everything else, per table ---------------------------------------------------
    results: list[TableResult] = []
    dictionary = None
    if (any(c["method"] == "freetext" for _, e in plan for c in e["columns"].values()) and
            pol.get("freetext", {}).get("mode", "mask") != "mask") or pol.get("realistic"):
        progress("名前の辞書を作っています", 0.5)
        dictionary = Dictionary(mapping, packs)
    real = Realistic(project, mapping, pol.get("realistic") or [], dictionary)
    sheets: dict[Path, list[tuple[Source, pl.DataFrame]]] = {}
    form_files = {src.path for src, _ in plan if src.format == "form"}
    date_days = numbers.date_offset_days(lambda *a: project.rand("dates", *a))
    for i, (src, entry) in enumerate(plan):
        t0 = time.time()
        progress(f"{src.id}: 変換しています", (len(plan) + i) / (2 * len(plan)))
        res = TableResult(src.id, src.path.name)
        lf = tables.scan(src, project.work)
        names = lf.collect_schema().names()
        cols = entry["columns"]
        extra = [n for n in names if n not in cols]
        if src.format == "form":
            # items of this file the template's policy does not know: safe default; items it lacks: skipped
            cols = {n: c for n, c in cols.items() if n in names}
            for n in extra:
                cols[n] = {"kind": "自由記述", "method": "freetext", "why": "方針にない項目", "by": "default"}
            if extra:
                res.notes.append(f"方針にない項目 {', '.join(extra)} は自由記述として処理しました")
        elif extra:
            raise ValueError(f"{src.id} に方針にない列 {', '.join(extra)} があります。方針を作り直してください")
        if src.format == "form":
            label_maps.update(_form_labels(mapping, src, entry, cols, lf))
        out_exprs = _table_exprs(project, pol, src, cols, names, lf, label_maps, date_days, mapping, packs, llm, res,
                                 lambda m, f=(len(plan) + i) / (2 * len(plan)): progress(m, f), dictionary, real)
        final = out_exprs()
        if real.on:      # the report shows the text as it is written out
            for f in res.findings:
                if f.get("converted"):
                    f["converted"] = real.sub(f["converted"])
        if src.format == "csv":
            dst = project.out_dir / src.path.name
            tables.write(src, final, dst, project.work)
        elif src.path in form_files:
            sheets.setdefault(src.path, []).append((src, final.collect()))
        else:
            df = final.collect()
            sheets.setdefault(src.path, []).append((src, df))
        res.seconds = round(time.time() - t0, 2)
        results.append(res)
    for path, parts in sheets.items():
        if path in form_files:
            conv = {s.sheet: (forms.layout(s), df) for s, df in parts if s.format == "form"}
            tabs = {s.sheet: df for s, df in parts if s.format != "form"}
            removed = forms.write(path, project.out_dir / path.name, conv, tabs)
            for r in results:
                if r.output == path.name:
                    r.notes.append("帳票は形を保ったまま値を変換しました（式はそのまま。Excel で開くと計算し直されます）")
                    if removed:
                        r.notes.append("値の外にある情報を消しました: " + "、".join(removed))
                    r.removed = removed
            continue
        tables.write_sheets(parts, project.out_dir / path.name)
        hidden = tables.hidden_sheets(path)
        note = "xlsx は値だけの新しいファイルとして書き出しました（コメント・画像・作成者などの情報は入りません）"
        if hidden:
            note += f"。隠しシート {', '.join(hidden)} は書き出していません"
        for r in results:
            if r.output == path.name:
                r.notes.append(note)
    progress("終わりました", 1.0)
    return results


def _table_exprs(project, pol, src, cols, names, lf, label_maps, date_days, mapping, packs, llm, res, progress_msg,
                 dictionary=None, real=None):
    """Build the lazy frame of the converted table. Returns a function giving it (after one pass for unique values)."""
    def num(c):
        return pl.col(N + c)

    # numbers needed: replace / compute / monotone columns and inputs of compute
    rels = {n: relations.Relation.parse(n, str(c["formula"])) for n, c in cols.items() if c["method"] == "compute"}
    need_num = {n for n, c in cols.items() if c["method"] in ("replace", "compute", "monotone")}
    for r in rels.values():
        need_num.update(r.inputs)
    lf = lf.with_columns([numbers.number_expr(n).alias(N + n) for n in sorted(need_num)])
    count_rows = pl.len().alias("__rows__")
    uniq_cols = [n for n, c in cols.items() if c["method"] in ("replace",)]
    text_cols = [n for n, c in cols.items() if c["method"] == "freetext" or (c["method"] == "date_shift" and c.get("jitter"))]
    q = [count_rows] + [num(n).unique().implode().alias(N + n) for n in uniq_cols] + [pl.col(n).unique().implode() for n in text_cols]
    uniq = lf.select(q).collect(engine="streaming")
    res.rows = int(uniq["__rows__"][0])

    # replace
    for n in uniq_cols:
        c = cols[n]
        scope = c.get("scope", n)
        rng = pol.get("numbers", {}).get(scope)
        if not rng:
            raise ValueError(f"{src.id} の {n}: 数値の範囲（numbers.{scope}）が方針にありません。方針を作り直してください")
        dec = int(c.get("decimals", 0))
        rand = lambda *a, s=scope: project.rand("num", s, *a)
        old = [v for v in uniq[N + n][0].to_list() if v is not None]
        new = [numbers.replace_value(v, rng["lo"], rng["hi"], dec, rand, int(rng.get("salt", 0))) for v in old]
        lf = lf.with_columns(num(n).replace(old, new).alias(N + n))
        res.columns[n] = f"数値を置き換え（値ごと、{len(old)} 種類）"
    # monotone, per link
    links = {}
    mono_dec = {}
    for n, c in cols.items():
        if c["method"] == "monotone":
            links.setdefault(c["link"], []).append(n)
    for link, members in links.items():
        rng = pol.get("links", {}).get(link) or {"lo": 0.0, "hi": 1.0}
        fn = numbers.Monotone.build(rng["lo"], rng["hi"], lambda *a, l=link: project.rand("mono", l, *a))
        out_dec = fn.decimals(max(int(cols[n].get("decimals", 0)) for n in members))
        for n in members:
            mono_dec[n] = out_dec
            lf = lf.with_columns(num(n).map_batches(lambda s, fn=fn: pl.Series(fn(s.to_numpy().astype(float))),
                                                    return_dtype=pl.Float64).fill_nan(None).alias(N + n))
            res.columns[n] = f"大小の順だけ保つ（{link} の組で同じ変換）"
    # compute, in dependency order
    for r in relations.order_for_compute(list(rels.values())):
        dec = int(cols[r.target].get("decimals", _decimals_of(cols, r.target)))
        lf = lf.with_columns(r.expr(dec, col=num).alias(N + r.target))
        res.columns[r.target] = f"計算し直す（{r.formula}）"

    # free text
    ft_results = {}
    for n in [n for n, c in cols.items() if c["method"] == "freetext"]:
        mode = pol.get("freetext", {}).get("mode", "mask")
        if mode == "llm" and (llm is None or not llm.available):
            res.notes.append(f"{n}: LLM が使えないため、決まった手順だけで処理しました（疑いの残る文は丸ごと伏せます）")
        ft = FreeText(mapping, packs, src.id, mode, llm, cache=mapping.con, dictionary=dictionary)
        conv = ft.convert(uniq[n][0].to_list(), progress=lambda m: progress_msg(f"{src.id}: {n}: {m}"))
        ft_results[n] = {t: r.text for t, r in conv.items()}
        kinds = Counter(f.kind for r in conv.values() for f in r.found)
        res.freetext[n] = {"mode": mode, "texts": len(conv), "found": dict(kinds),
                           "asked": sum(r.asked for r in conv.values()), "reviewed": sum(r.reviewed for r in conv.values()),
                           "masked": sum(r.masked for r in conv.values()),
                           "llm_unplaced": sum(r.llm_unplaced for r in conv.values())}
        for t, r in conv.items():
            if r.masked or r.reviewed or r.score >= 30:
                res.findings.append({"table": src.id, "column": n, "score": 100 if r.masked else r.score,
                                     "what": "自由記述", "original": t[:200], "converted": r.text[:200],
                                     "why": "；".join(r.reasons) or ("見直しで疑いが消えた" if r.reviewed else ""),
                                     "done": "丸ごと伏せた" if r.masked else ("見直した" if r.reviewed else "そのまま")})
        res.columns[n] = {"mask": "自由記述を丸ごと伏せる", "rules": "自由記述の中の名前・番号を伏せる（決まった手順）",
                          "llm": "自由記述の中の名前・番号を伏せる（LLM と決まった手順）"}[mode]

    def build():
        out = []
        for n in names:
            c = cols[n]
            m = c["method"]
            if m == "drop":
                res.columns[n] = "列ごと消す"
                continue
            if m in ("label", "key"):
                mp = label_maps.get((src.id, n), {})
                if real is not None and real.on:
                    mp = real.values(mp)
                out.append(pl.col(n).replace(mp).alias(n))
                res.columns[n] = "ラベルに置き換え" + ("（ファイルをまたいでそろえる）" if m == "key" else "") + \
                    ("。2段目で本物らしい値に" if real is not None and c.get("kind") in real.kinds else "")
            elif m in ("replace", "compute", "monotone"):
                dec = mono_dec[n] if m == "monotone" else int(c.get("decimals", 0))
                if m == "compute":
                    dec = int(c.get("decimals", _decimals_of(cols, n)))
                fmt = numbers.NumFormat(dec, c.get("prefix", ""), c.get("suffix", ""))
                out.append(fmt.expr(num(n)).alias(n))
            elif m == "date_shift":
                fmt = c.get("format")
                if not fmt:
                    raise ValueError(f"{src.id} の {n}: 日付の書き方（format）が方針にありません")
                jit = None
                if c.get("jitter"):
                    vals = [v for v in uniq[n][0].to_list() if v]
                    jit = pl.col(n).replace_strict(vals, [int(project.rand("jitter", v) * 7) - 3 for v in vals],
                                                   default=0, return_dtype=pl.Int64)
                out.append(numbers.date_expr(n, fmt, date_days, jit).alias(n))
                res.columns[n] = "日付をずらす" + ("（値ごとにも少しずらす）" if jit is not None else "（案件全体で同じ日数）")
            elif m == "freetext":
                mp = ft_results.get(n, {})
                if real is not None and real.on:
                    mp = real.values(mp)
                out.append(pl.col(n).replace(mp).alias(n))
            else:
                out.append(pl.col(n))
                res.columns[n] = "そのまま"
        return lf.select(out)

    return build


def _form_labels(mapping, src, entry, cols, lf) -> dict:
    """Labels for items pass A skipped (items of this file that only the safe default covers)."""
    out = {}
    need = [n for n, c in cols.items() if c["method"] in ("label", "key") and n not in entry["columns"]]
    if need:
        df = lf.select(need).collect()
        for n in need:
            scope, kind, fmt = _label_scope(_table_name(src, entry), cols[n])
            out[(src.id, n)] = mapping.labels(scope, df[n].to_list(), kind, fmt)
    return out


def _decimals_of(cols: dict, name: str) -> int:
    c = cols[name]
    if "decimals" in c:
        return int(c["decimals"])
    return 0
