# tests/test_research_gates.py
"""门槛四态判定。**只有 FAIL 排除出排名**（PARTIAL/UNAVAILABLE 仍进排名但标注）。"""
from research.gates import GATE_IDS, evaluate_gates


def _ctx(**kw):
    base = {
        "fundamental_strategy": False,
        "data_quality_ok": True,
        "oos_excess": 0.02,
        "oos_threshold": 0.0,
        "worst_year_excess": 0.01,
        "excess_without_top1": 0.005,
        "param_robust": True,
        "turnover": 0.2,
        "turnover_limit": 0.5,
        "capacity": None,
        "anomaly": False,
    }
    base.update(kw)
    return base


def test_gate_ids_are_six():
    assert len(GATE_IDS) == 6


def test_eligible_when_no_fail():
    """行业分层与容量不可得 ⇒ 门槛 3/5 是 PARTIAL，但仍应进排名。"""
    res = evaluate_gates(_ctx())
    assert res.eligible is True
    assert not any(g.result == "FAIL" for g in res)
    for gid in ("data_quality", "oos_economic", "param_robustness",
                "no_unexplained_anomaly"):
        assert res.by_id(gid).result == "PASS"
    assert res.by_id("no_single_dependency").result == "PARTIAL"
    assert res.by_id("capacity_turnover").result == "PARTIAL"


def test_fail_disqualifies():
    res = evaluate_gates(_ctx(oos_excess=-0.01))
    assert res.eligible is False
    assert res.by_id("oos_economic").result == "FAIL"


def test_partial_does_not_disqualify():
    """行业不可得 ⇒ 门槛 3 是 PARTIAL —— 但**不能**把策略踢出排名。"""
    res = evaluate_gates(_ctx(capacity=None))
    assert res.by_id("capacity_turnover").result == "PARTIAL"
    assert res.eligible is True


def test_fundamental_strategy_gets_partial_data_quality():
    res = evaluate_gates(_ctx(fundamental_strategy=True))
    g = res.by_id("data_quality")
    assert g.result == "PARTIAL"
    assert g.reason and g.needs
    assert res.eligible is True


def test_unavailable_subitem_yields_partial():
    res = evaluate_gates(_ctx(capacity=None))
    g = res.by_id("capacity_turnover")
    assert g.unavailable_sub == ["容量"]


def test_every_gate_has_id_and_result():
    res = evaluate_gates(_ctx())
    assert {g.id for g in res} == set(GATE_IDS)
    for g in res:
        assert g.result in ("PASS", "FAIL", "PARTIAL", "UNAVAILABLE")


def test_partial_and_unavailable_carry_reason():
    res = evaluate_gates(_ctx(fundamental_strategy=True, capacity=None))
    for g in res:
        if g.result in ("PARTIAL", "UNAVAILABLE"):
            assert g.reason, f"{g.id} 缺 reason"
            assert g.needs, f"{g.id} 缺 needs"
