"""Manual experience boxes and immutable confirmed versions, with synthetic data only."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.exports import ExportError, export_learning_data, verify_export
from app.core.idempotency import IdempotencyConflictError
from app.main import app
from app.plugins.career.attachments import registered_original, store_default, store_upload
from app.plugins.career.errors import CareerConflict, CareerError
from app.plugins.career.profiles import (
    activate_resume,
    archive_experience,
    confirm_experiences,
    profile_metadata,
    read_confirmed_context,
    save_experience,
)
from app.storage.database import connect_database, initialize_database
from app.storage.migrations import CURRENT_VERSION, migrate
from app.storage.ownership_schema import CAREER_DOSSIER_TABLES, CAREER_PROFILE_TABLES
from scripts.restore_backup import restore_backup

HEADERS={'X-Requested-With':'learning-practice','Idempotency-Key':'career-http'}
PDF=b'%PDF-1.7\nSynthetic original only; intentionally no extraction or parsing.'


def values(kind='project', *, title='Synthetic Agent project', content='I implemented a bounded tool workflow.', **extra):
    return {'kind':kind,'section_label':'科研经历' if kind=='custom' else '', 'title':title,'organization':'',
            'role':'','period':'','content':content,'sort_order':0,**extra}


def saved(db,kind='project',key='card',**extra):
    return save_experience(db,values(kind,**extra),key)['experience']


def confirmed(db,key='confirm'):
    state=profile_metadata(db)
    return confirm_experiences(db,state['profile']['revision'],state['experience_hash'],key)


def upload(db,content=PDF,key='upload',name='synthetic.pdf'):
    revision=profile_metadata(db)['profile']['revision']
    return store_upload(db,content,name,revision,key,hashlib.sha256(content).hexdigest())


def test_project_internship_and_custom_cards_have_stable_independent_identity(database):
    project=saved(database)
    internship=saved(database,'internship','internship',title='Synthetic internship',content='I owned one experiment.')
    custom=saved(database,'custom','custom',title='Synthetic research',content='I compared two baselines.')
    state=profile_metadata(database)
    assert len(state['experiences'])==3 and len({row['id'] for row in state['experiences']})==3
    assert {row['section_label'] for row in state['experiences']}=={'项目经历','实习经历','科研经历'}
    assert internship['id']!=project['id']!=custom['id']
    assert database.execute('SELECT count(*) FROM model_job').fetchone()[0]==0


def test_snapshot_preserves_exact_manual_text_spans_and_later_edits_do_not_change_it(database):
    row=saved(database,content='  Genuine frozen text.\nSecond line.  ',organization='Synthetic org',role='Student',period='2026')
    first=confirmed(database)
    frozen=read_confirmed_context(database,first['version_id'])
    item=frozen['experiences'][0]
    assert frozen['origin']=='本人填写'
    assert frozen['text'][item['content_span']['start']:item['content_span']['end']]==row['content']
    save_experience(database,values(content='Later edit'), 'edit',experience_id=row['id'],expected_revision=1)
    assert read_confirmed_context(database,first['version_id'])==frozen
    assert profile_metadata(database)['has_unconfirmed_changes']
    second=confirmed(database,'confirm-new')
    assert second['version_id']!=first['version_id']
    assert read_confirmed_context(database,second['version_id'])['parent_version_id']==first['version_id']


def test_old_create_and_update_receipts_never_overwrite_a_newer_card(database):
    first=save_experience(database,values(),'create-key')
    identifier=first['experience']['id']
    second=save_experience(database,values(content='Second'),'second-key',experience_id=identifier,expected_revision=1)
    third=save_experience(database,values(content='Third'),'third-key',experience_id=identifier,expected_revision=2)
    assert save_experience(database,values(),'create-key')==first
    assert save_experience(database,values(content='Second'),'second-key',experience_id=identifier,expected_revision=1)==second
    assert profile_metadata(database)['experiences'][0]==third['experience']
    with pytest.raises(IdempotencyConflictError):
        save_experience(database,values(content='Different payload'),'create-key')


def test_card_conflict_has_no_partial_profile_or_receipt_write(database):
    row=saved(database)
    save_experience(database,values(content='Other tab'),'other-tab',experience_id=row['id'],expected_revision=1)
    before=list(database.iterdump())
    with pytest.raises(CareerConflict):
        save_experience(database,values(content='Stale draft'),'stale',experience_id=row['id'],expected_revision=1)
    assert list(database.iterdump())==before
    with pytest.raises(CareerError):
        store_upload(database,PDF,'synthetic.pdf',1,'wrong-hash','0'*64)
    assert list(database.iterdump())==before


def test_snapshot_conflict_and_old_success_recovery_preserve_current_selection(database):
    row=saved(database)
    state=profile_metadata(database)
    first=confirmed(database)
    save_experience(database,values(content='Another revision'),'edit',experience_id=row['id'],expected_revision=1)
    second=confirmed(database,'second-confirm')
    assert confirm_experiences(database,state['profile']['revision'],state['experience_hash'],'confirm')==first
    assert profile_metadata(database)['profile']['current_resume_version_id']==second['version_id']
    before=list(database.iterdump())
    with pytest.raises(CareerConflict):
        confirm_experiences(database,state['profile']['revision'],state['experience_hash'],'stale-confirm')
    assert list(database.iterdump())==before


def test_activate_old_version_only_changes_pointer_and_frozen_receipt_cannot_reactivate_it(database):
    row=saved(database)
    first=confirmed(database)
    save_experience(database,values(content='Current card contents'),'edit',experience_id=row['id'],expected_revision=1)
    second=confirmed(database,'second-confirm')
    state=profile_metadata(database)
    selected=activate_resume(database,first['version_id'],state['profile']['revision'],'activate-old')
    activate_resume(database,second['version_id'],selected['profile_revision'],'activate-new')
    assert activate_resume(database,first['version_id'],state['profile']['revision'],'activate-old')==selected
    final=profile_metadata(database)
    assert final['profile']['current_resume_version_id']==second['version_id']
    assert final['experiences'][0]['content']=='Current card contents'


def test_archive_and_restore_preserve_card_snapshot_and_old_receipt(database):
    row=saved(database)
    version=confirmed(database)
    result=archive_experience(database,row['id'],1,True,'archive')
    assert not profile_metadata(database)['experiences'] and profile_metadata(database)['archive_total']==1
    archive_experience(database,row['id'],2,False,'restore')
    assert archive_experience(database,row['id'],1,True,'archive')==result
    assert profile_metadata(database)['experiences'][0]['id']==row['id']
    assert read_confirmed_context(database,version['version_id'])['experiences'][0]['id']==row['id']


@pytest.mark.parametrize('mutation',[
    "UPDATE resume_version SET text='rewritten'",'DELETE FROM resume_version',
    'INSERT OR REPLACE INTO resume_version SELECT * FROM resume_version',
    'INSERT OR REPLACE INTO career_experience SELECT * FROM career_experience',
    'DELETE FROM career_experience','DELETE FROM career_profile',
])
def test_confirmed_versions_and_stable_cards_have_database_guards(database,mutation):
    saved(database)
    confirmed(database)
    with pytest.raises(sqlite3.IntegrityError):
        database.execute(mutation)
    database.rollback()


def test_empty_and_oversized_confirmation_do_not_publish_or_change_pointer(database):
    state=profile_metadata(database)
    with pytest.raises(CareerError):
        confirm_experiences(database,0,state['experience_hash'],'empty')
    for index in range(6):
        saved(database,key='large-'+str(index),content='x'*20000)
    before=list(database.iterdump())
    with pytest.raises(CareerError):
        confirmed(database)
    assert list(database.iterdump())==before
    assert database.execute('SELECT count(*) FROM resume_version').fetchone()[0]==0


def test_metadata_and_versions_are_query_only_and_never_write_learning_facts(database):
    saved(database)
    version=confirmed(database)
    database.commit()
    before=list(database.iterdump())
    database.execute('PRAGMA query_only=ON')
    assert profile_metadata(database)['current']['id']==version['version_id']
    assert read_confirmed_context(database,version['version_id'])['text']
    assert list(database.iterdump())==before
    database.execute('PRAGMA query_only=OFF')


def test_original_is_optional_and_only_stored_as_frozen_bytes_without_a_parser(database):
    saved(database)
    first=confirmed(database)
    assert read_confirmed_context(database,first['version_id'])['asset_id'] is None
    result=upload(database)
    path,name=registered_original(database)
    assert path.read_bytes()==PDF and name=='synthetic.pdf'
    assert database.execute('SELECT count(*) FROM plugin_asset').fetchone()[0]==1
    same=upload(database,key='same-file')
    assert same['asset_id']==result['asset_id']
    assert database.execute('SELECT count(*) FROM plugin_asset').fetchone()[0]==1
    assert database.execute('SELECT count(*) FROM model_job').fetchone()[0]==0
    assert not database.execute("SELECT 1 FROM sqlite_master WHERE name='career_import'").fetchone()
    assert not (Path(__file__).resolve().parents[1]/'app/plugins/career/pdf_worker.py').exists()


def test_default_original_replay_never_reads_a_later_replaced_default_file(database,tmp_path,monkeypatch):
    original=tmp_path/'synthetic.pdf'
    original.write_bytes(PDF)
    config=tmp_path/'career.json'
    config.write_text(json.dumps({'schema_version':1,'default_resume_path':str(original)}),encoding='utf-8')
    monkeypatch.setenv('LEARNING_CAREER_CONFIG',str(config))
    first=store_default(database,0,'default-original')
    original.write_bytes(b'%PDF-1.7\nLater replacement')
    original.unlink()
    assert store_default(database,0,'default-original')==first
    assert registered_original(database)[0].read_bytes()==PDF
    assert str(original) not in '\n'.join(database.iterdump())


def test_original_cannot_be_replaced_and_mismatched_upload_has_zero_writes(database):
    upload(database)
    before=list(database.iterdump())
    with pytest.raises(CareerConflict):
        upload(database,b'%PDF-1.7\nDifferent file',key='different')
    assert list(database.iterdump())==before


@pytest.mark.parametrize('name',['../escape.pdf','C:/private/source.pdf','folder\\file.pdf'])
def test_upload_name_never_accepts_a_server_or_traversal_path(database,name):
    before=list(database.iterdump())
    with pytest.raises(CareerError):
        upload(database,name=name)
    assert list(database.iterdump())==before


@pytest.mark.parametrize('mode',['invalid','empty','oversized'])
def test_original_storage_limits_fail_without_a_registered_asset(database,mode):
    content={'invalid':b'not a PDF','empty':b''}.get(mode)
    if mode=='oversized':
        content=b'%PDF-'+b'x'*(20*1024*1024)
    before=list(database.iterdump())
    with pytest.raises(CareerError):
        upload(database,content)
    assert list(database.iterdump())==before


def test_optional_original_corruption_does_not_overwrite_bytes_or_allow_good_backup_replacement(database,tmp_path):
    upload(database)
    archive=export_learning_data(database,tmp_path/'original.zip',tmp_path/'media')
    old=archive.read_bytes()
    path,_=registered_original(database)
    path.write_bytes(b'changed')
    with pytest.raises(CareerError):
        registered_original(database)
    with pytest.raises(ExportError):
        export_learning_data(database,archive,tmp_path/'media')
    assert archive.read_bytes()==old


def test_all_manual_versions_cards_receipts_and_original_round_trip_in_full_backup(database,tmp_path,monkeypatch):
    upload(database)
    first=saved(database)
    old=confirmed(database)
    saved(database,'internship','internship',title='Synthetic internship')
    latest=confirmed(database,'latest')
    archive_experience(database,first['id'],1,True,'archive')
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career'")
    database.commit()
    before={table:[tuple(row) for row in database.execute(f'SELECT * FROM {table} ORDER BY rowid')]
            for table in (*CAREER_PROFILE_TABLES,'plugin_asset','idempotency_record','question','attempt')}
    archive=export_learning_data(database,tmp_path/'complete.zip',tmp_path/'media')
    assert verify_export(archive,tmp_path/'verified')['asset_count']==1
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'active-elsewhere'))
    restore_backup(archive,tmp_path/'restored')
    with closing(connect_database(tmp_path/'restored/learning.db')) as restored:
        for table,rows in before.items():
            assert [tuple(row) for row in restored.execute(f'SELECT * FROM {table} ORDER BY rowid')]==rows
        assert read_confirmed_context(restored,old['version_id'])['experiences'][0]['id']==first['id']
        assert read_confirmed_context(restored,latest['version_id'])['experiences']
        assert registered_original(restored)[0].read_bytes()==PDF


def test_v24_migration_keeps_all_existing_rows_and_registers_three_career_tables(tmp_path,monkeypatch):
    db=connect_database(tmp_path/'v24.db')
    with monkeypatch.context() as historical:
        historical.setattr('app.storage.migrations.CURRENT_VERSION',24)
        initialize_database(db)
    tables=[row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    before={table:[tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
            for table in tables if table not in {'plugin_registry','schema_version'}}
    migrate(db)
    assert db.execute('SELECT max(version) FROM schema_version').fetchone()[0]==CURRENT_VERSION
    for table,rows in before.items():
        assert [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]==rows
    owner=json.loads(db.execute("SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id='career'").fetchone()[0])
    assert set(owner['owns_tables'])==CAREER_PROFILE_TABLES|CAREER_DOSSIER_TABLES and owner['asset_prefixes']==['career/assets']
    db.close()


def test_http_empty_page_has_project_internship_boxes_and_creates_nothing(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'http'))
    with TestClient(app) as client:
        db=connect_database(app.state.database_path)
        before=list(db.iterdump())
        page=client.get('/career')
        assert page.status_code==200 and page.headers['cache-control']=='no-store'
        assert '项目经历' in page.text and '实习经历' in page.text and '其他经历' in page.text
        assert 'PDF解析' not in page.text and '只需存一次，不解析' in page.text
        assert client.get('/api/career').json()['experiences']==[]
        assert list(db.iterdump())==before
        db.close()


def test_http_manual_save_confirm_conflict_and_original_upload(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'http'))
    with TestClient(app) as client:
        row=client.post('/api/career/experiences',headers=HEADERS,json=values('internship')).json()['experience']
        state=client.get('/api/career').json()
        body={'expected_revision':state['profile']['revision'],'expected_experience_hash':state['experience_hash']}
        version=client.post('/api/career/resumes',headers={**HEADERS,'Idempotency-Key':'snapshot-http'},json=body)
        assert version.status_code==200,version.text
        assert client.get('/api/career/resumes/'+version.json()['version_id']).json()['origin']=='本人填写'
        stale=client.patch('/api/career/experiences/'+row['id'],headers={**HEADERS,'Idempotency-Key':'stale-http'},json={**values('internship'),'expected_revision':0})
        assert stale.status_code==422
        path='/api/career/resume-file/upload?filename=synthetic.pdf&expected_revision='+str(state['profile']['revision']+1)
        upload_headers={**HEADERS,'Idempotency-Key':'upload-http','Content-Type':'application/pdf','X-File-SHA256':hashlib.sha256(PDF).hexdigest()}
        result=client.post(path,headers=upload_headers,content=PDF)
        assert result.status_code==200,result.text
        assert client.get('/api/career/resume-file').content==PDF
        assert client.get('/api/career/resume-file/requests/upload-http').json()==result.json()
        forbidden=client.post('/api/career/resume-file/default',headers=HEADERS,json={'expected_revision':3,'path':'C:/forbidden.pdf'})
        assert forbidden.status_code==422


def test_http_upload_stream_cap_rejects_without_creating_assets(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'http'))
    with TestClient(app) as client:
        response=client.post('/api/career/resume-file/upload?filename=large.pdf&expected_revision=0',
                             headers={**HEADERS,'X-File-SHA256':'0'*64},content=(b'x'*1024*1024 for _ in range(21)))
        assert response.status_code==413
        with closing(connect_database(app.state.database_path)) as db:
            assert db.execute('SELECT count(*) FROM plugin_asset').fetchone()[0]==0


def test_http_domain_errors_keep_status_after_each_lifespan_and_never_write(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'domain-http'))
    for run in range(2):
        with TestClient(app) as client:
            row=client.post('/api/career/experiences',headers={**HEADERS,'Idempotency-Key':f'create-{run}'},json=values()).json()['experience']
            with closing(connect_database(app.state.database_path)) as db: before=list(db.iterdump())
            conflict=client.patch('/api/career/experiences/'+row['id'],headers={**HEADERS,'Idempotency-Key':f'stale-{run}'},json={**values(),'expected_revision':2})
            assert conflict.status_code==409 and conflict.json()['request_state']=='failed'
            assert '重读' in conflict.json()['detail']
            invalid=client.post('/api/career/experiences',headers={**HEADERS,'Idempotency-Key':f'invalid-{run}'},json=values(content='   '))
            assert invalid.status_code==422 and invalid.json()['request_state']=='failed'
            with closing(connect_database(app.state.database_path)) as db: assert list(db.iterdump())==before
