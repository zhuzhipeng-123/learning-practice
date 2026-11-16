from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.learning.learning_clock import local_today
from app.main import app
from app.storage.database import connect_database
from tests.practice_fixtures import seed_pool


@pytest.mark.parametrize('percent', [0,50,100,-1,101,12.5,'40',True])
def test_ratio_api_validation_persistence_and_reload(percent,monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as db:
            seed_pool(db,30,'code',15)
        body={'plan_date':local_today().isoformat(),'code_target':8,'theory_target':0,
              'fresh_batch':True,'expected_batch':'','old_percent':percent}
        headers={'X-Requested-With':'learning-practice','Idempotency-Key':'ratio-api'}
        response=client.post('/api/plans',headers=headers,json=body)
        valid=type(percent) is int and 0<=percent<=100
        assert response.status_code==(200 if valid else 422),response.text
        with closing(connect_database(app.state.database_path)) as db:
            assert db.execute('SELECT COUNT(*) FROM task').fetchone()[0]==(8 if valid else 0)
        if valid:
            result=response.json()
            assert result['old_percent']==percent
            assert result['composition']['old']==8*percent//100
            assert client.post('/api/plans',headers=headers,json=body).json()==result
            page=client.get('/')
            assert f'id="old-percent" type="number" min="0" max="100" step="1" value="{percent}"' in page.text
            assert '旧题比例（到期复习题） · 自己配置' in page.text
