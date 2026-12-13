"""Numbers and dates: reading them from text, and the keyed transforms of design.md 8.

replace   each value -> another value fixed by the project key and the value (same value, same result),
          drawn on a log scale inside the column's range, itself moved by a keyed factor (x0.1..x10).
          No single factor exists, so knowing a few true values does not reveal the others.
monotone  a keyed, strictly increasing piecewise-linear curve shared by a measurement and its limits:
          pass/fail and order within the item stay; values, spacing and ratios do not.
date      a keyed shift in whole weeks (weekday kept), the same for the project; optionally a keyed
          per-value jitter on top (intervals then change).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
import polars as pl

NUM_RE = re.compile(r"^\s*([¥$€]?)\s*(-?[\d,]*\.?\d+)\s*(円|ドル)?\s*$")
STRIP = r"[,¥$€\s円]|ドル"


def number_expr(col: str) -> pl.Expr:
    """Text column -> Float64 (None when not a number)."""
    return pl.col(col).str.replace_all(STRIP, "").cast(pl.Float64, strict=False)


@dataclass
class NumFormat:
    decimals: int = 0
    prefix: str = ""
    suffix: str = ""

    @classmethod
    def detect(cls, values: list[str]) -> "NumFormat":
        dec, pre, suf = 0, {}, {}
        for v in values:
            m = NUM_RE.match(v or "")
            if not m:
                continue
            p, num, s = m.groups()
            if "." in num:
                dec = max(dec, len(num.split(".")[1]))
            pre[p] = pre.get(p, 0) + 1
            suf[s or ""] = suf.get(s or "", 0) + 1
        return cls(min(dec, 6), max(pre, key=pre.get) if pre else "", max(suf, key=suf.get) if suf else "")

    def expr(self, e: pl.Expr) -> pl.Expr:
        """Float64 -> text in this format (empty for None)."""
        if self.decimals == 0:
            txt = e.round(0).cast(pl.Int64).cast(pl.String)
        else:
            txt = e.round(self.decimals).cast(pl.String)
        if self.prefix or self.suffix:
            txt = pl.concat_str([pl.lit(self.prefix), txt, pl.lit(self.suffix)])
        return txt.fill_null("")


def is_number(v: str) -> bool:
    return bool(NUM_RE.match(v or ""))


# ---- replace -----------------------------------------------------------------------------------
def replace_range(values: list[float], rand, decimals: int = 0) -> tuple[float, float]:
    """The range new values are drawn from: the column's own range, widened, moved by a keyed factor.
    Never below the column's smallest unit (an integer column stays >= 1), and at least x10 wide."""
    pos = [abs(v) for v in values if v is not None and v != 0 and math.isfinite(v)]
    if not pos:
        return 1.0, 100.0
    lo, hi = min(pos), max(pos)
    if hi / lo < 9:
        mid = math.sqrt(lo * hi)
        lo, hi = mid / 3, mid * 3
    factor = 10 ** (rand("range") * 2 - 1)
    lo, hi = lo / 2 * factor, hi * 2 * factor
    unit = 10.0 ** -decimals
    lo = max(lo, unit)
    hi = max(hi, lo * 10)
    return round(lo, 6), round(hi, 6)


def replace_value(x: float, lo: float, hi: float, decimals: int, rand, salt: int = 0) -> float:
    if x == 0 or not math.isfinite(x):
        return x
    u = rand("value", salt, repr(round(abs(x), 9)))
    v = math.exp(math.log(lo) + u * (math.log(hi) - math.log(lo)))
    v = round(v, decimals)
    unit = 10 ** -decimals
    if v < unit:                 # never turn a non-zero value into zero
        v = unit
    return math.copysign(v, x)


def rank_corr(a: list[float], b: list[float]) -> float:
    """Spearman's rank correlation (ties get average ranks)."""
    if len(a) < 3:
        return 0.0
    ra, rb = _ranks(np.asarray(a, float)), _ranks(np.asarray(b, float))
    if ra.std() == 0 or rb.std() == 0:
        return 0.0
    return float(np.corrcoef(ra, rb)[0, 1])


def _ranks(x: np.ndarray) -> np.ndarray:
    order = x.argsort(kind="mergesort")
    ranks = np.empty(len(x))
    ranks[order] = np.arange(len(x), dtype=float)
    _, inv, counts = np.unique(x, return_inverse=True, return_counts=True)
    sums = np.bincount(inv, ranks)
    return sums[inv] / counts[inv]


SALTS = 40


def choose_salt(values: list[float], lo: float, hi: float, decimals: int, rand, limit: float = 0.1) -> tuple[int, float]:
    """With few distinct values, a keyed draw can keep the original order by chance. Try keyed variants
    (salts) and keep the first whose rank correlation with the original rows is small. Stored in the policy,
    so the same value still maps to the same value next month."""
    vals = [v for v in values if v is not None and math.isfinite(v)]
    best = (0, 1.0)
    for salt in range(SALTS):
        new = [replace_value(v, lo, hi, decimals, rand, salt) for v in vals]
        r = abs(rank_corr(vals, new))
        if r < best[1]:
            best = (salt, r)
        if r < limit:
            break
    return best[0], round(best[1], 3)


# ---- monotone ----------------------------------------------------------------------------------
KNOTS = 8


@dataclass
class Monotone:
    xs: np.ndarray
    ys: np.ndarray

    @classmethod
    def build(cls, lo: float, hi: float, rand) -> "Monotone":
        span = (hi - lo) or abs(hi) or 1.0
        xs = np.linspace(lo - span, hi + span, KNOTS + 1)
        g = 10 ** (rand("scale") * 2 - 1)
        slopes = np.array([g * math.exp((rand("slope", i) * 2 - 1) * 1.2) for i in range(KNOTS)])
        y0 = (lo - span) * g + (rand("offset") * 2 - 1) * span * g * 3
        ys = np.concatenate([[y0], y0 + np.cumsum(slopes * np.diff(xs))])
        return cls(xs, ys)

    def decimals(self, decimals_in: int) -> int:
        """Decimals for the output so that values one unit apart stay apart after rounding
        (otherwise a value just over a limit could round onto the limit and pass)."""
        slopes = np.diff(self.ys) / np.diff(self.xs)
        return max(decimals_in, math.ceil(decimals_in - math.log10(slopes.min()))) + 1

    def __call__(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        y = np.interp(x, self.xs, self.ys)
        left, right = x < self.xs[0], x > self.xs[-1]
        s0 = (self.ys[1] - self.ys[0]) / (self.xs[1] - self.xs[0])
        s1 = (self.ys[-1] - self.ys[-2]) / (self.xs[-1] - self.xs[-2])
        y[left] = self.ys[0] + (x[left] - self.xs[0]) * s0
        y[right] = self.ys[-1] + (x[right] - self.xs[-1]) * s1
        return y


# ---- dates -------------------------------------------------------------------------------------
DATE_FORMATS = ["%Y/%m/%d", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S", "%Y年%m月%d日", "%Y%m%d"]
_DATE_RES = {
    "%Y/%m/%d": r"\d{4}/\d{1,2}/\d{1,2}", "%Y-%m-%d": r"\d{4}-\d{1,2}-\d{1,2}",
    "%Y/%m/%d %H:%M": r"\d{4}/\d{1,2}/\d{1,2} \d{1,2}:\d{2}", "%Y-%m-%d %H:%M": r"\d{4}-\d{1,2}-\d{1,2} \d{1,2}:\d{2}",
    "%Y/%m/%d %H:%M:%S": r"\d{4}/\d{1,2}/\d{1,2} \d{1,2}:\d{2}:\d{2}", "%Y-%m-%d %H:%M:%S": r"\d{4}-\d{1,2}-\d{1,2} \d{1,2}:\d{2}:\d{2}",
    "%Y-%m-%dT%H:%M:%S": r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", "%Y年%m月%d日": r"\d{4}年\d{1,2}月\d{1,2}日",
    "%Y%m%d": r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])",
}
_DATE_RES = {k: re.compile(rf"^\s*{v}\s*$") for k, v in _DATE_RES.items()}


def date_format(values: list[str]) -> tuple[str | None, float]:
    """The most common date format among the values, and the share of values it reads."""
    vals = [v for v in values if v and v.strip()]
    if not vals:
        return None, 0.0
    best, share = None, 0.0
    for fmt, rx in _DATE_RES.items():
        s = sum(bool(rx.match(v)) for v in vals) / len(vals)
        if s > share:
            best, share = fmt, s
    return best, share


def date_offset_days(rand) -> int:
    """A keyed shift of 4..104 weeks, forward or back (never zero; weekday kept)."""
    weeks = 4 + int(rand("weeks") * 100)
    return weeks * 7 * (1 if rand("sign") < 0.5 else -1)


def date_expr(col: str, fmt: str, days: int, jitter: pl.Expr | None = None) -> pl.Expr:
    has_time = "%H" in fmt
    parsed = pl.col(col).str.strip_chars().str.strptime(pl.Datetime if has_time else pl.Date, fmt, strict=False)
    shifted = parsed + pl.duration(days=days)
    if jitter is not None:
        shifted = shifted + pl.duration(days=jitter)
    out = shifted.dt.strftime(fmt)
    # values that are not dates in this format: emptied rather than left as they were
    return pl.when(pl.col(col).str.strip_chars() == "").then(pl.lit("")).otherwise(out.fill_null("")).alias(col)
