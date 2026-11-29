from fastapi import APIRouter

from src.controllers.dependencies import Db, Member, Planner
from src.schemas.runs import RunInfo
from src.schemas.trials import (
    TeardownCreate,
    TeardownInfo,
    TrialCreate,
    TrialInfo,
    TrialRunEnqueue,
)
from src.services import trials

router = APIRouter(prefix='/trials')


@router.get('', response_model=list[TrialInfo])
def list_all(session: Db, actor: Member):
    return trials.list_trials(session, actor)


@router.post('', response_model=TrialInfo, status_code=201)
def create(payload: TrialCreate, session: Db, actor: Planner):
    return trials.create_trial(session, payload, actor)


@router.get('/{trial_id}')
def detail(trial_id: int, session: Db, actor: Member):
    return trials.inspection_view(session, trial_id, actor)


@router.post('/{trial_id}/runs', status_code=202)
def enqueue(trial_id: int, payload: TrialRunEnqueue, session: Db, actor: Planner):
    return trials.enqueue_runs(session, trial_id, payload, actor)


@router.get('/{trial_id}/runs', response_model=list[RunInfo])
def runs(trial_id: int, session: Db, actor: Member):
    return trials.trial_runs(session, trial_id, actor)


@router.post('/runs/{run_id}/retry', response_model=RunInfo, status_code=202)
def retry(run_id: int, session: Db, actor: Planner):
    return trials.retry_run(session, run_id, actor)


@router.get('/{trial_id}/inspection')
def inspection(trial_id: int, session: Db, actor: Member):
    return trials.inspection_view(session, trial_id, actor)


@router.post('/{trial_id}/teardown', response_model=TeardownInfo, status_code=201)
def teardown(trial_id: int, payload: TeardownCreate, session: Db, actor: Member):
    return trials.add_teardown(session, trial_id, payload, actor)


@router.post('/{trial_id}/reveal')
def reveal(trial_id: int, session: Db, actor: Planner):
    trial, snapshot = trials.reveal(session, trial_id, actor)
    return {'trial': trial, 'comparison': snapshot}


@router.get('/{trial_id}/comparison')
def comparison(trial_id: int, session: Db, actor: Member):
    return trials.comparison(session, trial_id, actor)
