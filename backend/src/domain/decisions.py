"""Turn anomalous candidate readings into maintenance actions for human review."""

from .records import Reading
from .spec import FEATURES

_ACTIONS = {
    "inspect_sticking": "安排复测回位用时和峰值扭矩，将卡滞表现记入维护工单。",
    "verify_return_reference": "复核回位基准和量具零位，再复测并记录带方向的残余偏移。",
    "repeat_measurement": "复核测量条件并复测这组三项读数，保留原读数供对照。",
    "routine_monitoring": "记录本次读数，按常规计划继续观察。",
}


def candidate_decision(reading: Reading, score: float, threshold: float, deltas: tuple[float, ...]) -> dict:
    flagged = score > threshold
    dominant = max(range(len(FEATURES)), key=lambda index: abs(deltas[index]))
    action = "routine_monitoring"
    if flagged:
        if dominant == 2:
            action = "verify_return_reference"
        elif deltas[dominant] > 0:
            action = "inspect_sticking"
        else:
            action = "repeat_measurement"
    return {
        "reading_id": reading.reading_id,
        "vise_id": reading.vise_id,
        "family": reading.family,
        "session_id": reading.session_id,
        "session_date": reading.session_date.isoformat(),
        **dict(zip(FEATURES, reading.values)),
        "anomaly_score": score,
        "threshold": threshold,
        "flagged": flagged,
        "dominant_signal": FEATURES[dominant],
        "return_time_deviation": deltas[0],
        "peak_torque_deviation": deltas[1],
        "residual_offset_deviation": deltas[2],
        "action": action,
        "work_order_note": _ACTIONS[action],
    }
