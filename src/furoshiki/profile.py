"""Structure of a table and the meaning of each column (design.md 7).

Program first: column-name hints from the packs and the shape of the values decide the clear cases.
Only columns that stay unclear go to the LLM (if there is one), with the hints the program computed.
Without an LLM, an unclear column gets the safe choice: text is replaced by labels, numbers are replaced.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

import polars as pl

from . import numbers
from .llm import LLM
from .packs import PackSet, nfkc

SAMPLE_ROWS = 5000

KINDS = ["社名", "人名", "部署", "住所", "電話番号", "メール", "郵便番号", "URL", "拠点", "品番", "図番", "ロット・製造番号",
         "番号", "製品名", "設備", "金額", "単価", "数量", "測定値", "規格値", "日付", "区分", "単位", "通貨", "材質",
         "自由記述", "その他"]
NUMERIC_KINDS = {"金額", "単価", "数量", "測定値", "規格値"}
TEXT_ONLY_KINDS = {"社名", "人名", "部署", "住所", "メール", "URL", "拠点", "製品名", "自由記述", "材質", "単位", "通貨"}
KIND_DEFS = """分類の意味:
- 社名: 会社名（略称・英語表記・(株)付きも含む） / 人名: 個人の氏名（ローマ字も含む） / 部署: 部・課などの組織名
- 住所・電話番号・メール・郵便番号・URL / 拠点: 工場・事業所・倉庫・納入先の名前
- 品番: 部品や製品を指す英数字の記号（型式・P/N） / 図番: 図面番号 / ロット・製造番号: LOT・シリアル・製番
- 番号: 伝票番号・注文番号・取引先コードのような識別の番号 / 製品名: 品物の名前（英語も含む） / 設備: 機械・ライン・号機
- 金額: 合計の値段・売上・原価 / 単価: 1個あたりの値段 / 数量: 個数・時間などの量
- 測定値: 検査や計測の値 / 規格値: 測定値の上限・下限・公差 / 日付: 年月日・日時
- 区分: 少ない種類の値を繰り返す区分・状態・ランク / 単位・通貨・材質（SUS304 など）
- 自由記述: 文章のメモ・備考 / その他: どれにも当たらないもの"""

DEFAULT_METHOD = {
    "社名": "label", "人名": "label", "住所": "label", "電話番号": "label", "メール": "label", "郵便番号": "label", "URL": "label",
    "拠点": "label", "品番": "label", "図番": "label", "ロット・製造番号": "label", "番号": "label", "製品名": "label",
    "設備": "label", "部署": "keep", "金額": "replace", "単価": "replace", "数量": "replace", "測定値": "monotone",
    "規格値": "monotone", "日付": "date_shift", "区分": "keep", "単位": "keep", "通貨": "keep", "材質": "keep",
    "自由記述": "freetext", "その他": "label",
}
KEYABLE = {"品番", "図番", "ロット・製造番号", "番号", "社名"}


@dataclass
class ColumnProfile:
    name: str
    rows: int
    filled: int
    distinct: int
    samples: list[str]
    number_share: float
    decimals: int
    date_format: str | None
    date_share: float
    avg_len: float
    shapes: list[str]
    pattern_kinds: dict[str, float]          # pack pattern kind -> share of values fully matching
    hint_kinds: list[str]                    # from column-name hints
    kind: str = "その他"
    reason: str = ""
    by: str = "program"                     # program | llm | default | person
    numfmt: numbers.NumFormat = field(default_factory=numbers.NumFormat)

    def hints_text(self) -> str:
        return (f"文字の形: {' | '.join(self.shapes[:5])} ／ 数値として読める {self.number_share:.0%}（小数 {self.decimals} 桁）"
                f" ／ 日付として読める {self.date_share:.0%} ／ 異なる値 {self.distinct}/{self.filled}"
                f" ／ 平均の長さ {self.avg_len:.0f} 文字")


def shape(v: str) -> str:
    out = []
    for ch in nfkc(v):
        k = "A" if ch.isascii() and ch.isupper() else "a" if ch.isascii() and ch.islower() else "9" if ch.isdigit() \
            else ch if ch.isascii() else "あ"
        if not out or out[-1] != k or k not in "Aa9あ":
            out.append(k)
    return "".join(out)


def profile_column(name: str, values: list[str], packs: PackSet, hint: str | None = None) -> ColumnProfile:
    filled = [v for v in values if v is not None and v.strip() != ""]
    n = len(filled) or 1
    distinct = list(dict.fromkeys(filled))
    fmt, dshare = numbers.date_format(filled)
    pattern_kinds: dict[str, float] = {}
    sample_for_patterns = distinct[:300]
    if sample_for_patterns:
        for p in packs.packs:
            for pat in p.patterns:
                share = sum(bool(pat.regex.fullmatch(nfkc(v).strip())) for v in sample_for_patterns) / len(sample_for_patterns)
                if share > 0:
                    pattern_kinds[pat.kind] = max(pattern_kinds.get(pat.kind, 0), share)
    nshare = sum(numbers.is_number(v) for v in filled) / n
    nf = numbers.NumFormat.detect(filled) if nshare > 0.5 else numbers.NumFormat()
    shapes = [s for s, _ in Counter(shape(v) for v in distinct[:500]).most_common(5)]
    rng = distinct[:: max(1, len(distinct) // 10)][:10]
    return ColumnProfile(name=name, rows=len(values), filled=len(filled), distinct=len(distinct), samples=rng,
                         number_share=nshare, decimals=nf.decimals, date_format=fmt, date_share=dshare,
                         avg_len=sum(len(v) for v in filled) / n, shapes=shapes, pattern_kinds=pattern_kinds,
                         hint_kinds=packs.column_kinds(name if hint is None else hint), numfmt=nf)


def decide(p: ColumnProfile) -> tuple[str | None, str]:
    """The kind when it is clear from the program's view, else (None, why it is unclear)."""
    if p.filled == 0:
        return "その他", "空の列"
    numeric = p.number_share >= 0.95
    is_date = p.date_share >= 0.9
    for kind in p.hint_kinds:
        if kind == "日付":
            if is_date:
                return "日付", f"列名と値（{p.date_format}）"
            continue
        if kind in NUMERIC_KINDS:
            if numeric:
                return kind, "列名と値（数値）"
            continue
        if kind in TEXT_ONLY_KINDS and numeric:
            continue
        if kind == "自由記述" or p.avg_len < 60 or kind in ("住所",):
            return kind, "列名"
    if is_date:
        return "日付", f"値が日付（{p.date_format}）"
    for kind in ("メール", "電話番号", "郵便番号", "URL"):
        if p.pattern_kinds.get(kind, 0) >= 0.9:
            return kind, "値の形"
    if p.avg_len >= 25 and p.distinct >= 0.5 * p.filled and not numeric:
        return "自由記述", "長い文章"
    if numeric:
        return None, "数値だが列名から意味が分からない"
    if p.hint_kinds:
        return None, f"列名は「{p.hint_kinds[0]}」らしいが値と合わない"
    return None, "列名から意味が分からない"


PROMPT = """表の1列について、列名と値の例とプログラムが調べた手がかりを見て、その列が何の情報かを分類から1つ選んでください。
列名が意味を持たない場合は値から判断してください。

分類: {kinds}
{defs}

列名: {column}
値の例: {samples}
（プログラムが調べた手がかり）{hints}

JSON だけを出力してください。形式: {{"kind": "<分類>"}}"""
SCHEMA = {"type": "object", "properties": {"kind": {"type": "string", "enum": KINDS}}, "required": ["kind"]}


def classify(profiles: list[ColumnProfile], llm: LLM | None) -> None:
    """Fill in kind / reason / by for every profile."""
    unclear = []
    for p in profiles:
        kind, why = decide(p)
        if kind:
            p.kind, p.reason, p.by = kind, why, "program"
        else:
            unclear.append((p, why))
    if unclear and llm is not None and llm.available:
        prompts = [PROMPT.format(kinds="／".join(KINDS), defs=KIND_DEFS, column=p.name,
                                 samples=" | ".join(s[:60] for s in p.samples), hints=p.hints_text()) for p, _ in unclear]
        for (p, why), ans in zip(unclear, llm.ask_many(prompts, SCHEMA)):
            k = (ans.data or {}).get("kind")
            if k in KINDS and not (k in NUMERIC_KINDS and p.number_share < 0.95) and not (k == "日付" and p.date_share < 0.9):
                p.kind, p.reason, p.by = k, f"LLM が判断（{why}）", "llm"
            else:
                _default(p, why + "。LLM の答えが使えない")
    else:
        for p, why in unclear:
            _default(p, why)


def _default(p: ColumnProfile, why: str) -> None:
    p.kind = "数量" if p.number_share >= 0.95 else "その他"
    p.reason = f"{why}。安全のため{'数値を置き換える' if p.kind == '数量' else 'ラベルに置き換える'}"
    p.by = "default"


def sample(lf: pl.LazyFrame) -> pl.DataFrame:
    return lf.head(SAMPLE_ROWS).collect()


def stem(name: str) -> str:
    """Item name shared by a measurement and its limits: 外径_測定 / 外径_上限 -> 外径."""
    s = re.sub(r"(?i)[_\-\s(（]*(測定値?|実測値?|計測値?|上限値?|下限値?|規格|公差|usl|lsl|upper|lower|max|min|measured|value)[)）]*", "", name)
    return s.strip("_- ") or name


def key_candidates(tables: dict[str, tuple[pl.DataFrame, list[ColumnProfile]]]) -> list[dict]:
    """Columns whose values overlap with another column (in any file): candidates for keys that join files."""
    cols = []
    for tid, (df, profs) in tables.items():
        for p in profs:
            if p.kind in KEYABLE and p.distinct >= 3:
                vals = {nfkc(v).strip() for v in df[p.name].to_list() if v and v.strip()}
                cols.append((tid, p.name, p.kind, vals))
    parent = {(t, c): (t, c) for t, c, _, _ in cols}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (t1, c1, k1, v1), (t2, c2, k2, v2) in ((x, y) for i, x in enumerate(cols) for y in cols[i + 1:]):
        inter = len(v1 & v2)
        if inter >= 3 and inter >= 0.3 * min(len(v1), len(v2)):
            parent[find((t1, c1))] = find((t2, c2))
    groups: dict = {}
    kinds = {(t, c): k for t, c, k, _ in cols}
    for t, c, _, _ in cols:
        groups.setdefault(find((t, c)), []).append((t, c))
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        kind = Counter(kinds[m] for m in members).most_common(1)[0][0]
        out.append({"name": kind, "columns": [{"table": t, "column": c} for t, c in members]})
    return out
