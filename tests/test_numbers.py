import numpy as np
import polars as pl

from furoshiki import numbers


def rand_of(seed):
    import hashlib
    return lambda *a: int.from_bytes(hashlib.sha256(("|".join(map(str, (seed,) + a))).encode()).digest()[:8], "big") / 2**64


def test_replace_is_keyed_per_value_and_keeps_zero_sign_and_units():
    r = rand_of("k")
    lo, hi = numbers.replace_range([1, 2, 5, 10, 500], r, 0)
    assert lo >= 1 and hi >= lo * 10
    a = numbers.replace_value(1150, lo, hi, 0, r)
    assert a == numbers.replace_value(1150, lo, hi, 0, r)           # same value, same result
    assert numbers.replace_value(0, lo, hi, 0, r) == 0
    assert numbers.replace_value(-1150, lo, hi, 0, r) == -a
    assert numbers.replace_value(1, lo, hi, 0, r) >= 1              # integers never become 0
    assert numbers.replace_value(1150, lo, hi, 0, rand_of("other")) != a


def test_no_single_factor():
    r = rand_of("k")
    lo, hi = numbers.replace_range([100, 200, 300, 400], r, 0)
    ratios = {round(numbers.replace_value(x, lo, hi, 0, r) / x, 3) for x in (100, 200, 300, 400)}
    assert len(ratios) == 4


def test_choose_salt_breaks_order_of_few_values():
    r = rand_of("k")
    vals = [1, 2, 5, 10, 20, 50, 100, 200, 500] * 30
    lo, hi = numbers.replace_range(vals, r, 0)
    salt, rho = numbers.choose_salt(vals, lo, hi, 0, r)
    new = [numbers.replace_value(v, lo, hi, 0, r, salt) for v in vals]
    assert round(abs(numbers.rank_corr(vals, new)), 3) == rho < 0.3


def test_monotone_keeps_order_and_pass_fail_but_changes_values():
    m = numbers.Monotone.build(39.95, 40.05, rand_of("外径"))
    x = np.array([39.90, 39.95, 39.999, 40.0, 40.05, 40.051, 41.0, 30.0])
    y = m(x)
    assert np.all(np.diff(y[np.argsort(x)]) > 0)
    dec = m.decimals(3)
    yr = np.round(y, dec)
    lo, hi = yr[1], yr[4]
    assert [(lo <= v <= hi) for v in yr] == [(39.95 <= v <= 40.05) for v in x]
    assert not np.allclose(y, x)


def test_date_shift_keeps_weekday_and_format():
    days = numbers.date_offset_days(rand_of("d"))
    assert days % 7 == 0 and days != 0
    df = pl.DataFrame({"d": ["2026/06/08", "", "2026/12/31"]})
    out = df.select(numbers.date_expr("d", "%Y/%m/%d", days))["d"].to_list()
    assert out[1] == "" and out[0] != "2026/06/08" and len(out[0]) == 10 and out[0][4] == "/"


def test_number_format():
    f = numbers.NumFormat.detect(["¥1,200", "¥980", "¥12.5"])
    assert (f.prefix, f.decimals) == ("¥", 1)
    df = pl.DataFrame({"x": [1234.56, None]})
    assert df.select(numbers.NumFormat(1, "¥").expr(pl.col("x")).alias("x"))["x"].to_list() == ["¥1234.6", ""]
