import os
import tempfile
import uuid

import pytest
from fastapi.testclient import TestClient

_tmp = tempfile.mkdtemp(prefix='blind-api-')
os.environ.setdefault('DATABASE_URL', f"sqlite:///{os.path.join(_tmp, 'api.db')}")
os.environ.setdefault('SEED_DEMO', 'false')
os.environ.setdefault('ARTIFACT_DIR', _tmp)

from src.main import app  # noqa: E402
from migrations.bootstrap import bootstrap  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.constants.workflow import Role  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.services import execution  # noqa: E402
from src.services.catalog import add_dataset  # noqa: E402
from src.utils.security import hash_password, token_for  # noqa: E402


@pytest.fixture(scope='module')
def client():
    bootstrap()
    suffix = uuid.uuid4().hex[:8]
    with Session.begin() as db:
        tokens = {}
        owner = None
        for role in Role:
            account = Account(email=f'{role.value}-{suffix}@api.local', role=role,
                              password_hash=hash_password('pw-12345678'))
            db.add(account)
            db.flush()
            tokens[role.value] = token_for(account.id)
            if role == Role.ADMIN:
                owner = account.id
        dataset = add_dataset(db, f'api-demo-{suffix}', demo_rows(), owner)
        dataset_id = dataset.id
    headers = {role: {'Authorization': f'Bearer {token}'} for role, token in tokens.items()}
    with TestClient(app) as test_client:
        yield test_client, headers, dataset_id


def _drain():
    while True:
        job = execution.claim()
        if job is None:
            return
        execution.execute(job)


def test_role_permissions_on_trial_creation(client):
    test_client, headers, dataset_id = client
    payload = {'label': '权限盲测', 'dataset_id': dataset_id, 'blind_vises': ['V-100-03']}
    assert test_client.post('/api/trials', json=payload, headers=headers['viewer']).status_code == 403
    assert test_client.post('/api/trials', json=payload, headers=headers['inspector']).status_code == 403
    assert test_client.get('/api/trials', headers=headers['viewer']).status_code == 200


def test_blind_trial_end_to_end(client):
    test_client, headers, dataset_id = client

    created = test_client.post('/api/trials', json={
        'label': f'端到端盲测-{uuid.uuid4().hex[:6]}',
        'dataset_id': dataset_id,
        'blind_vises': ['V-100-03', 'V-150-02'],
    }, headers=headers['analyst'])
    assert created.status_code == 201, created.text
    trial = created.json()
    trial_id = trial['id']
    assert trial['status'] == 'open'

    queued = test_client.post(f'/api/trials/{trial_id}/runs', json={}, headers=headers['analyst'])
    assert queued.status_code == 202
    run_ids = {row['model_key']: row['id'] for row in queued.json()['runs']}
    _drain()

    detail = test_client.get(f'/api/trials/{trial_id}', headers=headers['inspector'])
    assert detail.status_code == 200
    body = detail.json()
    assert body['trial']['status'] == 'locked'
    for model_block in body['models'].values():
        assert model_block['metrics']['candidate_count'] == 5
        assert all(item['vise_id'] not in ('V-100-03', 'V-150-02') for item in model_block['items'])
    assert 'comparison' not in body

    run_detail = test_client.get(f"/api/runs/{run_ids['lof']}", headers=headers['analyst']).json()
    assert 'blind_items' not in run_detail['result']
    assert 'blind_metrics' not in run_detail['result']

    for reading_id, finding in (('C-01-02', 'fault'), ('C-01-06', 'normal')):
        response = test_client.post(f'/api/trials/{trial_id}/teardown', json={
            'reading_id': reading_id, 'finding': finding, 'note': '拆检现场结论',
        }, headers=headers['inspector'])
        assert response.status_code == 201, response.text

    # viewer 不能录拆检。
    forbidden = test_client.post(f'/api/trials/{trial_id}/teardown', json={
        'reading_id': 'C-01-02', 'finding': 'fault', 'note': '越权尝试',
    }, headers=headers['viewer'])
    assert forbidden.status_code == 403

    reveal = test_client.post(f'/api/trials/{trial_id}/reveal', headers=headers['admin'])
    assert reveal.status_code == 200, reveal.text
    comparison = reveal.json()['comparison']
    assert set(comparison['stats']) == {'lof', 'iforest'}
    assert comparison['recommendation'] in ('lof', 'iforest', 'tie')

    fetched = test_client.get(f'/api/trials/{trial_id}/comparison', headers=headers['inspector'])
    assert fetched.status_code == 200
    assert fetched.json() == comparison

    revealed_run = test_client.get(f"/api/runs/{run_ids['lof']}", headers=headers['analyst']).json()
    assert 'blind_items' in revealed_run['result']
    assert 'blind_metrics' in revealed_run['result']


def test_approved_export_available_despite_unfinished_sibling(client):
    test_client, headers, dataset_id = client
    trial = test_client.post('/api/trials', json={
        'label': f'交班导出-{uuid.uuid4().hex[:6]}',
        'dataset_id': dataset_id,
        'blind_vises': ['V-100-04'],
    }, headers=headers['analyst']).json()
    queued = test_client.post(f"/api/trials/{trial['id']}/runs", json={},
                              headers=headers['analyst']).json()['runs']
    lof_id = next(row['id'] for row in queued if row['model_key'] == 'lof')
    iforest_id = next(row['id'] for row in queued if row['model_key'] == 'iforest')

    from src.config.database import Session as DbSession
    from src.constants.workflow import RunStatus
    from src.models.run import Run
    with DbSession.begin() as db:
        db.get(Run, lof_id).status = RunStatus.FAILED
    _drain()

    review = test_client.post(f'/api/runs/{iforest_id}/review', json={
        'decision': 'approved', 'note': '已核对输入、计算和业务建议',
    }, headers=headers['admin'])
    assert review.status_code == 201, review.text

    items = test_client.get(f'/api/runs/{iforest_id}/export/items', headers=headers['viewer'])
    metrics = test_client.get(f'/api/runs/{iforest_id}/export/metrics', headers=headers['viewer'])
    assert items.status_code == 200
    assert metrics.status_code == 200
    assert 'V-100-04' not in items.text
    assert 'blind' not in metrics.text


def test_model_setting_runs_through_api(client):
    test_client, headers, dataset_id = client
    response = test_client.post('/api/runs', json={
        'label': '隔离森林试算', 'dataset_id': dataset_id, 'settings': {'model': 'iforest'},
    }, headers=headers['analyst'])
    assert response.status_code == 202
    run_id = response.json()['id']
    _drain()
    detail = test_client.get(f'/api/runs/{run_id}', headers=headers['analyst']).json()
    assert detail['result']['details']['model'] == 'iforest'

    bad = test_client.post('/api/runs', json={
        'label': '未知模型试算', 'dataset_id': dataset_id, 'settings': {'model': 'magic'},
    }, headers=headers['analyst'])
    assert bad.status_code == 422
