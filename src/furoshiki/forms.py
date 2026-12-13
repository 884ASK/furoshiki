"""Forms (帳票): Excel sheets laid out for people, like quotations (design.md 10).

The program reads the sheet as a grid of cells and finds:
  - detail tables: a header row of words with at least 2 rows of values under it   -> "明細:品番"
  - label and value: a cell like 見積番号 / 件名 with its value on the right or below  -> "見積番号"
    (also in one cell: "担当：佐藤 花子")
  - names with a suffix: "丸和工業株式会社 御中", "田中 一郎 様"                    -> "@B4" as 社名 / 人名
  - the other cells: words of the form itself (kept) or text (free text)          -> "@B13"
Each of these becomes a column of a small table, so the policy, the screen and the conversion are the same
as for tables. Formulas stay formulas (Excel computes them again), so totals keep their relations.
What is outside the values is removed: images, charts, comments, document properties, hidden sheets,
hidden rows and columns, defined names, links to other files, headers and footers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import polars as pl
from openpyxl import load_workbook
from openpyxl.packaging.core import DocumentProperties
from openpyxl.utils import get_column_letter

from .packs import PackSet, nfkc
from . import packs as packs_mod

MIN_DETAIL_ROWS = 2
SUFFIX = re.compile(r"^(?P<body>.{2,40}?)[\s　]*(?P<suffix>御中|様|殿)$")
INCELL = re.compile(r"^(?P<label>[^：:\d]{1,8})[\s　]*[：:][\s　]*(?P<value>.+)$")
# words that are part of the form itself, not data
FORM_WORDS = re.compile(r"^(御?見積書?|御?請求書|納品書|注文書|発注書|受領書|検収書|仕様書|明細書?|下記の?通り.{0,20}|"
                        r"以下余白|以上|備考|小計|合計|総合計|税込|税抜|消費税.{0,8}|値引き?|送料|摘要|単位|数量|単価|金額|"
                        r"品名|品番|No\.?|項目|内容|件名|宛先|御中|様|ページ|頁|円|個|式|本|枚|台|kg|m)$", re.I)


def is_formula(v) -> bool:
    return isinstance(v, str) and v.startswith("=")


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v).upper()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute, v.second) == (0, 0, 0) else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    return str(v)


def _plain(s: str) -> str:
    return re.sub(r"[\s　]+", "", nfkc(s))


def is_form_word(s: str) -> bool:
    return bool(FORM_WORDS.match(_plain(s)))


@dataclass
class Item:
    name: str                       # column name in the policy: 明細:品番 / 見積番号 / @B4
    what: str                       # detail | field | incell | suffix | cell
    cells: list[str]                # addresses of the value cells (formulas are left out)
    values: list[str]               # their text
    types: list[str] = field(default_factory=list)   # number | date | text, per cell
    prefix: str = ""                # kept around the converted value (担当： / " 御中")
    suffix: str = ""
    hint: str = ""                  # text for the column-name hints (the label, the header)
    formulas: int = 0               # formula cells in the same column (detail tables)


@dataclass
class Layout:
    items: list[Item]
    labels: list[str]               # addresses of label / header / form-word cells (kept as they are)
    formulas: list[str]             # addresses of formula cells (kept, Excel computes them)

    def frame(self) -> pl.DataFrame:
        """The items as one table: each item a column, padded with empty strings."""
        n = max((len(i.values) for i in self.items), default=0)
        return pl.DataFrame({i.name: pl.Series(i.name, i.values + [""] * (n - len(i.values)), dtype=pl.String)
                             for i in self.items})

    def by_name(self) -> dict[str, Item]:
        return {i.name: i for i in self.items}


def is_form_sheet(ws) -> bool:
    """A sheet is a plain table when its first filled row is a header of words starting at the left edge and
    the rows below fill the same columns; anything else (titles, merged cells, scattered cells) is a form."""
    if getattr(ws, "merged_cells", None) and len(ws.merged_cells.ranges) > 0:
        return True
    rows = []
    for r in ws.iter_rows(max_row=40, values_only=True):
        rows.append(list(r))
    rows = [r for r in rows if any(v is not None and str(v).strip() != "" for v in r)]
    if len(rows) < 2:
        return len(rows) == 1 and sum(v is not None for v in rows[0]) < 2
    head = rows[0]
    filled = [i for i, v in enumerate(head) if v is not None and str(v).strip() != ""]
    if len(filled) < 2 or filled[0] != 0 or any(not isinstance(head[i], str) for i in filled):
        return True
    width = filled[-1] + 1
    good = 0
    for r in rows[1:]:
        cells = [i for i, v in enumerate(r) if v is not None and str(v).strip() != ""]
        if cells and max(cells) < width + 1 and len(cells) >= 0.4 * len(filled):
            good += 1
    return good < 0.8 * (len(rows) - 1)


_PACKS: PackSet | None = None
_LAYOUTS: dict[tuple, Layout] = {}


def label_packs() -> PackSet:
    """Every pack's column hints, for telling labels of a form from its data (the same in every step)."""
    global _PACKS
    if _PACKS is None:
        from .state import packs_root
        _PACKS = PackSet(list(packs_mod.available(packs_root()).values()))
    return _PACKS


def layout(src) -> Layout:
    st = src.path.stat()
    key = (str(src.path), src.sheet, st.st_mtime_ns, st.st_size)
    if key not in _LAYOUTS:
        if len(_LAYOUTS) > 64:
            _LAYOUTS.clear()
        _LAYOUTS[key] = read(src.path, src.sheet, label_packs())
    return _LAYOUTS[key]


def read(path: Path, sheet: str, packs: PackSet) -> Layout:
    wb = load_workbook(path)
    try:
        return analyse(wb[sheet], packs)
    finally:
        wb.close()


def analyse(ws, packs: PackSet) -> Layout:
    # the grid: value of each filled cell; a merged range counts as its top-left cell
    covered = set()
    for rng in ws.merged_cells.ranges:
        c1, r1, c2, r2 = rng.bounds
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if (r, c) != (r1, c1):
                    covered.add((r, c))
    # cells in hidden rows and columns are not read: the writer empties them
    hidden_rows = {r for r, d in ws.row_dimensions.items() if d.hidden}
    hidden_cols = {k for k, d in ws.column_dimensions.items() if d.hidden}
    grid: dict[tuple[int, int], object] = {}
    for row in ws.iter_rows():
        for cell in row:
            v = cell.value
            if v is None or (isinstance(v, str) and v.strip() == "") or (cell.row, cell.column) in covered \
                    or cell.row in hidden_rows or cell.column_letter in hidden_cols:
                continue
            grid[(cell.row, cell.column)] = v
    used: set[tuple[int, int]] = set()
    items: list[Item] = []
    labels: list[str] = []
    formulas = [f"{get_column_letter(c)}{r}" for (r, c), v in grid.items() if is_formula(v)]
    used.update((r, c) for (r, c), v in grid.items() if is_formula(v))
    names: dict[str, int] = {}

    def uniq(name: str) -> str:
        names[name] = names.get(name, 0) + 1
        return name if names[name] == 1 else f"{name}#{names[name]}"

    def addr(r, c):
        return f"{get_column_letter(c)}{r}"

    def kind_of(v) -> str:
        if isinstance(v, (datetime, date)):
            return "date"
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return "number"
        return "text"

    # 1. detail tables: a row of >= 3 words (no numbers) followed by >= 2 rows filling the same columns
    rows = sorted({r for r, _ in grid})
    n_detail = 0
    for r in rows:
        head = {c: v for (rr, c), v in grid.items() if rr == r and (rr, c) not in used}
        if len(head) < 3 or not all(isinstance(v, str) and not is_formula(v) and len(v) <= 20 and
                                    not re.search(r"\d{2,}", v) and not SUFFIX.match(v.strip()) for v in head.values()):
            continue
        if sum(_known_label(v, packs) for v in head.values()) < max(2, len(head) / 2):
            continue
        body = []
        rr = r + 1
        while True:
            cells = {c: grid.get((rr, c)) for c in head if (rr, c) in grid}
            stray = [c for (r2, c) in grid if r2 == rr and c not in head and (r2, c) not in used]
            if len(cells) < max(2, len(head) // 2) or stray:
                break
            body.append(rr)
            rr += 1
        if len(body) < MIN_DETAIL_ROWS:
            continue
        n_detail += 1
        tag = "明細" if n_detail == 1 else f"明細{n_detail}"
        for c, h in sorted(head.items()):
            labels.append(addr(r, c))
            used.add((r, c))
            cells = [(rr, c) for rr in body if (rr, c) in grid and not is_formula(grid[(rr, c)])]
            nform = sum(1 for rr in body if is_formula(grid.get((rr, c))))
            if cells:
                items.append(Item(uniq(f"{tag}:{_plain(h)}"), "detail", [addr(*x) for x in cells],
                                  [_text(grid[x]) for x in cells], [kind_of(grid[x]) for x in cells],
                                  hint=str(h), formulas=nform))
            used.update(cells)
            used.update((rr, c) for rr in body if (rr, c) in grid)

    # 2. label and value: a short label the packs know (or a form word) with a value to its right or below
    def value_near(r, c):
        for dc in (1, 2, 3):                  # the first filled cell to the right
            p = (r, c + dc)
            if p in grid:
                return None if p in used or _known_label(grid[p], packs) else p
        p = (r + 1, c)                        # or the cell below
        if p in grid and p not in used and not _known_label(grid[p], packs):
            return p
        return None

    for (r, c), v in sorted(grid.items()):
        if (r, c) in used or not isinstance(v, str) or is_formula(v):
            continue
        lab = _plain(v)
        if not (1 <= len(lab) <= 10) or not _known_label(v, packs):
            continue
        p = value_near(r, c)
        if p is None:
            continue
        if is_formula(grid[p]):
            labels.append(addr(r, c)); used.add((r, c))
            continue
        labels.append(addr(r, c)); used.add((r, c)); used.add(p)
        items.append(Item(uniq(lab), "field", [addr(*p)], [_text(grid[p])], [kind_of(grid[p])], hint=lab))

    # 3. the other cells
    for (r, c), v in sorted(grid.items()):
        if (r, c) in used:
            continue
        used.add((r, c))
        a = addr(r, c)
        t = _text(v)
        if kind_of(v) != "text":
            items.append(Item(f"@{a}", "cell", [a], [t], [kind_of(v)]))
            continue
        if is_form_word(t):
            labels.append(a)
            continue
        m = INCELL.match(t.strip())
        if m and _known_label(m.group("label"), packs):
            pre = t[:m.start("value")]
            items.append(Item(uniq(_plain(m.group("label"))), "incell", [a], [m.group("value")], ["text"],
                              prefix=pre, hint=m.group("label")))
            continue
        m = SUFFIX.match(t.strip())
        if m:
            items.append(Item(f"@{a}", "suffix", [a], [m.group("body").strip()], ["text"],
                              suffix=t.strip()[m.end("body"):], hint="会社名" if m.group("suffix") == "御中" else "氏名"))
            continue
        items.append(Item(f"@{a}", "cell", [a], [t], ["text"], hint=""))
    return Layout(items, labels, formulas)


def _known_label(v, packs: PackSet) -> bool:
    if not isinstance(v, str):
        return False
    s = _plain(v)
    return 1 <= len(s) <= 10 and not re.search(r"\d{2,}", s) and (bool(packs.column_kinds(s)) or is_form_word(s)) \
        and not SUFFIX.match(v.strip())


# ---- writing ------------------------------------------------------------------------------------

def _typed(text: str, kind: str):
    """Back to a cell value of the original type when the converted text allows it."""
    if text == "":
        return None
    if kind == "number":
        try:
            f = float(text.replace(",", ""))
            return int(f) if f.is_integer() and "." not in text else f
        except ValueError:
            return text
    if kind == "date":
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                pass
    return text


def write(path: Path, dst: Path, converted: dict[str, tuple[Layout, pl.DataFrame]],
          tables: dict[str, pl.DataFrame], removed_names: list[str] | None = None) -> list[str]:
    """Write the workbook with its form sheets converted in place (layout, styles and formulas kept) and its
    table sheets filled with converted values; remove what is outside the values. Returns what was removed."""
    wb = load_workbook(path)
    removed: list[str] = []
    kept_sheets = set(converted) | set(tables)
    for ws in list(wb.worksheets):
        if ws.title not in kept_sheets:
            removed.append(f"シート「{ws.title}」" + ("（隠しシート）" if ws.sheet_state != "visible" else "（変換の対象外）"))
            wb.remove(ws)
    gone = {t.split("「")[1].split("」")[0] for t in removed}
    for ws in wb.worksheets:
        if ws._images:
            removed.append(f"{ws.title}: 画像 {len(ws._images)} 個"); ws._images = []
        if ws._charts:
            removed.append(f"{ws.title}: グラフ {len(ws._charts)} 個"); ws._charts = []
        if getattr(ws, "_pivots", None):
            removed.append(f"{ws.title}: ピボットテーブル"); ws._pivots = []
        n_comments = 0
        hidden_rows = {r for r, d in ws.row_dimensions.items() if d.hidden}
        hidden_cols = {k for k, d in ws.column_dimensions.items() if d.hidden}
        cleared = 0
        for row in ws.iter_rows():
            for cell in row:
                if cell.comment is not None:
                    cell.comment = None; n_comments += 1
                if cell.hyperlink is not None:
                    cell.hyperlink = None
                if cell.value is not None and (cell.row in hidden_rows or cell.column_letter in hidden_cols):
                    cell.value = None; cleared += 1
                elif is_formula(cell.value) and (re.search(r"\[\d+\]|\.xls", cell.value) or
                                                 any(f"{g}!" in cell.value or f"'{g}'!" in cell.value for g in gone)):
                    cell.value = None; cleared += 1     # refers to another file or a removed sheet
        if n_comments:
            removed.append(f"{ws.title}: コメント {n_comments} 個")
        if cleared:
            removed.append(f"{ws.title}: 隠れた行・列や、消したシート・別ファイルを参照するセル {cleared} 個を空に")
        for hf in (ws.oddHeader, ws.oddFooter, ws.evenHeader, ws.evenFooter, ws.firstHeader, ws.firstFooter):
            for part in (hf.left, hf.center, hf.right):
                if part.text:
                    part.text = None
                    if "ヘッダー・フッター" not in " ".join(removed[-1:]):
                        removed.append(f"{ws.title}: ヘッダー・フッター")
        ws.data_validations.dataValidation = []
        ws.conditional_formatting = type(ws.conditional_formatting)()
        if ws.title in converted:
            layout, df = converted[ws.title]
            for it in layout.items:
                col = df[it.name].to_list() if it.name in df.columns else [None] * len(it.cells)
                for a, t, kind in zip(it.cells, col, it.types or ["text"] * len(it.cells)):
                    v = _typed("" if t is None else str(t), kind)
                    if isinstance(v, str) and (it.prefix or it.suffix):
                        v = f"{it.prefix}{v}{it.suffix}"
                    ws[a].value = v
        elif ws.title in tables:
            df = tables[ws.title]
            ws.delete_rows(2, ws.max_row)
            for row in df.iter_rows():
                ws.append([_typed(v or "", "number" if _is_num(v) else "text") for v in row])
    if len(wb.defined_names):
        removed.append(f"名前の定義 {len(wb.defined_names)} 個")
        for n in list(wb.defined_names):
            del wb.defined_names[n]
    if getattr(wb, "_external_links", None):
        removed.append(f"別ファイルへのつながり {len(wb._external_links)} 個"); wb._external_links = []
    p = wb.properties
    if any([p.creator, p.lastModifiedBy, p.title, p.subject, p.description, p.keywords, p.category]):
        removed.append("文書のプロパティ（作成者・最終更新者など）")
    wb.properties = DocumentProperties(creator="furoshiki")
    if getattr(wb, "custom_doc_props", None) is not None and len(wb.custom_doc_props.props):
        removed.append("ユーザー設定のプロパティ")
        wb.custom_doc_props.props = []
    wb.active = 0
    wb.save(dst)
    return removed


def _is_num(v) -> bool:
    try:
        float(str(v).replace(",", ""))
        return True
    except (TypeError, ValueError):
        return False
