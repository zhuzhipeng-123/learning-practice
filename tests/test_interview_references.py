import base64
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.learning.interview import add_turn, start_session
from app.main import app
from app.plugins.knowledge_interview.interview_answers import generate_reference, view_reference
from tests.test_practice_review import make_plan, seed_question


def reference_fixture(database, text='', materials=None):
    seed_question(database, 'theory')
    task = make_plan(database, 'theory')
    database.execute('UPDATE question_version SET reference_text=? WHERE id=?',
                     (text, task['question_version_id']))
    database.execute('UPDATE version_resources SET materials_json=? WHERE version_id=?',
                     (json.dumps(materials or []), task['question_version_id']))
    database.commit()
    return start_session(database, task['id'], datetime.now(UTC)), task


def image_record(database, role='reference'):
    data = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a2ioAAAAASUVORK5CYII=')
    digest = hashlib.sha256(data).hexdigest()
    root = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent / 'media'
    root.mkdir(exist_ok=True)
    (root / (digest + '.png')).write_bytes(data)
    return {'kind': 'media', 'role': role, 'block_id': 'reference-image', 'status': 'complete',
            'path': digest + '.png', 'sha256': digest}


def no_model(*args, **kwargs):
    pytest.fail('Stored material must never trigger reference generation')


@pytest.mark.parametrize('text,asset,expected', [
    ('Answer', True, 'text_and_materials'), ('Answer', False, 'text_only'),
    ('  ', True, 'materials_only'), ('', 'missing', 'incomplete'), ('  ', False, 'absent'),
])
def test_interview_reference_states_use_frozen_text_and_materials(database, text, asset, expected):
    materials = [image_record(database)] if asset else []
    if asset == 'missing':
        materials[0]['path'] = 'missing.png'
    session, task = reference_fixture(database, text, materials)
    result = view_reference(database, session)
    assert result['reference_state'] == expected
    assert result['available'] == (expected != 'absent')
    assert result['can_generate'] is False  # Feishu originals must be repaired at their source.
    if expected != 'absent':
        assert result['question_version_id'] == task['question_version_id']
        assert generate_reference(database, session, client=SimpleNamespace(complete=no_model))['reference_state'] == expected
        assert database.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] >= 1
    else:
        assert database.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        assert generate_reference(database, session, client=SimpleNamespace(complete=no_model))['reference_state'] == 'absent'
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['table', 'sheet'])
def test_material_only_table_and_sheet_are_viewable(database, kind):
    if kind == 'table':
        structure = {'schema': 'grid-v1', 'rows': 1, 'columns': 1,
                     'cells': [{'row': 0, 'column': 0, 'content': [{'kind': 'text', 'text': '42'}]}]}
        digest = hashlib.sha256(json.dumps(structure, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        record = {'kind': kind, 'role': 'reference', 'block_id': 'table', 'status': 'complete',
                  'structure': structure, 'sha256': digest}
    else:
        text = 'answer\n42'
        digest = hashlib.sha256(text.encode()).hexdigest()
        root = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent / 'media'
        root.mkdir(exist_ok=True)
        (root / (digest + '.csv')).write_bytes(text.encode('utf-8'))
        record = {'kind': kind, 'role': 'reference', 'block_id': 'sheet', 'status': 'complete',
                  'path': digest + '.csv', 'sha256': digest, 'text': text}
    session, _ = reference_fixture(database, materials=[record])
    value = view_reference(database, session)
    assert value['reference_state'] == 'materials_only'
    assert value['materials'][0]['status'] == 'complete'
    assert not value['can_generate']


@pytest.mark.parametrize('failure', ['corrupt', 'missing-node', 'wrong-role', 'pending'])
def test_reference_material_gaps_do_not_fall_back_to_generation(database, failure):
    record = image_record(database)
    nodes = [{'kind': 'media', 'block_id': record['block_id']}]
    ordered = {'kind': 'ordered_content', 'role': 'reference', 'status': 'complete', 'nodes': nodes,
               'sha256': hashlib.sha256(json.dumps(nodes, sort_keys=True).encode()).hexdigest()}
    records = [record, ordered]
    if failure == 'corrupt':
        root = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent / 'media'
        (root / record['path']).write_bytes(b'corrupt')
    elif failure == 'missing-node':
        records = [ordered]
    elif failure == 'wrong-role':
        record['role'] = 'prompt'
    else:
        record['status'] = 'pending'
    session, _ = reference_fixture(database, materials=records)
    value = generate_reference(database, session, client=SimpleNamespace(complete=no_model))
    assert value['reference_state'] == 'incomplete'
    assert value['gaps'] and not value['can_generate']
    assert all(item.get('role') == 'reference' for item in value['materials'])
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


def test_followup_absence_does_not_borrow_main_question_materials(database):
    session, _ = reference_fixture(database, materials=[image_record(database)])
    turn = add_turn(database, session, 'assistant', 'A legacy follow-up?', datetime.now(UTC))
    value = view_reference(database, session, turn)
    assert value['reference_state'] == 'absent' and value['can_generate']
    assert not value['available'] and not value['materials']
    assert database.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0


@pytest.mark.parametrize('field,value', [('kind', []), ('block_id', []), ('sha256', []), ('path', '\x00')])
def test_malformed_reference_record_stays_incomplete_without_generation(database, field, value):
    record = image_record(database)
    record[field] = value
    session, _ = reference_fixture(database, materials=[record])
    result = generate_reference(database, session, client=SimpleNamespace(complete=no_model))
    assert result['reference_state'] == 'incomplete' and result['gaps']
    assert not result['can_generate']


def test_malformed_ordered_reference_node_stays_incomplete(database):
    nodes = [{'kind': ['media'], 'block_id': 'image'}]
    ordered = {'kind': 'ordered_content', 'role': 'reference', 'status': 'complete', 'nodes': nodes,
               'sha256': hashlib.sha256(json.dumps(nodes, sort_keys=True).encode()).hexdigest()}
    session, _ = reference_fixture(database, materials=[ordered])
    result = generate_reference(database, session, client=SimpleNamespace(complete=no_model))
    assert result['reference_state'] == 'incomplete' and result['gaps']
    assert not result['can_generate']


def test_legacy_path_only_reference_remains_viewable_with_integrity_notice(database):
    record = image_record(database)
    record.pop('kind')
    record.pop('sha256')
    session, _ = reference_fixture(database, materials=[record])
    result = view_reference(database, session)
    assert result['available'] and result['reference_state'] == 'incomplete'
    assert result['materials'][0]['status'] == 'complete'
    assert any('摘要' in gap for gap in result['gaps'])


def test_material_only_reference_api_records_exposure_and_serves_frozen_image(monkeypatch):
    from app.storage.database import connect_database

    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        with connect_database(app.state.database_path) as database:
            record = image_record(database)
            session, task = reference_fixture(database, materials=[record])
        url = f"/api/questions/{task['question_id']}/versions/{task['question_version_id']}/materials/{record['block_id']}"
        assert client.get(url).status_code == 403
        headers = {'X-Requested-With': 'learning-practice'}
        first = client.post(f'/api/interviews/{session}/reference', json={}, headers=headers)
        assert first.status_code == 200 and first.json()['reference_state'] == 'materials_only'
        assert client.get(url).status_code == 200
        again = client.post(f'/api/interviews/{session}/reference/generate', json={}, headers=headers)
        assert again.status_code == 200 and again.json()['reference_state'] == 'materials_only'
