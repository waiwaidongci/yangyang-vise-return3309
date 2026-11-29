"""Calibrate on disjoint sessions, then return inspection outcomes for candidate rows."""

from collections import Counter, defaultdict
from decimal import Decimal
from math import ceil

from .decisions import candidate_decision
from .fitting import fit_family
from .records import InspectionLedger, Reading, parse_rows
from .spec import DIRECTION, FEATURES, METHOD, MIN_CALIBRATION_SESSIONS, TITLE, resolve_options


def _calibration_threshold(readings: list[Reading], scores: list[float], quantile: float) -> tuple[float, dict]:
    maxima = {}
    for reading, score in zip(readings, scores, strict=True):
        session = reading.session_id
        maxima[session] = max(maxima.get(session, score), score)
    rank = ceil(Decimal(str(quantile)) * len(maxima))
    return sorted(maxima.values())[rank - 1], dict(sorted(maxima.items()))


def analyze(rows: InspectionLedger | list[dict[str, str]], options: dict) -> dict:
    resolved = resolve_options(options)
    ledger = rows if isinstance(rows, InspectionLedger) else parse_rows(rows)
    cohorts: dict[str, dict[str, list[Reading]]] = defaultdict(lambda: defaultdict(list))
    for reading in ledger.readings:
        cohorts[reading.family][reading.split].append(reading)

    items = []
    families = []
    for family, splits in sorted(cohorts.items()):
        candidates = splits["candidate"]
        if not candidates:
            continue
        baseline, calibration = splits["baseline"], splits["calibration"]
        if len({reading.session_id for reading in calibration}) < MIN_CALIBRATION_SESSIONS:
            raise ValueError(f"系列 {family} 至少需要 {MIN_CALIBRATION_SESSIONS} 个独立校准场次。")
        model = fit_family(family, baseline, resolved["n_neighbors"])
        calibration_scores, _ = model.score(calibration)
        threshold, session_maxima = _calibration_threshold(
            calibration, calibration_scores.tolist(), resolved["calibration_quantile"],
        )
        scores, local_deltas = model.score(candidates)
        decisions = [
            candidate_decision(reading, score, threshold, tuple(delta))
            for reading, score, delta in zip(candidates, scores.tolist(), local_deltas.tolist(), strict=True)
        ]
        items.extend(decisions)
        families.append({
            "family": family,
            "baseline_readings": len(baseline),
            "baseline_sessions": sorted({reading.session_id for reading in baseline}),
            "calibration_readings": len(calibration),
            "calibration_session_maxima": session_maxima,
            "candidate_readings": len(candidates),
            "flagged_readings": sum(item["flagged"] for item in decisions),
            "threshold": threshold,
            "baseline_center": dict(zip(FEATURES, model.center.tolist())),
            "baseline_scale": dict(zip(FEATURES, model.scale.tolist())),
        })

    if not items:
        raise ValueError("巡检台账至少需要一条 candidate 读数。")
    actions = Counter(item["action"] for item in items)
    return {
        "metrics": {
            "family_count": len(families),
            "candidate_count": len(items),
            "flagged_count": sum(item["flagged"] for item in items),
            "inspect_sticking_count": actions["inspect_sticking"],
            "verify_return_reference_count": actions["verify_return_reference"],
            "repeat_measurement_count": actions["repeat_measurement"],
            "routine_monitoring_count": actions["routine_monitoring"],
        },
        "items": sorted(items, key=lambda item: (item["session_date"], item["reading_id"])),
        "details": {
            "title": TITLE,
            "direction": DIRECTION,
            "method": METHOD,
            "options": resolved,
            "score_basis": "每个待巡检系列仅用基线场次拟合缩放和 LOF。缩放采用中位数和四分位距，四分位距为零时使用极差，并保留分辨率下限。以负的 score_samples 为异常分数，分数越大表示局部密度越低。",
            "threshold_basis": "对每个校准场次取最高异常分数，再按场次等权取最近秩经验分位数。待巡检读数严格高于对应系列阈值时安排复测。",
            "action_basis": "将读数与基线近邻中位数比较，以缩放后的最大绝对差定位复测项目。读数用于安排维护复测，设备放行按工坊流程办理。",
            "families": families,
        },
    }
