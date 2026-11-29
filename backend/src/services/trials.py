"""Blind-trial orchestration: same-batch predictions, immutable locks and reveal flow."""

import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.constants.workflow import Finding, Role, RunStatus, TrialStatus
from src.domain.blind import build_comparison, standard_fingerprints
from src.domain.spec import MODELS, resolve_options
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.models.teardown import LockedPrediction, TeardownConclusion
from src.models.trial import BlindTrial
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset
from src.services.queue import notify_worker
from src.services.runs import run_info

_LOCK_MODELS = tuple(sorted(MODELS))


def _trial_or_404(session, trial_id) -> BlindTrial:
    trial = session.get(BlindTrial, trial_id)
    if trial is None:
        raise LookupError("找不到盲测批次")
    return trial


def trial_info(trial: BlindTrial) -> dict:
    return {
        "id": trial.id,
        "label": trial.label,
        "dataset_id": trial.dataset_id,
        "created_at": trial.created_at,
        "status": trial.status,
        "blind_vises": trial.blind_vises,
        "model_fingerprints": trial.model_fingerprints,
        "revealed_at": trial.revealed_at,
        "note": trial.note,
    }


def list_trials(session, actor):
    statement = select(BlindTrial).order_by(BlindTrial.id.desc()).limit(100)
    return [trial_info(trial) for trial in session.scalars(statement)]


def create_trial(session, payload, actor):
    dataset = get_dataset(session, payload.dataset_id)
    blind_vises = sorted({vise.strip() for vise in payload.blind_vises if vise.strip()})
    if not blind_vises:
        raise ValueError("至少选择一个盲测台钳。")
    for model_key, settings in payload.model_settings.items():
        if model_key not in MODELS:
            raise ValueError(f"未知回位模型：{model_key}。")
        resolve_options({**settings, "model": model_key})
    candidate_vises = {row["vise_id"] for row in dataset.rows if row["split"] == "candidate"}
    unknown = sorted(set(blind_vises) - candidate_vises)
    if unknown:
        raise ValueError(f"盲测台钳须在 candidate 读数中：{', '.join(unknown)}。")

    fingerprints = standard_fingerprints(payload.model_settings)
    # 模型调过（指纹不同）就必须另选盲测台钳，不能复用已揭晓批次的盲测台钳。
    revealed = session.scalars(select(BlindTrial).where(BlindTrial.status == TrialStatus.REVEALED)).all()
    for prior in revealed:
        reused = set(blind_vises) & set(prior.blind_vises)
        if reused and prior.model_fingerprints != fingerprints:
            raise ValueError(
                "模型配置已调整，以下盲测台钳已在旧配置下揭晓，须另选盲测台钳：" + ", ".join(sorted(reused))
            )

    trial = BlindTrial(
        label=payload.label, dataset_id=dataset.id, created_by=actor.id, created_at=utc_stamp(),
        status=TrialStatus.OPEN, blind_vises=blind_vises, model_fingerprints=fingerprints,
        note=payload.note,
    )
    session.add(trial)
    session.flush()
    record(session, "trial.created", trial.id, actor.id)
    session.commit()
    return trial_info(trial)


def _enqueue_trial_run(session, trial: BlindTrial, model_key: str, actor) -> dict:
    settings = {**actor_settings(trial, model_key), "model": model_key}
    json.dumps(settings, allow_nan=False)
    run = Run(
        label=f"{trial.label}-{model_key}", dataset_id=trial.dataset_id, created_by=actor.id,
        created_at=utc_stamp(), status=RunStatus.QUEUED, settings=settings,
        trial_id=trial.id, model_key=model_key,
    )
    session.add(run)
    session.flush()
    record(session, "trial.run_queued", run.id, actor.id)
    return run


def actor_settings(trial: BlindTrial, model_key: str) -> dict:
    # 指纹在创建时由 model_settings 生成，这里仅取回非 model 的业务参数。
    fingerprint = trial.model_fingerprints[model_key]
    prefix = f"{model_key}:"
    if not fingerprint.startswith(prefix):  # pragma: no cover - 指纹格式固定
        return {}
    return json.loads(fingerprint[len(prefix):])


def enqueue_runs(session, trial_id, payload, actor):
    trial = _trial_or_404(session, trial_id)
    if trial.status != TrialStatus.OPEN:
        raise HTTPException(409, "盲测预测已锁定或已揭晓，不能再追加同批运行。")
    models = payload.models or list(_LOCK_MODELS)
    unknown = sorted(set(models) - MODELS)
    if unknown:
        raise ValueError(f"未知回位模型：{', '.join(unknown)}。")
    if len(models) != len(set(models)):
        raise ValueError("同一批运行中每个模型只能入队一次。")
    existing = {row.model_key for row in session.scalars(
        select(Run).where(Run.trial_id == trial.id)
    )}
    duplicated = sorted(set(models) & existing)
    if duplicated:
        raise HTTPException(409, "以下模型已在本批次入队，失败请走重试而不是重复入队：" + ", ".join(duplicated))

    created = []
    for model_key in models:
        run = _enqueue_trial_run(session, trial, model_key, actor)
        created.append(run_info(run, None))
    session.commit()
    notify_worker()
    return {"trial": trial_info(trial), "runs": created}


def retry_run(session, run_id, actor):
    run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
    if run is None or run.trial_id is None:
        raise LookupError("找不到盲测运行")
    trial = _trial_or_404(session, run.trial_id)
    if trial.status != TrialStatus.OPEN:
        raise HTTPException(409, "盲测已锁定或揭晓，失败运行不再重试。")
    if run.status != RunStatus.FAILED:
        raise HTTPException(409, "仅失败的盲测运行可以重试。")

    locked_count = session.scalar(
        select(LockedPrediction.id).where(
            LockedPrediction.trial_id == trial.id, LockedPrediction.model_key == run.model_key
        ).limit(1)
    )
    if locked_count is not None:
        raise HTTPException(409, "该模型已锁好同批预测，重试不覆盖锁定结果。")

    run.status = RunStatus.QUEUED
    run.error = None
    record(session, "trial.run_retried", run.id, actor.id)
    session.commit()
    notify_worker()
    return run_info(run, None)


def lock_completed_run(session, run: Run):
    """运行成功后冻结盲测条目；已锁过的模型直接跳过，重试不覆盖锁定预测。"""
    if run.trial_id is None or run.status != RunStatus.COMPLETED or not run.result:
        return
    trial = session.get(BlindTrial, run.trial_id)
    if trial is None or trial.status != TrialStatus.OPEN:
        return
    already_locked = session.scalar(
        select(LockedPrediction.id).where(
            LockedPrediction.trial_id == trial.id, LockedPrediction.model_key == run.model_key
        ).limit(1)
    )
    if already_locked is not None:
        return
    stamp = utc_stamp()
    for item in run.result["blind_items"]:
        session.add(LockedPrediction(
            trial_id=trial.id, model_key=run.model_key, run_id=run.id,
            reading_id=item["reading_id"], vise_id=item["vise_id"], family=item["family"],
            flagged=item["flagged"], action=item["action"],
            anomaly_score=item["anomaly_score"], threshold=item["threshold"], locked_at=stamp,
        ))
    session.flush()
    record(session, "trial.prediction_locked", run.id)

    if _all_models_locked(session, trial):
        trial.status = TrialStatus.LOCKED
        record(session, "trial.locked", trial.id)
    session.commit()


def _all_models_locked(session, trial: BlindTrial) -> bool:
    predictions = session.scalars(
        select(LockedPrediction).where(LockedPrediction.trial_id == trial.id)
    ).all()
    present = {row.model_key for row in predictions}
    if not present or set(present) != MODELS:
        return False
    counts = {}
    for row in predictions:
        counts[row.model_key] = counts.get(row.model_key, 0) + 1
    return len(set(counts.values())) == 1 and counts[next(iter(counts))] > 0


def inspection_view(session, trial_id, actor):
    """揭晓前拆检员只看非盲测台钳判定；揭晓后返回完整对比。"""
    trial = _trial_or_404(session, trial_id)
    runs = session.scalars(
        select(Run).where(Run.trial_id == trial.id, Run.status == RunStatus.COMPLETED)
    ).all()
    conclusions = session.scalars(
        select(TeardownConclusion).where(TeardownConclusion.trial_id == trial.id)
    ).all()
    models = {}
    for run in runs:
        visible = run.result["items"]
        models[run.model_key] = {
            "run_id": run.id,
            "metrics": run.result["metrics"],
            "items": visible,
        }
    visible_reading_ids = {item["reading_id"] for run in runs for item in run.result["items"]}
    visible_conclusions = [
        _conclusion_info(row) for row in conclusions if row.reading_id in visible_reading_ids
    ]
    payload = {
        "trial": trial_info(trial),
        "models": models,
        "teardown_conclusions": visible_conclusions,
    }
    if trial.status == TrialStatus.REVEALED:
        payload["comparison"] = trial.comparison_snapshot
    return payload


def _conclusion_info(row: TeardownConclusion) -> dict:
    return {
        "reading_id": row.reading_id,
        "vise_id": row.vise_id,
        "finding": row.finding,
        "note": row.note,
        "created_at": row.created_at,
    }


def add_teardown(session, trial_id, payload, actor):
    if actor.role == Role.VIEWER:
        raise HTTPException(403, "当前角色没有录入拆检结论的权限。")
    trial = _trial_or_404(session, trial_id)
    blind_set = set(trial.blind_vises)
    valid_readings = {
        row["reading_id"]: row["vise_id"]
        for row in session.get(Dataset, trial.dataset_id).rows
        if row["split"] == "candidate" and row["vise_id"] in blind_set
    }
    if payload.reading_id not in valid_readings:
        raise ValueError("拆检结论须对应本批次盲测台钳的 candidate 读数。")
    if payload.finding not in set(Finding):
        raise ValueError("拆检结论须为 fault 或 normal。")
    conclusion = TeardownConclusion(
        trial_id=trial.id, reading_id=payload.reading_id, vise_id=valid_readings[payload.reading_id],
        finding=payload.finding.value, note=payload.note, inspector_id=actor.id, created_at=utc_stamp(),
    )
    session.add(conclusion)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "该读数已录入拆检结论，不能重复登记。") from None
    record(session, "teardown.recorded", conclusion.id, actor.id)
    session.commit()
    return _conclusion_info(conclusion)


def reveal(session, trial_id, actor):
    trial = session.scalar(select(BlindTrial).where(BlindTrial.id == trial_id).with_for_update())
    if trial is None:
        raise LookupError("找不到盲测批次")
    if trial.status == TrialStatus.REVEALED:
        raise HTTPException(409, "盲测批次已揭晓。")
    if trial.status != TrialStatus.LOCKED:
        raise HTTPException(409, "两套模型尚未锁好同一批盲测预测，不能揭晓。")

    predictions = session.scalars(
        select(LockedPrediction).where(LockedPrediction.trial_id == trial.id)
    ).all()
    blind_reading_ids = {row.reading_id for row in predictions}
    conclusions = session.scalars(
        select(TeardownConclusion).where(TeardownConclusion.trial_id == trial.id)
    ).all()
    missing = blind_reading_ids - {row.reading_id for row in conclusions}
    if missing:
        raise HTTPException(
            409, "以下盲测读数尚无拆检结论，补齐后才能揭晓：" + ", ".join(sorted(missing))
        )
    conclusion_rows = [{"reading_id": row.reading_id, "finding": row.finding} for row in conclusions]
    snapshot = build_comparison(
        [
            {
                "model_key": row.model_key,
                "reading_id": row.reading_id,
                "vise_id": row.vise_id,
                "family": row.family,
                "flagged": row.flagged,
                "action": row.action,
                "anomaly_score": row.anomaly_score,
                "threshold": row.threshold,
            }
            for row in predictions
        ],
        conclusion_rows,
        trial.model_fingerprints,
    )
    trial.status = TrialStatus.REVEALED
    trial.revealed_at = utc_stamp()
    trial.revealed_by = actor.id
    trial.comparison_snapshot = snapshot
    record(session, "trial.revealed", trial.id, actor.id)
    session.commit()
    return trial_info(trial), snapshot


def comparison(session, trial_id, actor):
    trial = _trial_or_404(session, trial_id)
    if trial.status != TrialStatus.REVEALED:
        raise HTTPException(409, "揭晓后才能回读模型对比。")
    return trial.comparison_snapshot


def trial_runs(session, trial_id, actor):
    trial = _trial_or_404(session, trial_id)
    rows = session.execute(
        select(Run, Review).outerjoin(Review, Run.id == Review.run_id)
        .where(Run.trial_id == trial.id).order_by(Run.id)
    ).all()
    return [run_info(run, review) for run, review in rows]
