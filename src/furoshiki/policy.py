"""The conversion policy (policy.yaml): built from the files as a proposal, confirmed and edited by a person.

Plain dicts so the YAML stays readable and hand-editable:

project: 2026-12_受発注
packs_off: []                       # packs to leave out (all packs under packs/ are used); packs_used is a note
freetext: {mode: mask}              # mask | rules | llm  (no LLM: mask is the default; see design.md 3)
keys:                               # columns that join files: same value -> same label in every file
  品番: {label: "品番_{n:04d}"}
numbers:  {単価: {lo, hi, salt, rho}} # 'replace' per scope (default: the column name): range, keyed variant, |rank corr| seen
links:    {外径: {lo: .., hi: ..}}   # ranges for 'monotone', per link (a measurement and its limits)
key_candidates: [...]               # what the program saw overlapping (shown in the policy screen)
files:
  - match: orders.csv               # file name, or file#sheet; wildcards allowed for next month's files
    source: {format: csv, encoding: cp932, delimiter: ","}
    columns:
      得意先名: {kind: 社名, method: label, why: 列名, by: program}
      品番:     {kind: 品番, method: key, key: 品番}
      金額:     {kind: 金額, method: compute, formula: 数量 * 単価, decimals: 0}
      ...
"""
from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

import polars as pl
import yaml

from . import numbers, profile, relations
from .llm import LLM
from .packs import PackSet
from .state import Project
from .tables import Source, sample_frame

METHODS = {
    "label": "ラベルに置き換える（ファイルごと）",
    "key": "ラベルに置き換える（ファイルをまたいでそろえる）",
    "replace": "数値を置き換える",
    "compute": "計算し直す",
    "monotone": "大小の順だけ保つ（測定値と規格値）",
    "date_shift": "日付をずらす",
    "freetext": "自由記述として処理する",
    "keep": "そのまま",
    "drop": "列ごと消す",
}
FREETEXT_MODES = {
    "mask": "丸ごと伏せる",
    "rules": "手順で見つけた所だけ伏せる（取りこぼしあり）",
    "llm": "LLM と手順で見つけた所を伏せる",
}
LABEL_PREFIX = {"ロット・製造番号": "ロット"}


def label_format(kind: str) -> str:
    return f"{LABEL_PREFIX.get(kind, kind)}_{{n:04d}}"


def load(project: Project) -> dict | None:
    p = project.policy_path
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None


def save(project: Project, pol: dict) -> None:
    validate(pol)
    project.policy_path.write_text(yaml.safe_dump(pol, allow_unicode=True, sort_keys=False, width=200), encoding="utf-8")


def entry_for(pol: dict, src: Source) -> dict | None:
    for f in pol.get("files", []):
        if f["match"] == src.id or fnmatch.fnmatch(src.id, f["match"]):
            return f
    return None


def validate(pol: dict) -> None:
    """Raise ValueError with a readable message when the policy cannot be applied."""
    for f in pol.get("files", []):
        cols = f.get("columns", {})
        rels = []
        for name, c in cols.items():
            m = c.get("method")
            if m not in METHODS:
                raise ValueError(f"{f['match']} の {name}: 変換のしかた「{m}」はありません")
            if m == "key" and not c.get("key"):
                raise ValueError(f"{f['match']} の {name}: キーの名前がありません")
            if m == "compute":
                r = relations.Relation.parse(name, str(c.get("formula", "")))
                for i in r.inputs:
                    if i not in cols:
                        raise ValueError(f"{f['match']} の {name}: 式の中の列「{i}」がありません")
                rels.append(r)
            if m == "monotone" and not c.get("link"):
                raise ValueError(f"{f['match']} の {name}: どの項目とそろえるか（link）がありません")
        relations.order_for_compute(rels)
    from .realistic import KINDS as REAL_KINDS
    bad = [k for k in pol.get("realistic") or [] if k not in REAL_KINDS]
    if bad:
        raise ValueError(f"2段目（本物らしい値）にできない分類です: {', '.join(bad)}")
    if pol.get("freetext", {}).get("mode", "mask") not in FREETEXT_MODES:
        raise ValueError(f"自由記述の扱い「{pol['freetext']['mode']}」はありません")


def propose(project: Project, srcs: list[Source], packs: PackSet, pack_names: list[str], llm: LLM | None,
            progress=lambda msg: None) -> dict:
    """A first policy for these tables: program first, LLM for the unclear columns."""
    tables: dict[str, tuple[pl.DataFrame, list[profile.ColumnProfile]]] = {}
    units = group_forms(srcs)
    for match, members in units:
        progress(f"{match} を調べています")
        frames = [sample_frame(s, project.work) for s in members]
        df = pl.concat(frames, how="diagonal").fill_null("") if len(frames) > 1 else frames[0]
        hints = {}
        if members[0].format == "form":
            from .forms import layout
            for s in members:
                hints.update({i.name: i.hint for i in layout(s).items})
        profs = [profile.profile_column(c, df[c].to_list(), packs, hints.get(c)) for c in df.columns]
        tables[match] = (df, profs)
    progress("列の意味を決めています" + ("（迷う列は LLM に聞きます）" if llm is not None and llm.available else ""))
    profile.classify([p for _, ps in tables.values() for p in ps], llm)

    pol: dict = {"project": project.name, "packs_off": [], "packs_used": pack_names,
                 "freetext": {"mode": "llm" if llm is not None and llm.available else "mask"},
                 "realistic": [],      # second stage: kinds whose labels become realistic made-up values
                 "keys": {}, "numbers": {}, "links": {}, "key_candidates": [], "files": []}
    num_values: dict[str, list[float]] = {}
    num_decimals: dict[str, int] = {}
    link_values: dict[str, list[float]] = {}
    for match, members in units:
        src = members[0]
        units_members = members
        df, profs = tables[match]
        cols: dict[str, dict] = {}
        nums = {}
        for p in profs:
            c = {"kind": p.kind, "method": profile.DEFAULT_METHOD.get(p.kind, "label"), "why": p.reason, "by": p.by}
            if c["method"] in ("replace", "monotone"):
                c["decimals"] = p.decimals
                if p.numfmt.prefix or p.numfmt.suffix:
                    c["prefix"], c["suffix"] = p.numfmt.prefix, p.numfmt.suffix
                nums[p.name] = p
            if c["method"] == "replace":
                # a column of a form's detail table shares its numbers with tables of the same name (明細:単価 -> 単価)
                c["scope"] = p.name.split(":", 1)[1] if src.format == "form" and ":" in p.name else p.name
            if c["method"] == "monotone":
                c["link"] = profile.stem(p.name)
            if c["method"] == "date_shift":
                if p.date_format:
                    c["format"] = p.date_format
                else:      # the name says date, the values are not dates (見積日より30日)
                    c.update(kind="自由記述" if src.format == "form" else "その他",
                             method="freetext" if src.format == "form" else "label", why=p.reason + "。値が日付の形ではない")
            if p.kind == "番号" and _row_numbers(df[p.name].to_list()):
                c.update(method="keep", why="行の番号（1, 2, 3 …）")
            if src.format == "form" and p.by == "default" and p.number_share < 0.5 and p.avg_len >= 4:
                # a cell of a form the program cannot name is mostly a sentence (件名, 有効期限 …)
                c.update(kind="自由記述", method="freetext", why=p.reason.split("。")[0] + "。帳票の文として扱う")
            cols[p.name] = c
        # keeping only the order is for measurements compared with their limits; without a limit column in the
        # group (or when the LLM called a time or a count a measurement) the numbers are replaced instead
        groups: dict[str, list[str]] = {}
        for n, c in cols.items():
            if c["method"] == "monotone":
                groups.setdefault(c["link"], []).append(n)
        for link, members in groups.items():
            if not any(cols[n]["kind"] == "規格値" for n in members) or not any(cols[n]["kind"] == "測定値" for n in members):
                for n in members:
                    cols[n].update(method="replace", scope=n, why=cols[n]["why"] + "。上限・下限と組になっていないので値を置き換える")
                    cols[n].pop("link", None)
        # calculation relations among the replaced numbers
        rel_cols = [n for n, p in nums.items() if cols[n]["method"] == "replace"]
        if len(rel_cols) >= 2:
            fl = df.select([numbers.number_expr(n).alias(n) for n in rel_cols])
            for r in relations.find(fl, rel_cols, {n: nums[n].decimals for n in rel_cols}):
                cols[r.target].update(method="compute", formula=r.formula,
                                      why=f"{r.formula} が {r.share:.0%} の行で成り立つ", by="program")
                cols[r.target].pop("scope", None)
        for n, p in nums.items():
            vals = df.select(numbers.number_expr(n)).to_series().drop_nulls().to_list()
            if cols[n]["method"] == "replace":
                num_values.setdefault(cols[n]["scope"], []).extend(vals)
                num_decimals[cols[n]["scope"]] = max(num_decimals.get(cols[n]["scope"], 0), p.decimals)
            elif cols[n]["method"] == "monotone":
                link_values.setdefault(cols[n]["link"], []).extend(vals)
        entry = {"match": match, "source": {"format": src.format}, "columns": cols}
        if src.format == "csv":
            entry["source"].update(encoding=src.encoding, delimiter=src.delimiter)
        else:
            entry["source"]["sheet"] = src.sheet
        if len(units_members) > 1:
            entry["source"]["files"] = [s.id for s in units_members]
        pol["files"].append(entry)
    for scope, vals in num_values.items():
        dec = num_decimals.get(scope, 0)
        lo, hi = numbers.replace_range(vals, lambda *a, s=scope: project.rand("range", s, *a), dec)
        salt, rho = numbers.choose_salt(vals, lo, hi, dec, lambda *a, s=scope: project.rand("num", s, *a))
        pol["numbers"][scope] = {"lo": lo, "hi": hi, "salt": salt, "rho": rho}
    for link, vals in link_values.items():
        pol["links"][link] = {"lo": min(vals), "hi": max(vals)} if vals else {"lo": 0.0, "hi": 1.0}
    pol["key_candidates"] = profile.key_candidates(tables)
    return pol


def _row_numbers(values: list[str]) -> bool:
    """1, 2, 3 … (each table or form starting again at 1): a position, not an identifier."""
    vals = [v.strip() for v in values if v and v.strip()]
    if len(vals) < 2 or not all(v.isdigit() for v in vals):
        return False
    n = sorted({int(v) for v in vals})
    return n[0] == 1 and n == list(range(1, len(n) + 1)) and len(n) <= 1000


def group_forms(srcs: list[Source]) -> list[tuple[str, list[Source]]]:
    """Forms made from the same template (same sheet name, same items) share one policy entry, matched by a
    wildcard so next month's files of the template use it too. Every other table is an entry of its own."""
    out: list[tuple[str, list[Source]]] = []
    templates: dict[tuple, list[Source]] = {}
    for s in srcs:
        if s.format != "form":
            out.append((s.id, [s]))
            continue
        from .forms import layout
        sig = (s.sheet, tuple(sorted(i.name for i in layout(s).items)))
        if sig not in templates:
            templates[sig] = []
            out.append((sig, templates[sig]))     # placeholder, filled below
        templates[sig].append(s)
    result = []
    for match, members in out:
        if isinstance(match, tuple):
            members = templates[match]
            match = members[0].id if len(members) == 1 else f"{_glob([m.path.name for m in members])}#{members[0].sheet}"
        result.append((match, members))
    return result


def _glob(names: list[str]) -> str:
    pats = {re.sub(r"\d+", "*", n) for n in names}
    if len(pats) == 1:
        return pats.pop()
    pre = os.path.commonprefix(names)
    suf = os.path.commonprefix([n[::-1] for n in names])[::-1]
    return f"{pre}*{suf}"


def set_key(pol: dict, key: str, members: list[dict]) -> None:
    """Make these columns (table, column) one key: same value -> same label in every file."""
    for m in members:
        f = next(f for f in pol["files"] if f["match"] == m["table"])
        c = f["columns"][m["column"]]
        c["method"], c["key"] = "key", key
    pol["keys"].setdefault(key, {"label": label_format(key)})


def sources_in(paths: list[Path]) -> list[Source]:
    from .tables import sources
    out = []
    for p in paths:
        out.extend(sources(p))
    return out
