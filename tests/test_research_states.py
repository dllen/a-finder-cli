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
