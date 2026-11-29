import json
import logging

from sqlalchemy import select, update

from src.config.database import Session
from src.constants.workflow import RunStatus
from src.domain.evaluation import analyze
from src.domain.records import parse_rows
from src.models.dataset import Dataset
from src.models.run import Run
from src.models.trial import BlindTrial
from src.services import trials
from src.services.audit import record


def recover_jobs():
    with Session.begin() as session:
        session.execute(update(Run).where(Run.status == RunStatus.RUNNING).values(status=RunStatus.QUEUED))


def claim():
    with Session.begin() as session:
        run = session.scalar(select(Run).where(Run.status == RunStatus.QUEUED)
                             .order_by(Run.id).limit(1).with_for_update(skip_locked=True))
        if run is None:
            return None
        run.status = RunStatus.RUNNING
        dataset = session.get(Dataset, run.dataset_id)
        trial = session.get(BlindTrial, run.trial_id) if run.trial_id else None
        blind_vises = frozenset(trial.blind_vises) if trial else frozenset()
        record(session, 'run.started', run.id)
        return run.id, dataset.rows, run.settings, blind_vises


def execute(job):
    run_id, rows, settings, blind_vises = job
    result = None
    error_message = None
    try:
        result = analyze(parse_rows(rows), settings, blind_vises)
        if not result['items'] and not result['blind_items']:
            raise ValueError('输入台账未生成可复核条目')
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        result = None
        error_message = str(error)
    except Exception:
        logging.getLogger(__name__).exception('计算运行 %s 失败', run_id)
        result = None
        error_message = '计算遇到内部错误，请检查台账后重试。'
    with Session.begin() as session:
        run = session.get(Run, run_id)
        run.status = RunStatus.FAILED if error_message is not None else RunStatus.COMPLETED
        run.result = result
        run.error = error_message
        record(session, 'run.' + run.status, run.id)
    if error_message is None:
        with Session.begin() as session:
            completed = session.get(Run, run_id)
            trials.lock_completed_run(session, completed)
