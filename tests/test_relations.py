import polars as pl

from furoshiki import relations


def test_finds_product_rounding_and_difference_with_rightmost_target():
    qty = [1, 2, 5, 10, 20, 7, 3, 9]
    price = [100, 250, 80, 1200, 35, 410, 999, 15]
    cost = [61.5, 180.3, 40.7, 801.1, 20.5, 300.9, 512.5, 9.1]
    amount = [q * p for q, p in zip(qty, price)]
    cost_amount = [int(q * c + 0.5 + 1e-9) for q, c in zip(qty, cost)]
    profit = [a - c for a, c in zip(amount, cost_amount)]
    df = pl.DataFrame({"数量": qty, "単価": price, "金額": amount, "原価単価": cost, "原価金額": cost_amount, "粗利": profit},
                      schema={k: pl.Float64 for k in ["数量", "単価", "金額", "原価単価", "原価金額", "粗利"]})
    rels = {r.target: r.formula for r in relations.find(df, df.columns, {"原価単価": 1})}
    assert rels == {"金額": "数量 * 単価", "原価金額": "round(数量 * 原価単価)", "粗利": "金額 - 原価金額"}


def test_parse_and_order():
    rs = [relations.Relation.parse("粗利", "金額 - 原価金額"), relations.Relation.parse("金額", "数量 * 単価"),
          relations.Relation.parse("税込", "floor(金額 * 1.1)")]
    order = [r.target for r in relations.order_for_compute(rs)]
    assert order.index("金額") < order.index("粗利") and order.index("金額") < order.index("税込")
    assert rs[2].op == "k" and rs[2].rounding == "floor"


def test_cycle_is_an_error():
    import pytest
    with pytest.raises(ValueError, match="循環"):
        relations.order_for_compute([relations.Relation.parse("a", "b + c"), relations.Relation.parse("b", "a - c")])
