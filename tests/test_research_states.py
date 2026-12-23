"""策略状态机。状态从数据推导，不手工维护；证据必须含数字。"""
from research.states import STATES, derive_state


def _ctx(**kw):
    base = {
        "registered": True,
        "has_picks": False,
        "backtested": False,
        "oos_validated": False,
        "oos_failed": False,
        "live_samples": 0,
        "live_judged": 0,
        "live_win_rate": None,
        "active": False,
        "degraded": False,
        "data_anomaly": False,
        "min_live": 20,
        "rollback_drop": 0.05,
        "promotion_win_rate": 0.38,
    }
    base.update(kw)
    return base


def test_states_tuple_has_eight():
    assert len(STATES) == 8
    assert "ACTIVE" in STATES and "REJECTED" in STATES


def test_registered_without_picks_is_discovered():
    st = derive_state(_ctx())
    assert st.state == "DISCOVERED"


def test_unregistered_is_rejected():
    st = derive_state(_ctx(registered=False))
    assert st.state == "REJECTED"


def test_backtested_state():
    st = derive_state(_ctx(backtested=True))
    assert st.state == "BACKTESTED"


def test_oos_validated_state():
    st = derive_state(_ctx(backtested=True, oos_validated=True))
    assert st.state == "OOS_VALIDATED"


def test_paper_trading_requires_live_samples():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45))
    assert st.state == "PAPER_TRADING"


def test_active_when_in_champion_config():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45, active=True))
    assert st.state == "ACTIVE"


def test_degraded_beats_active():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45, active=True, degraded=True))
    assert st.state == "DEGRADED"


def test_suspended_when_data_anomaly():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45, data_anomaly=True))
    assert st.state == "SUSPENDED"


def test_rejected_when_backtested_but_oos_failed():
    # ⚠️ 计划原稿这里传的是 `_ctx(backtested=True, oos_validated=False)` ——
    # 与 test_backtested_state 的 `_ctx(backtested=True)` 是同一个 dict，
    # 却要求两个不同状态，自相矛盾。
    # 解决：加一个显式的 `oos_failed` —— 「还没做 OOS」≠「OOS 做了没过」。
    st = derive_state(_ctx(backtested=True, oos_failed=True))
    assert st.state == "REJECTED"


def test_evidence_must_contain_numbers():
    """证据必须是可复核的数字，不能是描述性字符串。"""
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45))
    assert st.evidence
    assert any(isinstance(v, (int, float)) for v in st.evidence.values())


def test_reason_is_not_empty():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45))
    assert st.reason

def test_oos_failed_beats_active_and_paper_trading():
    """优先级：REJECTED 必须在 ACTIVE / PAPER_TRADING 之前。"""
    for kw in ({"active": True}, {"live_judged": 80, "live_win_rate": 0.45},
               {"oos_validated": True}):
        st = derive_state(_ctx(backtested=True, oos_failed=True, **kw))
        assert st.state == "REJECTED", kw


def test_none_win_rate_is_not_faked_as_zero():
    """缺 win_rate 不能写成 0.0 —— 那是伪造数据。"""
    st = derive_state(_ctx(active=True, live_judged=80, live_win_rate=None))
    assert st.evidence["live_win_rate"] is None


def test_degraded_from_promotion_baseline():
    """ACTIVE 且前向胜率低于晋升基线 − rollback_drop ⇒ DEGRADED（数据推导）。"""
    st = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.30,
                           promotion_win_rate=0.40, rollback_drop=0.05))
    assert st.state == "DEGRADED"
    st2 = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.39,
                            promotion_win_rate=0.40, rollback_drop=0.05))
    assert st2.state == "ACTIVE"


def test_degraded_boundary_is_consistent_across_baselines():
    """同样跌 5pp（恰等于阈值）必须得到同一状态 —— 不能被浮点误差支配。"""
    a = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.35,
                          promotion_win_rate=0.40, rollback_drop=0.05))
    b = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.45,
                          promotion_win_rate=0.50, rollback_drop=0.05))
    assert a.state == b.state == "ACTIVE"      # 恰好 5pp：不算「跌破」
    c = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.3499,
                          promotion_win_rate=0.40, rollback_drop=0.05))
    assert c.state == "DEGRADED"                # 超过 5pp 才 DEGRADED


def test_min_live_none_does_not_crash():
    st = derive_state(_ctx(backtested=True, live_judged=25, live_win_rate=0.4,
                           min_live=None))
    assert st.state == "PAPER_TRADING"


def test_min_live_boundary_is_inclusive():
    assert derive_state(_ctx(live_judged=19, live_win_rate=0.4)).state == "DISCOVERED"
    assert derive_state(_ctx(live_judged=20, live_win_rate=0.4)).state == "PAPER_TRADING"


def test_has_picks_only_is_discovered():
    """设计稿 §6.2：DISCOVERED 是「注册表中存在（无论是否产出过选股）」。"""
    assert derive_state(_ctx(has_picks=True)).state == "DISCOVERED"


def test_data_anomaly_beats_active():
    assert derive_state(_ctx(active=True, data_anomaly=True)).state == "SUSPENDED"
