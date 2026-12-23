from enum import StrEnum


class RunStatus(StrEnum):
    CREATED = "CREATED"
    COLLECTING = "COLLECTING"
    RESEARCHING = "RESEARCHING"
    SYNTHESISING = "SYNTHESISING"
    BUILDING = "BUILDING"
    VALIDATING = "VALIDATING"
    APPROVAL_PENDING = "APPROVAL_PENDING"
    PAPER_ACTIVE = "PAPER_ACTIVE"
    LIVE_ACTIVE = "LIVE_ACTIVE"
    REJECTED = "REJECTED"
    REVISE = "REVISE"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


# Historical deployment states are readable. Research cannot activate trading.
S = RunStatus
_TRANSITIONS = {
    S.CREATED: {S.COLLECTING},
    S.COLLECTING: {S.RESEARCHING},
    S.RESEARCHING: {S.SYNTHESISING},
    S.SYNTHESISING: {S.BUILDING, S.REVISE, S.REJECTED},
    S.BUILDING: {S.VALIDATING},
    S.VALIDATING: {S.APPROVAL_PENDING, S.REVISE, S.REJECTED},
    S.APPROVAL_PENDING: {S.REVISE, S.REJECTED},
    S.REVISE: {S.COLLECTING},
}


class InvalidTransition(ValueError):
    pass


def validate_transition(current: RunStatus, target: RunStatus) -> None:
    if current in _TRANSITIONS and target in _TRANSITIONS[current] | {S.STOPPED, S.FAILED}:
        return
    if current == S.PAPER_ACTIVE and target == S.STOPPED:
        return
    raise InvalidTransition(f"Cannot transition from {current} to {target}")
