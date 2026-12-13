"""Reading and writing tables: CSV / TSV (any size, streamed) and xlsx sheets whose first row is a header.

Every value is read as text, so nothing is changed by accident (leading zeros, '1,200', dates stay as written).
A CSV not in UTF-8 is first copied to UTF-8 in the work folder, piece by piece, so Polars can stream it;
the result is written back in the original encoding.
"""
from __future__ import annotations

import codecs
import csv
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

import polars as pl
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell

CHUNK = 1 << 20
TEXT_EXT = {".csv", ".tsv", ".txt"}
XLSX_EXT = {".xlsx", ".xlsm"}


@dataclass
class Source:
    """One table: a CSV file, or one sheet of an xlsx file."""
    path: Path
    format: str                  # "csv" | "xlsx" (a table sheet) | "form" (a sheet laid out for people, forms.py)
    encoding: str = "utf-8"      # csv: utf-8 | utf-8-sig | cp932
    delimiter: str = ","
    sheet: str | None = None
    # xlsx: per column, how the cells were typed ("number" | "date" | "text") and their number format
    cell_types: dict[str, str] = field(default_factory=dict)
    number_formats: dict[str, str] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{self.path.name}#{self.sheet}" if self.sheet else self.path.name


def detect_encoding(path: Path) -> str:
    with open(path, "rb") as f:
        head = f.read(CHUNK)
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    dec = codecs.getincrementaldecoder("utf-8")()
    try:
        dec.decode(head, final=False)   # a cut multibyte char at the end is fine
        return "utf-8"
    except UnicodeDecodeError:
        return "cp932"


def detect_delimiter(path: Path, encoding: str) -> str:
    if path.suffix.lower() == ".tsv":
        return "\t"
    with open(path, encoding=encoding, errors="replace", newline="") as f:
        sample = f.read(64 * 1024)
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
    except csv.Error:
        return ","


def sources(path: Path) -> list[Source]:
    """The tables in a file (one for CSV, one per sheet for xlsx)."""
    ext = path.suffix.lower()
    if ext in TEXT_EXT:
        enc = detect_encoding(path)
        return [Source(path, "csv", enc, detect_delimiter(path, enc))]
    if ext in XLSX_EXT:
        from .forms import is_form_sheet
        wb = load_workbook(path, read_only=True)
        try:
            return [Source(path, "form" if is_form_sheet(ws) else "xlsx", sheet=ws.title)
                    for ws in wb.worksheets if ws.sheet_state == "visible"]
        finally:
            wb.close()
    raise ValueError(f"{path.name}: この形式はまだ読めません（CSV・TSV・xlsx）")


def hidden_sheets(path: Path) -> list[str]:
    if path.suffix.lower() not in XLSX_EXT:
        return []
    wb = load_workbook(path, read_only=True)
    try:
        return [ws.title for ws in wb.worksheets if ws.sheet_state != "visible"]
    finally:
        wb.close()


def utf8_copy(src: Source, work: Path) -> Path:
    """A plain UTF-8 copy of a CSV for Polars (the file itself if it already is plain UTF-8)."""
    if src.encoding == "utf-8":
        return src.path
    work.mkdir(parents=True, exist_ok=True)
    dst = work / f"{src.path.name}.utf8"
    with open(src.path, encoding=src.encoding, newline="") as fi, open(dst, "w", encoding="utf-8", newline="") as fo:
        shutil.copyfileobj(fi, fo, CHUNK)
    return dst


def scan(src: Source, work: Path) -> pl.LazyFrame:
    """The table as text columns. CSV is lazy (streamed); xlsx is read whole (Excel holds at most ~1M rows)."""
    if src.format == "csv":
        return pl.scan_csv(utf8_copy(src, work), separator=src.delimiter, infer_schema=False,
                           empty_string_is_null=False, truncate_ragged_lines=True)
    if src.format == "form":
        from . import forms
        return forms.layout(src).frame().lazy()
    return read_sheet(src).lazy()


def sample_frame(src: Source, work: Path, n: int = 5000) -> pl.DataFrame:
    """The first n rows, for looking at the structure."""
    return scan(src, work).head(n).collect()


def _cell_text(v) -> tuple[str, str]:
    if v is None:
        return "", ""
    if isinstance(v, bool):
        return str(v).upper(), "text"
    if isinstance(v, (int, float)):
        return (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)), "number"
    if isinstance(v, datetime):
        return (v.strftime("%Y-%m-%d") if v.time() == time(0) else v.strftime("%Y-%m-%d %H:%M:%S")), "date"
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d"), "date"
    return str(v), "text"


_SHEETS: dict[tuple, tuple[pl.DataFrame, dict, dict]] = {}


def read_sheet(src: Source) -> pl.DataFrame:
    """One sheet as text columns. Read once per file version (openpyxl is slow; one run reads a sheet many times)."""
    st = src.path.stat()
    key = (str(src.path), src.sheet, st.st_mtime_ns, st.st_size)
    if key in _SHEETS:
        df, types, fmts = _SHEETS[key]
        src.cell_types.update(types)
        src.number_formats.update(fmts)
        return df
    df = _read_sheet(src)
    if len(_SHEETS) > 8:
        _SHEETS.clear()
    _SHEETS[key] = (df, dict(src.cell_types), dict(src.number_formats))
    return df


def _read_sheet(src: Source) -> pl.DataFrame:
    wb = load_workbook(src.path, read_only=True)
    try:
        ws = wb[src.sheet]
        rows = ws.iter_rows()
        header_cells = next(rows, ())
        header = _unique_names([_cell_text(c.value)[0] for c in header_cells])
        cols: list[list[str]] = [[] for _ in header]
        types: list[dict[str, int]] = [{} for _ in header]
        fmts: list[str] = [""] * len(header)
        for row in rows:
            vals = list(row)[:len(header)]
            if all(c.value is None for c in vals):
                continue
            for i in range(len(header)):
                c = vals[i] if i < len(vals) else None
                text, kind = _cell_text(c.value if c is not None else None)
                cols[i].append(text)
                if kind:
                    types[i][kind] = types[i].get(kind, 0) + 1
                    if kind in ("number", "date") and not fmts[i] and getattr(c, "number_format", None):
                        fmts[i] = c.number_format
        for h, t, f in zip(header, types, fmts):
            src.cell_types[h] = max(t, key=t.get) if t else "text"
            if f and f != "General":
                src.number_formats[h] = f
        return pl.DataFrame({h: pl.Series(h, c, dtype=pl.String) for h, c in zip(header, cols)})
    finally:
        wb.close()


def _unique_names(names: list[str]) -> list[str]:
    out, seen = [], {}
    for i, n in enumerate(names):
        n = n.strip() or f"列{i + 1}"
        if n in seen:
            seen[n] += 1
            n = f"{n}_{seen[n]}"
        else:
            seen[n] = 1
        out.append(n)
    return out


def write(src: Source, lf: pl.LazyFrame, dst: Path, work: Path) -> None:
    """Write the converted table in the same format (and encoding) as the source."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.format == "csv":
        tmp = work / f"{dst.name}.utf8.out"
        lf.sink_csv(tmp, separator=src.delimiter)
        if src.encoding == "utf-8":
            tmp.replace(dst)
            return
        with open(tmp, encoding="utf-8", newline="") as fi, open(dst, "w", encoding=src.encoding, errors="replace", newline="") as fo:
            shutil.copyfileobj(fi, fo, CHUNK)
        tmp.unlink()
        return
    write_sheets([(src, lf.collect())], dst)


def write_sheets(parts: list[tuple[Source, pl.DataFrame]], dst: Path) -> None:
    """A new xlsx holding only the converted values (no comments, images, properties or hidden sheets)."""
    wb = Workbook(write_only=True)
    wb.properties.creator = "furoshiki"
    for src, df in parts:
        ws = wb.create_sheet(src.sheet or "Sheet1")
        ws.append(df.columns)
        conv = [_to_cell(src.cell_types.get(c, "text")) for c in df.columns]
        fmts = [src.number_formats.get(c) or ("yyyy/mm/dd" if src.cell_types.get(c) == "date" else None) for c in df.columns]
        for row in df.iter_rows():
            out = []
            for f, fmt, v in zip(conv, fmts, row):
                v = f(v)
                if fmt and v is not None and not isinstance(v, str):
                    cell = WriteOnlyCell(ws, value=v)
                    cell.number_format = fmt
                    v = cell
                out.append(v)
            ws.append(out)
    dst.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dst)


def _to_cell(kind: str):
    def number(v):
        if v in (None, ""):
            return None
        try:
            x = float(v.replace(",", ""))
            return int(x) if x.is_integer() and "." not in v else x
        except ValueError:
            return v

    def when(v):
        if v in (None, ""):
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(v, fmt)
            except ValueError:
                pass
        return v

    return number if kind == "number" else when if kind == "date" else (lambda v: v if v != "" else None)
