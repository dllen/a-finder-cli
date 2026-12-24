# tests/test_research_gates.py
"""门槛四态判定。**只有 FAIL 排除出排名**（PARTIAL/UNAVAILABLE 仍进排名但标注）。"""
import pytest

from research.gates import GATE_IDS, GateReport, GateResult, evaluate_gates


def _gate(report, gid):
    """按 id 取门槛（2026-12-24 删了 GateReport.by_id —— 只有测试在用）。"""
    return next(g for g in report.gates if g.id == gid)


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
        assert _gate(res, gid).result == "PASS"
    assert _gate(res, "no_single_dependency").result == "PARTIAL"
    assert _gate(res, "capacity_turnover").result == "PARTIAL"


def test_fail_disqualifies():
    res = evaluate_gates(_ctx(oos_excess=-0.01))
    assert res.eligible is False
    assert _gate(res, "oos_economic").result == "FAIL"


def test_partial_does_not_disqualify():
    """行业不可得 ⇒ 门槛 3 是 PARTIAL —— 但**不能**把策略踢出排名。"""
    res = evaluate_gates(_ctx(capacity=None))
    assert _gate(res, "capacity_turnover").result == "PARTIAL"
    assert res.eligible is True


def test_fundamental_strategy_gets_partial_data_quality():
    res = evaluate_gates(_ctx(fundamental_strategy=True))
    g = _gate(res, "data_quality")
    assert g.result == "PARTIAL"
    assert g.reason and g.needs
    assert res.eligible is True


def test_unavailable_subitem_yields_partial():
    res = evaluate_gates(_ctx(capacity=None))
    g = _gate(res, "capacity_turnover")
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


@pytest.mark.parametrize(
    "kwargs, gate_id",
    [
        ({"data_quality_ok": None}, "data_quality"),
        ({"fundamental_strategy": None}, "data_quality"),
        ({"oos_excess": None}, "oos_economic"),
        ({"oos_threshold": None}, "oos_economic"),
        ({"worst_year_excess": None}, "no_single_dependency"),
        ({"excess_without_top1": None}, "no_single_dependency"),
        ({"param_robust": None}, "param_robustness"),
        ({"turnover": None}, "capacity_turnover"),
        ({"turnover_limit": None}, "capacity_turnover"),
        ({"anomaly": None}, "no_unexplained_anomaly"),
    ],
)
def test_unavailable_gate_does_not_disqualify(kwargs, gate_id):
    res = evaluate_gates(_ctx(**kwargs))
    g = _gate(res, gate_id)
    assert g.result == "UNAVAILABLE"
    assert g.reason and g.needs
    assert res.eligible is True


@pytest.mark.parametrize(
    "kwargs, gate_id",
    [
        ({"data_quality_ok": False}, "data_quality"),
        ({"worst_year_excess": 0.0}, "no_single_dependency"),
        ({"excess_without_top1": -0.0001}, "no_single_dependency"),
        ({"param_robust": False}, "param_robustness"),
        ({"turnover": 0.6}, "capacity_turnover"),
        ({"anomaly": True}, "no_unexplained_anomaly"),
    ],
)
def test_fail_on_each_gate_disqualifies(kwargs, gate_id):
    res = evaluate_gates(_ctx(**kwargs))
    assert _gate(res, gate_id).result == "FAIL"
    assert res.eligible is False


def test_capacity_turnover_passes_with_capacity():
    res = evaluate_gates(_ctx(capacity=1e8))
    assert _gate(res, "capacity_turnover").result == "PASS"
    assert res.eligible is True


def test_summary_counts_and_eligible():
    res = evaluate_gates(_ctx())
    assert res.summary() == {"pass": 4, "fail": 0, "partial": 2,
                             "unavailable": 0, "eligible": True}

    mixed = evaluate_gates(_ctx(anomaly=True, turnover=None, param_robust=False))
    assert mixed.summary() == {"pass": 2, "fail": 2, "partial": 1,
                               "unavailable": 1, "eligible": False}


def test_empty_ctx_is_all_unavailable_without_raising():
    res = evaluate_gates({})
    assert len(res.gates) == 6
    assert {g.id for g in res} == set(GATE_IDS)
    for g in res:
        assert g.result == "UNAVAILABLE"
        assert g.reason and g.needs
    assert res.eligible is True
    assert res.summary() == {"pass": 0, "fail": 0, "partial": 0,
                             "unavailable": 6, "eligible": True}


@pytest.mark.parametrize(
    "missing_key, gate_id, expected",
    [
        ("fundamental_strategy", "data_quality", "UNAVAILABLE"),
        ("data_quality_ok", "data_quality", "UNAVAILABLE"),
        ("oos_excess", "oos_economic", "UNAVAILABLE"),
        ("oos_threshold", "oos_economic", "UNAVAILABLE"),
        ("worst_year_excess", "no_single_dependency", "UNAVAILABLE"),
        ("excess_without_top1", "no_single_dependency", "UNAVAILABLE"),
        ("param_robust", "param_robustness", "UNAVAILABLE"),
        ("turnover", "capacity_turnover", "UNAVAILABLE"),
        ("turnover_limit", "capacity_turnover", "UNAVAILABLE"),
        ("capacity", "capacity_turnover", "PARTIAL"),
        ("anomaly", "no_unexplained_anomaly", "UNAVAILABLE"),
    ],
)
def test_missing_key_expected_state(missing_key, gate_id, expected):
    ctx = _ctx(capacity=1e8)
    ctx.pop(missing_key)
    res = evaluate_gates(ctx)
    assert len(res.gates) == 6
    g = _gate(res, gate_id)
    assert g.result == expected
    if expected == "UNAVAILABLE":
        assert g.reason and g.needs
    assert res.eligible is True


def test_gate_result_rejects_unknown_state():
    with pytest.raises(ValueError):
        GateResult(id="data_quality", result="MAYBE")


def test_empty_or_incomplete_report_is_not_eligible():
    assert GateReport().eligible is False
    one = GateReport(gates=[GateResult("data_quality", "PASS")])
    assert one.eligible is False


def test_param_robustness_evidence_is_neutral():
    g = _gate(evaluate_gates(_ctx()), "param_robustness")
    assert g.evidence == {"param_robust": True}
    failed = _gate(evaluate_gates(_ctx(param_robust=False)), "param_robustness")
    assert "±20%" not in failed.reason
