"""常量（死）因子检测 —— 不硬编码因子名单，用策略自己的 getter 取值。"""
from dataclasses import dataclass

from research.factors import dead_factors, dead_weight_share


@dataclass
class _Factor:
    name: str
    weight: float
    get_value: object


class _Stock:
    def __init__(self, pe, roe):
        self.pe = pe
        self.roe = roe


def test_constant_factor_is_detected():
    factors = [_Factor("pe_rank", 0.5, lambda s: s.pe)]
    stocks = [_Stock(5.0, 1.0), _Stock(5.0, 2.0)]
    dead = dead_factors(factors, stocks)
    assert [d.factor for d in dead] == ["pe_rank"]
    assert dead[0].weight == 0.5
    assert dead[0].value == 5.0
    assert dead[0].n == 2


def test_varying_factor_is_not_dead():
    factors = [_Factor("pe_rank", 0.5, lambda s: s.pe)]
    stocks = [_Stock(5.0, 1.0), _Stock(7.0, 2.0)]
    assert dead_factors(factors, stocks) == []


def test_weight_share_counts_only_dead():
    factors = [_Factor("a", 0.25, lambda s: s.pe),
               _Factor("b", 0.75, lambda s: s.roe)]
    stocks = [_Stock(5.0, 1.0), _Stock(5.0, 2.0)]
    res = dead_weight_share(factors, stocks)
    assert res["dead"] == ["a"]
    assert res["weight_share"] == 0.25
    assert res["note"]
    assert "25%" in res["note"]


def test_no_dead_factor_has_no_note():
    factors = [_Factor("a", 0.25, lambda s: s.pe),
               _Factor("b", 0.75, lambda s: s.roe)]
    stocks = [_Stock(5.0, 1.0), _Stock(7.0, 2.0)]
    res = dead_weight_share(factors, stocks)
    assert res == {"dead": [], "weight_share": 0.0, "note": None}


def test_empty_stock_pool_yields_nothing():
    factors = [_Factor("a", 0.5, lambda s: s.pe)]
    assert dead_factors(factors, []) == []
    assert dead_weight_share(factors, [])["weight_share"] == 0.0
    assert dead_weight_share(factors, [])["note"] is None


def test_single_stock_pool_yields_nothing():
    """一只票的横截面没有「离散度」可言 —— 不能判死。"""
    factors = [_Factor("a", 0.5, lambda s: s.pe)]
    assert dead_factors(factors, [_Stock(5.0, 1.0)]) == []


def test_getter_failure_is_skipped_not_dead():
    """取值抛异常 ⇒ 跳过这个因子，不能因为异常就当成常量。"""
    def boom(_stock):
        raise AttributeError("缺少字段")

    factors = [_Factor("bad", 0.5, boom),
               _Factor("ok", 0.5, lambda s: s.pe)]
    stocks = [_Stock(5.0, 1.0), _Stock(7.0, 2.0)]
    assert dead_factors(factors, stocks) == []
