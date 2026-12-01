"""状态机测试：合法流转 / 非法迁移拒绝（§5.2.2）."""

from __future__ import annotations

import pytest

from agent_workbench.core.models import AgentPhase
from agent_workbench.core.state import IllegalTransitionError, StateMachine


def test_happy_path() -> None:
    machine = StateMachine()
    assert machine.transition(AgentPhase.RUNNING) is AgentPhase.PENDING
    assert machine.transition(AgentPhase.COMPLETED) is AgentPhase.RUNNING
    assert machine.phase is AgentPhase.COMPLETED


def test_approval_roundtrip() -> None:
    machine = StateMachine(AgentPhase.RUNNING)
    machine.transition(AgentPhase.WAITING_APPROVAL)
    machine.transition(AgentPhase.RUNNING)
    assert machine.phase is AgentPhase.RUNNING


def test_retry_from_failed() -> None:
    machine = StateMachine(AgentPhase.FAILED)
    machine.transition(AgentPhase.RUNNING)
    assert machine.phase is AgentPhase.RUNNING


def test_illegal_transition_rejected() -> None:
    machine = StateMachine()
    with pytest.raises(IllegalTransitionError):
        machine.transition(AgentPhase.COMPLETED)
    assert machine.phase is AgentPhase.PENDING


def test_terminal_states_frozen() -> None:
    for phase in (AgentPhase.COMPLETED, AgentPhase.CANCELLED):
        machine = StateMachine(phase)
        assert not machine.can_transition(AgentPhase.RUNNING)
