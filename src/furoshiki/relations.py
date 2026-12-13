"""Finding calculation relations between number columns (design.md 8-3), and computing them again.

Tried on sample rows, for every combination of number columns:
  c = a * b      c = a + b      c = a - b      c = a * k (k a constant, e.g. tax)
each with a rounding: none, round half up, round down, round up (to c's decimals).
A relation is kept when it holds on at least 98% of the rows where all its columns have a number.
The target is the rightmost of its columns (金額 = 数量 × 単価; 粗利 = 金額 − 原価金額), each column is the
target of at most one relation, and no cycles are made. A person confirms them in the policy screen.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

import numpy as np
import polars as pl

MIN_SHARE = 0.98
MIN_ROWS = 5
ROUNDINGS = ("none", "round", "floor", "ceil")


@dataclass
class Relation:
    target: str
    op: str                 # "*", "+", "-", "k"
    a: str
    b: str | None = None
    k: float | None = None
    rounding: str = "none"
    share: float = 1.0

    @property
    def formula(self) -> str:
        if self.op == "k":
            body = f"{self.a} * {self.k:g}"
        else:
            body = f"{self.a} {self.op} {self.b}"
        return body if self.rounding == "none" else f"{self.rounding}({body})"

    @property
    def inputs(self) -> list[str]:
        return [self.a] + ([self.b] if self.b else [])

    def to_dict(self) -> dict:
        return {"target": self.target, "formula": self.formula, "share": round(self.share, 4)}

    @classmethod
    def parse(cls, target: str, formula: str) -> "Relation":
        f = formula.strip()
        rounding = "none"
        m = re.fullmatch(r"(round|floor|ceil)\((.*)\)", f)
        if m:
            rounding, f = m.group(1), m.group(2).strip()
        m = re.fullmatch(r"(.+?) \* (-?[\d.]+(?:e-?\d+)?)", f)
        if m:
            return cls(target, "k", m.group(1).strip(), k=float(m.group(2)), rounding=rounding)
        m = re.fullmatch(r"(.+?) ([*+-]) (.+)", f)
        if not m:
            raise ValueError(f"式が読めません: {target} = {formula}（例: 数量 * 単価、round(数量 * 原価単価)）")
        return cls(target, m.group(2), m.group(1).strip(), m.group(3).strip(), rounding=rounding)

    def expr(self, decimals: int, col=pl.col) -> pl.Expr:
        """The target computed from the inputs; `col` maps a column name to the expression holding its number."""
        a = col(self.a)
        if self.op == "k":
            v = a * self.k
        elif self.op == "*":
            v = a * col(self.b)
        elif self.op == "+":
            v = a + col(self.b)
        else:
            v = a - col(self.b)
        return apply_rounding(v, self.rounding, decimals)


def apply_rounding(v, rounding: str, decimals: int):
    """Works on numpy arrays and Polars expressions alike."""
    s = 10.0 ** decimals
    if rounding == "round":   # half up (away from zero), as Excel's ROUND
        return ((v * s).abs() + 0.5 + 1e-9).floor() * (v * s).sign() / s if isinstance(v, pl.Expr) else \
            np.floor(np.abs(v * s) + 0.5 + 1e-9) * np.sign(v * s) / s
    if rounding == "floor":
        return (v * s + 1e-9).floor() / s if isinstance(v, pl.Expr) else np.floor(v * s + 1e-9) / s
    if rounding == "ceil":
        return (v * s - 1e-9).ceil() / s if isinstance(v, pl.Expr) else np.ceil(v * s - 1e-9) / s
    return v


def _holds(pred: np.ndarray, c: np.ndarray, decimals: int, scale: float) -> tuple[str, float]:
    ok = ~np.isnan(pred) & ~np.isnan(c)
    if ok.sum() < MIN_ROWS:
        return "none", 0.0
    p, t = pred[ok], c[ok]
    tol = 0.5 * 10.0 ** -max(decimals, 0) * 1e-3 + 1e-9 * np.maximum(np.abs(t), 1)
    best = ("none", 0.0)
    for r in ROUNDINGS:
        share = float(np.mean(np.abs(apply_rounding(p, r, decimals) - t) <= tol))
        if share > best[1] + 1e-12:
            best = (r, share)
    return best


def find(df: pl.DataFrame, columns: list[str], decimals: dict[str, int]) -> list[Relation]:
    """Relations among the given number columns of df (already Float64)."""
    cols = [c for c in columns if df[c].drop_nulls().n_unique() >= 3]
    arr = {c: df[c].to_numpy().astype(float) for c in cols}
    order = {c: i for i, c in enumerate(columns)}
    cands: list[Relation] = []
    for a, b, c in itertools.permutations(cols, 3):
        if order[c] < max(order[a], order[b]) or order[a] > order[b]:
            continue   # target is the rightmost; a before b to avoid the same relation twice
        for op, pred in (("*", arr[a] * arr[b]), ("+", arr[a] + arr[b]), ("-", arr[a] - arr[b])):
            r, share = _holds(pred, arr[c], decimals.get(c, 0), 1)
            if share >= MIN_SHARE:
                cands.append(Relation(c, op, a, b, rounding=r, share=share))
        r, share = _holds(arr[b] - arr[a], arr[c], decimals.get(c, 0), 1)   # c = b - a
        if share >= MIN_SHARE:
            cands.append(Relation(c, "-", b, a, rounding=r, share=share))
    for a, c in itertools.permutations(cols, 2):
        if order[c] < order[a]:
            continue
        x, y = arr[a], arr[c]
        ok = ~np.isnan(x) & ~np.isnan(y) & (x != 0)
        if ok.sum() < MIN_ROWS:
            continue
        k = float(np.median(y[ok] / x[ok]))
        if abs(k - 1) < 1e-9 or k == 0:
            continue
        k = float(f"{k:.6g}")
        r, share = _holds(x * k, y, decimals.get(c, 0), 1)
        if share >= MIN_SHARE:
            cands.append(Relation(c, "k", a, k=k, rounding=r, share=share))
    # prefer exact, then simple operations, then higher share
    rank = {"*": 0, "-": 1, "+": 2, "k": 3}
    cands.sort(key=lambda r: (-r.share, r.rounding != "none", rank[r.op]))
    chosen: list[Relation] = []
    for r in cands:
        if any(x.target == r.target for x in chosen):
            continue
        if _cycle(chosen + [r]):
            continue
        chosen.append(r)
    return order_for_compute(chosen)


def _cycle(rels: list[Relation]) -> bool:
    try:
        order_for_compute(rels)
        return False
    except ValueError:
        return True


def order_for_compute(rels: list[Relation]) -> list[Relation]:
    """Relations in an order where every input is ready before its target is computed."""
    targets = {r.target: r for r in rels}
    done, out, visiting = set(), [], set()

    def visit(t):
        if t in done:
            return
        if t in visiting:
            raise ValueError(f"式が循環しています: {t}")
        visiting.add(t)
        for i in targets[t].inputs:
            if i in targets:
                visit(i)
        visiting.discard(t)
        done.add(t)
        out.append(targets[t])

    for t in targets:
        visit(t)
    return out
