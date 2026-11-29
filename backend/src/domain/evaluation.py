"""Calibrate on disjoint sessions, then return inspection outcomes for candidate rows.

盲测台钳（blind vises）的历史读数不允许进入基线拟合和阈值校准；其 candidate 读数
照常由模型评分并标记 blind=True，但在揭晓前对拆检员和报告计数隐藏。
"""

from collections import Counter, defaultdict
from decimal import Decimal
from math import ceil

from .decisions import candidate_decision
from .fitting import fit_family
from .records import InspectionLedger, Reading, parse_rows
from .spec import DIRECTION, FEATURES, MIN_CALIBRATION_SESSIONS, TITLE, resolve_options


def _calibration_threshold(readings: list[Reading], scores: list[float], quantile: float) -> tuple[float, dict]:
    maxima = {}
    for reading, score in zip(readings, scores, strict=True):
        session = reading.session_id
        maxima[session] = max(maxima.get(session, score), score)
    rank = ceil(Decimal(str(quantile)) * len(maxima))
    return sorted(maxima.values())[rank - 1], dict(sorted(maxima.items()))


def _summarize(items: list[dict]) -> dict:
    actions = Counter(item["action"] for item in items)
    return {
        "family_count": len({item["family"] for item in items}),
        "candidate_count": len(items),
        "flagged_count": sum(item["flagged"] for item in items),
        "inspect_sticking_count": actions["inspect_sticking"],
        "verify_return_reference_count": actions["verify_return_reference"],
        "repeat_measurement_count": actions["repeat_measurement"],
        "routine_monitoring_count": actions["routine_monitoring"],
    }


def analyze(
    rows: InspectionLedger | list[dict[str, str]],
    options: dict,
    blind_vises: frozenset[str] | None = None,
) -> dict:
    resolved = resolve_options(options)
    ledger = rows if isinstance(rows, InspectionLedger) else parse_rows(rows)
    blind_vises = frozenset(blind_vises or ())
    model_key = resolved["model"]
    cohorts: dict[str, dict[str, list[Reading]]] = defaultdict(lambda: defaultdict(list))
    for reading in ledger.readings:
        cohorts[reading.family][reading.split].append(reading)

    items = []
    families = []
    for family, splits in sorted(cohorts.items()):
        candidates = splits["candidate"]
        if not candidates:
            continue
        # 盲测台钳旧读数从拟合与校准中拿掉，避免候选信息泄漏进阈值。
        fitting_pool = [reading for reading in splits["baseline"] if reading.vise_id not in blind_vises]
        calibration = [reading for reading in splits["calibration"] if reading.vise_id not in blind_vises]
        if len({reading.session_id for reading in calibration}) < MIN_CALIBRATION_SESSIONS:
            raise ValueError(f"系列 {family} 至少需要 {MIN_CALIBRATION_SESSIONS} 个独立校准场次。")
        model = fit_family(family, fitting_pool, model_key, resolved["n_neighbors"])
        calibration_scores, _ = model.score(calibration)
        threshold, session_maxima = _calibration_threshold(
            calibration, calibration_scores.tolist(), resolved["calibration_quantile"],
        )
        scores, local_deltas = model.score(candidates)
        decisions = [
            candidate_decision(reading, score, threshold, tuple(delta))
            for reading, score, delta in zip(candidates, scores.tolist(), local_deltas.tolist(), strict=True)
        ]
        for decision, reading in zip(decisions, candidates, strict=True):
            decision["blind"] = reading.vise_id in blind_vises
        items.extend(decisions)
        families.append({
            "family": family,
            "baseline_readings": len(fitting_pool),
            "baseline_sessions": sorted({reading.session_id for reading in fitting_pool}),
            "excluded_blind_vises": sorted(blind_vises),
            "calibration_readings": len(calibration),
            "calibration_session_maxima": session_maxima,
            "candidate_readings": len(candidates),
            "blind_candidate_readings": sum(reading.vise_id in blind_vises for reading in candidates),
            "flagged_readings": sum(item["flagged"] for item in decisions),
            "threshold": threshold,
            "baseline_center": dict(zip(FEATURES, model.center.tolist())),
            "baseline_scale": dict(zip(FEATURES, model.scale.tolist())),
        })

    if not items:
        raise ValueError("巡检台账至少需要一条 candidate 读数。")
    visible_items = [item for item in items if not item["blind"]]
    blind_items = [item for item in items if item["blind"]]
    if blind_vises and not blind_items:
        raise ValueError("盲测台钳至少需要一条 candidate 读数，否则无法锁定盲测预测。")
    return {
        "metrics": _summarize(visible_items),
        "items": sorted(visible_items, key=lambda item: (item["session_date"], item["reading_id"])),
        "blind_metrics": _summarize(blind_items) if blind_vises else None,
        "blind_items": sorted(blind_items, key=lambda item: (item["session_date"], item["reading_id"])),
        "details": {
            "title": TITLE,
            "direction": DIRECTION,
            "method": f"{model_key} novelty detector with robust scaling",
            "model": model_key,
            "blind_vises": sorted(blind_vises),
            "options": resolved,
            "score_basis": "每个待巡检系列仅用剔除盲测台钳后的基线场次拟合缩放和离群估计器。缩放采用中位数和四分位距，四分位距为零时使用极差，并保留分辨率下限。以负的 score_samples 为异常分数，分数越大表示越异常。",
            "threshold_basis": "对每个剔除盲测台钳后的校准场次取最高异常分数，再按场次等权取最近秩经验分位数。待巡检读数严格高于对应系列阈值时安排复测。",
            "action_basis": "将读数与基线近邻中位数比较，以缩放后的最大绝对差定位复测项目。读数用于安排维护复测，设备放行按工坊流程办理。",
            "blind_basis": "盲测台钳的基线和校准读数一律不参与拟合与校准；其 candidate 判定在揭晓前对拆检员隐藏，报告异常数只统计非盲测台钳。",
            "families": families,
        },
    }
