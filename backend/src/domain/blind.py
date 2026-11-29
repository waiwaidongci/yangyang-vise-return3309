"""Blind-trial domain rules: model fingerprints, locked predictions and miss comparison."""

from .spec import MODELS


def model_fingerprint(model_key: str, settings: dict) -> str:
    """识别一次运行所用模型配置；模型或关键参数调过，指纹即不同。"""
    relevant = {
        key: value for key, value in sorted(settings.items())
        if key != "model"
    }
    return f"{model_key}:{relevant}"


def standard_fingerprints(settings_by_model: dict[str, dict]) -> dict[str, str]:
    fingerprints = {}
    for model_key in sorted(MODELS):
        settings = settings_by_model.get(model_key, {})
        fingerprints[model_key] = model_fingerprint(model_key, settings)
    return fingerprints


def _model_stats(rows: list[dict]) -> dict:
    concluded = [row for row in rows if row["finding"] is not None]
    faults = [row for row in concluded if row["finding"] == "fault"]
    misses = [row for row in faults if not row["flagged"]]
    false_alarms = [row for row in concluded if row["finding"] == "normal" and row["flagged"]]
    return {
        "concluded_readings": len(concluded),
        "fault_readings": len(faults),
        "missed_faults": len(misses),
        "false_alarms": len(false_alarms),
        "miss_rate": (len(misses) / len(faults)) if faults else None,
        "missed_reading_ids": [row["reading_id"] for row in misses],
    }


def build_comparison(predictions: list[dict], conclusions: list[dict], fingerprints: dict) -> dict:
    """按锁定预测与拆检结论计算两套模型的漏报等指标，并给出少漏报推荐。"""
    conclusion_by_reading = {row["reading_id"]: row for row in conclusions}
    by_model: dict[str, dict[str, dict]] = {}
    reading_ids = sorted({row["reading_id"] for row in predictions})
    for model_key in sorted(MODELS):
        rows = []
        for reading_id in reading_ids:
            locked = next(
                (row for row in predictions if row["model_key"] == model_key and row["reading_id"] == reading_id),
                None,
            )
            if locked is None:
                continue
            finding_row = conclusion_by_reading.get(reading_id)
            rows.append({
                "reading_id": reading_id,
                "vise_id": locked["vise_id"],
                "family": locked["family"],
                "flagged": locked["flagged"],
                "action": locked["action"],
                "anomaly_score": locked["anomaly_score"],
                "threshold": locked["threshold"],
                "finding": finding_row["finding"] if finding_row else None,
            })
        by_model[model_key] = rows

    stats = {model_key: _model_stats(rows) for model_key, rows in by_model.items()}
    pending = [
        reading_id for reading_id in reading_ids if reading_id not in conclusion_by_reading
    ]
    lof_misses = stats["lof"]["missed_faults"]
    iforest_misses = stats["iforest"]["missed_faults"]
    if lof_misses == iforest_misses:
        recommendation = "tie"
        reason = "两套模型漏报数相同。"
    elif lof_misses < iforest_misses:
        recommendation = "lof"
        reason = "lof 漏报更少。"
    else:
        recommendation = "iforest"
        reason = "iforest 漏报更少。"
    return {
        "model_fingerprints": fingerprints,
        "stats": stats,
        "pending_teardown_reading_ids": pending,
        "recommendation": recommendation,
        "reason": reason,
        "readings": {model_key: rows for model_key, rows in by_model.items()},
    }
