import os
import sys
import tempfile
import uuid

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_tmp = tempfile.mkdtemp(prefix='blind-trial-')
os.environ.setdefault('DATABASE_URL', f"sqlite:///{os.path.join(_tmp, 'test.db')}")
os.environ.setdefault('SEED_DEMO', 'false')
os.environ.setdefault('ARTIFACT_DIR', _tmp)

from migrations.bootstrap import bootstrap  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.constants.workflow import Role  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.models.dataset import Dataset  # noqa: E402
from src.services.catalog import add_dataset  # noqa: E402
from src.utils.security import hash_password  # noqa: E402


@pytest.fixture()
def session():
    bootstrap()
    with Session.begin() as db:
        accounts = {}
        for role in Role:
            account = Account(email=f'{role.value}-{uuid.uuid4()}@test.local', role=role,
                              password_hash=hash_password('pw-12345678'))
            db.add(account)
            db.flush()
            accounts[role.value] = account
        dataset = add_dataset(db, f'demo-{uuid.uuid4()}', demo_rows(), accounts['admin'].id)
        db.flush()
        account_ids = {role: account.id for role, account in accounts.items()}
        dataset_id = dataset.id
    with Session() as db:
        reloaded = {role: db.get(Account, account_id) for role, account_id in account_ids.items()}
        yield db, reloaded, db.get(Dataset, dataset_id)
