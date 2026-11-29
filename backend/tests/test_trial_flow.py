import pytest
from fastapi import HTTPException

from src.constants.workflow import Decision, Finding, RunStatus, TrialStatus
from src.models.run import Run
from src.models.teardown import LockedPrediction, TeardownConclusion
from src.models.trial import BlindTrial
from src.schemas.runs import ReviewCreate
from src.schemas.trials import TeardownCreate, TrialCreate, TrialRunEnqueue
from src.services import execution, reviews, runs, trials
from src.services.visibility import visible_result
from sqlalchemy import select

BLIND_VISES = ['V-100-03', 'V-150-02']
BLIND_READINGS = {'C-01-02', 'C-01-06'}


def _drain_queue():
    while True:
        job = execution.claim()
        if job is None:
            return
        execution.execute(job)


def _make_trial(session, accounts, dataset, label='盲测批次', blind_vises=None, model_settings=None):
    payload = TrialCreate(
        label=label, dataset_id=dataset.id,
        blind_vises=blind_vises or BLIND_VISES,
        model_settings=model_settings or {},
    )
    return trials.create_trial(session, payload, accounts['analyst'])


def test_full_blind_lifecycle_lock_reveal_and_compare(session):
    db, accounts, dataset = session
    trial = _make_trial(db, accounts, dataset)
    assert trial['status'] == TrialStatus.OPEN

    queued = trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    assert {run['model_key'] for run in queued['runs']} == {'lof', 'iforest'}
    _drain_queue()

    stored = db.get(BlindTrial, trial['id'])
    assert stored.status == TrialStatus.LOCKED
    predictions = db.scalars(select(LockedPrediction).where(LockedPrediction.trial_id == trial['id'])).all()
    by_model = {}
    for row in predictions:
        by_model.setdefault(row.model_key, set()).add(row.reading_id)
    assert set(by_model) == {'lof', 'iforest'}
    assert by_model['lof'] == by_model['iforest'] == BLIND_READINGS

    # 揭晓前：拆检视角只见非盲测台钳，异常数只按这部分算。
    view = trials.inspection_view(db, trial['id'], accounts['inspector'])
    for model_block in view['models'].values():
        assert model_block['metrics']['candidate_count'] == 5
        assert all(item['vise_id'] not in BLIND_VISES for item in model_block['items'])
    assert 'comparison' not in view
    for run_info in trials.trial_runs(db, trial['id'], accounts['analyst']):
        run = db.get(Run, run_info['id'])
        assert 'blind_items' not in visible_result(db, run)

    # 拆检结论可录入，重复登记被拒绝。
    first = TeardownCreate(reading_id='C-01-02', finding=Finding.FAULT, note='拆检确认卡滞')
    second = TeardownCreate(reading_id='C-01-06', finding=Finding.NORMAL, note='拆检未见异常')
    trials.add_teardown(db, trial['id'], first, accounts['inspector'])
    trials.add_teardown(db, trial['id'], second, accounts['inspector'])
    with pytest.raises(HTTPException) as conflict:
        trials.add_teardown(db, trial['id'], first, accounts['inspector'])
    assert conflict.value.status_code == 409

    # 未锁定不能揭晓的反向约束在另一个用例覆盖；这里正常揭晓。
    info, comparison = trials.reveal(db, trial['id'], accounts['admin'])
    assert info['status'] == TrialStatus.REVEALED
    assert comparison['recommendation'] in ('lof', 'iforest', 'tie')
    for model_key in ('lof', 'iforest'):
        stats = comparison['stats'][model_key]
        assert stats['fault_readings'] == 1
        assert stats['missed_faults'] in (0, 1)
    assert comparison['pending_teardown_reading_ids'] == []

    # 揭晓后可回读原对比，且运行结果不再隐藏盲测条目。
    assert trials.comparison(db, trial['id'], accounts['inspector']) == comparison
    for run_info in trials.trial_runs(db, trial['id'], accounts['analyst']):
        run = db.get(Run, run_info['id'])
        assert 'blind_items' in visible_result(db, run)
    with pytest.raises(HTTPException) as duplicate:
        trials.reveal(db, trial['id'], accounts['admin'])
    assert duplicate.value.status_code == 409


def test_comparison_blocked_before_reveal(session):
    db, accounts, dataset = session
    trial = _make_trial(db, accounts, dataset)
    trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    _drain_queue()
    with pytest.raises(HTTPException) as blocked:
        trials.comparison(db, trial['id'], accounts['analyst'])
    assert blocked.value.status_code == 409
    with pytest.raises(HTTPException) as blocked:
        trials.reveal(db, trial['id'], accounts['admin'])
    assert blocked.value.status_code == 409
    # 未录入全部拆检结论时仍处于 locked，补齐每个盲测读数后才能揭晓。
    stamp = '2026-11-29T00:00:00+00:00'
    db.add(TeardownConclusion(
        trial_id=trial['id'], reading_id='C-01-02', vise_id='V-100-03', finding='fault',
        note='拆检确认卡滞', inspector_id=accounts['inspector'].id, created_at=stamp,
    ))
    with pytest.raises(HTTPException) as incomplete:
        trials.reveal(db, trial['id'], accounts['admin'])
    assert incomplete.value.status_code == 409
    db.add(TeardownConclusion(
        trial_id=trial['id'], reading_id='C-01-06', vise_id='V-150-02', finding='normal',
        note='拆检未见异常', inspector_id=accounts['inspector'].id, created_at=stamp,
    ))
    db.commit()
    info, _ = trials.reveal(db, trial['id'], accounts['admin'])
    assert info['status'] == TrialStatus.REVEALED


def test_retry_does_not_overwrite_locked_predictions(session):
    db, accounts, dataset = session
    trial = _make_trial(db, accounts, dataset, label='重试批次')
    queued = trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    lof_run = next(run for run in queued['runs'] if run['model_key'] == 'lof')
    iforest_run = next(run for run in queued['runs'] if run['model_key'] == 'iforest')

    # 模拟 lof 运行失败：先置失败，只让 iforest 跑完并锁定。
    failed = db.get(Run, lof_run['id'])
    failed.status = RunStatus.FAILED
    failed.error = '模拟失败'
    db.commit()
    _drain_queue()
    assert db.get(BlindTrial, trial['id']).status == TrialStatus.OPEN
    iforest_locked = db.scalars(
        select(LockedPrediction).where(
            LockedPrediction.model_key == 'iforest', LockedPrediction.trial_id == trial['id']
        )
    ).all()
    assert len(iforest_locked) == 2
    locked_at_before = {row.reading_id: row.locked_at for row in iforest_locked}

    # 非失败运行不能重试；失败运行重试后重新入队。
    with pytest.raises(HTTPException) as not_failed:
        trials.retry_run(db, iforest_run['id'], accounts['analyst'])
    assert not_failed.value.status_code == 409
    retried = trials.retry_run(db, lof_run['id'], accounts['analyst'])
    assert retried['status'] == RunStatus.QUEUED
    _drain_queue()

    db.expire_all()
    assert db.get(BlindTrial, trial['id']).status == TrialStatus.LOCKED
    iforest_after = db.scalars(
        select(LockedPrediction).where(
            LockedPrediction.model_key == 'iforest', LockedPrediction.trial_id == trial['id']
        )
    ).all()
    assert {row.reading_id: row.locked_at for row in iforest_after} == locked_at_before
    lof_after = db.scalars(select(LockedPrediction).where(LockedPrediction.model_key == 'lof')).all()
    assert {row.reading_id for row in lof_after} == BLIND_READINGS

    # 锁定后不能再追加运行，也不能再重试。
    with pytest.raises(HTTPException) as locked:
        trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    assert locked.value.status_code == 409
    with pytest.raises(HTTPException) as locked:
        trials.retry_run(db, lof_run['id'], accounts['analyst'])
    assert locked.value.status_code == 409


def test_approved_report_downloadable_while_sibling_model_incomplete(session):
    db, accounts, dataset = session
    trial = _make_trial(db, accounts, dataset, label='交班批次')
    queued = trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    lof_run = next(run for run in queued['runs'] if run['model_key'] == 'lof')
    failed = db.get(Run, lof_run['id'])
    failed.status = RunStatus.FAILED
    failed.error = '模拟失败'
    db.commit()
    _drain_queue()

    iforest_run = next(run for run in queued['runs'] if run['model_key'] == 'iforest')
    reviews.submit(db, iforest_run['id'],
                   ReviewCreate(decision=Decision.APPROVED, note='已核对输入、计算和业务建议'),
                   accounts['admin'])
    items_table = runs.export_table(db, iforest_run['id'], 'items', accounts['viewer'])
    metrics_table = runs.export_table(db, iforest_run['id'], 'metrics', accounts['viewer'])
    assert all(row['vise_id'] not in BLIND_VISES for row in items_table['rows'])
    metrics = {row['metric']: row['value'] for row in metrics_table['rows']}
    assert metrics['candidate_count'] == 5
    assert 'blind' not in metrics

    # 未获批的运行（且其同批仍未锁定）不能导出。
    with pytest.raises(HTTPException) as not_approved:
        runs.export_table(db, lof_run['id'], 'items', accounts['analyst'])
    assert not_approved.value.status_code == 409


def test_changed_model_requires_fresh_blind_vises(session):
    db, accounts, dataset = session
    first = _make_trial(db, accounts, dataset, label='首批')
    trials.enqueue_runs(db, first['id'], TrialRunEnqueue(), accounts['analyst'])
    _drain_queue()
    trials.add_teardown(db, first['id'],
                        TeardownCreate(reading_id='C-01-02', finding=Finding.FAULT, note='拆检确认卡滞'),
                        accounts['inspector'])
    trials.add_teardown(db, first['id'],
                        TeardownCreate(reading_id='C-01-06', finding=Finding.NORMAL, note='拆检未见异常'),
                        accounts['inspector'])
    trials.reveal(db, first['id'], accounts['admin'])

    # 模型调过（指纹不同）且复用旧盲测台钳 -> 拒绝。
    with pytest.raises(ValueError):
        _make_trial(db, accounts, dataset, label='调参复用台钳',
                    model_settings={'lof': {'n_neighbors': 7}})
    # 同指纹复用允许；换新台钳且调参也允许。
    same = _make_trial(db, accounts, dataset, label='同指纹复用')
    assert same['blind_vises'] == BLIND_VISES
    tuned = _make_trial(db, accounts, dataset, label='调参新台钳',
                        blind_vises=['V-100-01'], model_settings={'lof': {'n_neighbors': 7}})
    assert tuned['blind_vises'] == ['V-100-01']


def test_unknown_blind_vise_rejected(session):
    db, accounts, dataset = session
    with pytest.raises(ValueError):
        _make_trial(db, accounts, dataset, blind_vises=['V-999-99'])


def test_duplicate_enqueue_and_non_blind_teardown_rejected(session):
    db, accounts, dataset = session
    trial = _make_trial(db, accounts, dataset, label='边界批次')
    trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    with pytest.raises(HTTPException) as duplicated:
        trials.enqueue_runs(db, trial['id'], TrialRunEnqueue(), accounts['analyst'])
    assert duplicated.value.status_code == 409

    with pytest.raises(ValueError):
        trials.add_teardown(
            db, trial['id'],
            TeardownCreate(reading_id='C-01-01', finding=Finding.FAULT, note='非盲测台钳不应可录'),
            accounts['inspector'],
        )
