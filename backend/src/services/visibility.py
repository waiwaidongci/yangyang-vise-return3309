"""Result visibility: blind predictions stay hidden until a trial is revealed."""

from src.constants.workflow import TrialStatus
from src.models.trial import BlindTrial


def visible_result(session, run) -> dict | None:
    """揭晓前剥离盲测条目与盲测指标，保证报告异常数只统计非盲测台钳。"""
    if run is None or run.result is None:
        return run.result
    if run.trial_id is None:
        return run.result
    trial = session.get(BlindTrial, run.trial_id)
    if trial is not None and trial.status == TrialStatus.REVEALED:
        return run.result
    result = dict(run.result)
    result.pop("blind_items", None)
    result.pop("blind_metrics", None)
    details = dict(result.get("details", {}))
    details.pop("blind_vises", None)
    details.pop("blind_basis", None)
    result["details"] = details
    return result
