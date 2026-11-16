import hashlib
import json
from datetime import UTC, datetime

import pytest

from app.core import llm_config
from app.core.model_budget import MODEL_INPUT_CHAR_LIMIT, ModelInputError
from app.learning import theory_design_guide as guide


def _job(database, job_id, purpose):
    stamp = datetime.now(UTC).isoformat()
    database.execute(
        "INSERT INTO model_job(id,business_key,purpose,status,created_at,updated_at)"
        " VALUES (?,?,?,'pending',?,?)",
        (job_id, job_id, purpose, stamp, stamp),
    )


def _use_synthetic_modules(monkeypatch):
    original = llm_config._module_definition

    def definition(connection, module):
        if module in guide.DESIGN_PURPOSES:
            return {'label': module, 'prompt': '用户可编辑的提示词', 'contract': '固定输出契约'}, ('用途', 1024, '预算')
        return original(connection, module)

    monkeypatch.setattr(llm_config, '_module_definition', definition)


def test_actual_source_guide_roundtrips_in_frozen_model_request(database, monkeypatch, tmp_path):
    _use_synthetic_modules(monkeypatch)
    purpose = 'theory_question_design'
    _job(database, 'generation', purpose)
    original = llm_config.freeze_request(database, 'generation', purpose, {'source_id': 'design'})
    config = json.loads(original['config_json'])
    text = (guide.PROJECT_ROOT / 'docs' / guide.GUIDE_FILENAME).read_bytes()
    assert config['design_guide_text'].encode('utf-8') == text
    assert config['design_guide_sha256'] == hashlib.sha256(text).hexdigest()
    assert config['system_prompt'].endswith(config['design_guide_text'])
    assert hashlib.sha256(config['system_prompt'].encode()).hexdigest() == original['prompt_hash']

    monkeypatch.setattr(guide, 'PROJECT_ROOT', tmp_path)
    (tmp_path / 'pyproject.toml').touch()
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs' / guide.GUIDE_FILENAME).write_text(
        '版本：2026-11-12。\n\n新规范。\n', encoding='utf-8',
    )
    assert llm_config.freeze_request(database, 'generation', purpose, {}) == original
    _job(database, 'new-generation', purpose)
    new = llm_config.freeze_request(database, 'new-generation', purpose, {'source_id': 'new'})
    assert json.loads(new['config_json'])['design_guide_version'] == '2026-11-12'
    assert original['prompt_hash'] != new['prompt_hash']

    review_purpose = 'theory_design_review'
    _job(database, 'review', review_purpose)
    review = llm_config.freeze_request(database, 'review', review_purpose, {'source_id': 'design'},
                                       design_guide=guide.DesignGuide.from_config(config))
    assert json.loads(review['config_json'])['design_guide_text'] == config['design_guide_text']


def test_installed_resource_without_source_checkout(monkeypatch, tmp_path):
    resource = tmp_path / 'resources'
    resource.mkdir()
    exact = '版本：2026-11-11。\r\n\r\n使用清楚的问法。\r\n'.encode()
    (resource / guide.GUIDE_FILENAME).write_bytes(exact)
    monkeypatch.setattr(guide, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(guide, 'files', lambda _package: tmp_path)
    assert guide.load_design_guide().text.encode('utf-8') == exact


def test_missing_empty_and_oversize_guide_are_explicit_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(guide, 'PROJECT_ROOT', tmp_path)
    (tmp_path / 'pyproject.toml').touch()
    with pytest.raises(ModelInputError, match='找不到'):
        guide.load_design_guide()
    with pytest.raises(ModelInputError, match='缺少'):
        guide.DesignGuide.from_bytes(b'')
    with pytest.raises(ModelInputError, match='大小'):
        guide.DesignGuide.from_bytes(b'a' * (guide.GUIDE_BYTE_LIMIT + 1))


def test_budget_includes_guide_and_rejects_request_before_freezing(database, monkeypatch):
    _use_synthetic_modules(monkeypatch)
    purpose = 'theory_question_design'
    _job(database, 'over-budget', purpose)
    with pytest.raises(ModelInputError, match='超过单次输入预算'):
        llm_config.freeze_request(database, 'over-budget', purpose,
                                  {'source_id': 'design', 'reference': '字' * (MODEL_INPUT_CHAR_LIMIT - 100)})
    assert database.execute("SELECT 1 FROM model_request WHERE job_id='over-budget'").fetchone() is None
