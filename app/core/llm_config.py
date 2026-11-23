"""Independent module settings; the Agnes credential never enters the database."""

import hashlib
import json
import os
from datetime import UTC, datetime

from dotenv import dotenv_values

from app.adapters.agnes import AgnesClient, AgnesConfigurationError, AgnesSettings
from app.config import (
    DOTENV_PATH,
    agnes_base_url,
    agnes_default_model,
)
from app.core.model_budget import (
    OUTPUT_TOKEN_MAX,
    OUTPUT_TOKEN_MIN,
    ModelInputError,
    require_input_budget,
)
from app.core.model_definitions import (
    BOUNDARY,
    JSON_RESPONSE_PROTOCOL,
    MODULE_GUIDANCE,
    MODULES,
    QUESTION_QUALITY_PROTOCOL,
    REFERENCE_CORRECTION_PROTOCOL,
    SOURCE_CHANGE_REVIEW_PROTOCOL,
    THEORY_DESIGN_EVALUATION_PROTOCOL,
)
from app.learning.theory_design_guide import (
    DESIGN_PURPOSES,
    SCOPED_DESIGN_CONTEXT,
    DesignGuide,
    attach_design_guide,
    design_model_input,
    load_design_guide,
    require_design_budget,
)
from app.storage.transactions import transaction

AGNES_API_KEY = "AGNES_API_KEY"


def get_module_config(connection, module):
    definition, guidance = _module_definition(connection, module)
    row = connection.execute("SELECT * FROM llm_module_settings WHERE module=?", (module,)).fetchone()
    value = dict(row) if row else {"module": module, "provider": "agnes", "model": agnes_default_model(),
                                  "prompt": definition["prompt"], "max_tokens": guidance[1]}
    if value["provider"] != "agnes":
        value.update(provider="agnes", model=agnes_default_model())
    purpose, recommended, rationale = guidance
    return {**value, "label": definition["label"], 'purpose': purpose,
            'recommended_tokens': recommended, 'token_rationale': rationale}


def get_module_settings_view(connection, module):
    config = get_module_config(connection, module)
    definition, _ = _module_definition(connection, module)
    return {**config, 'default_prompt': definition['prompt'], 'contract': definition['contract']}


def _module_definition(connection, module):
    if module in MODULES:
        return MODULES[module], MODULE_GUIDANCE[module]
    from app.core.plugin_api import ModelTaskSettings
    from app.core.plugin_runtime import runtime_for
    registry = runtime_for(connection)
    handler = registry.model_tasks.get(module) if registry else None
    settings = getattr(handler, 'settings', None)
    if settings is None:
        raise ValueError('unknown model module or missing declared model settings')
    if not isinstance(settings, ModelTaskSettings):
        raise TypeError('invalid registered model settings')
    return ({name: getattr(settings, name) for name in ('label', 'prompt', 'contract')},
            (settings.purpose, settings.recommended_tokens, settings.token_rationale))


def configured_modules(connection):
    from app.core.plugin_runtime import runtime_for
    registry = runtime_for(connection)
    return tuple(MODULES) + tuple(purpose for purpose in (registry.model_tasks if registry else ())
                                  if purpose not in MODULES)


def save_module_config(connection, module, model, prompt, max_tokens):
    _module_definition(connection, module)
    if not model.strip() or len(model) > 200 or not prompt.strip() or len(prompt) > 16_000 or not OUTPUT_TOKEN_MIN <= max_tokens <= OUTPUT_TOKEN_MAX:
        raise ValueError(f"请填写模型 ID 和提示词，输出上限为 {OUTPUT_TOKEN_MIN}–{OUTPUT_TOKEN_MAX}")
    with transaction(connection):
        connection.execute("INSERT INTO llm_module_settings VALUES (?,?,?,?,?,?) ON CONFLICT(module) "
                           "DO UPDATE SET provider=excluded.provider,model=excluded.model,prompt=excluded.prompt,"
                           "max_tokens=excluded.max_tokens,updated_at=excluded.updated_at",
                           (module, "agnes", model.strip(), prompt, max_tokens, datetime.now(UTC).isoformat()))
    return get_module_config(connection, module)


def normalize_model_settings(connection):
    """Move current editable settings to the only supported model service."""
    with transaction(connection):
        connection.execute(
            "UPDATE llm_module_settings SET provider='agnes',model=?,updated_at=? "
            "WHERE provider!='agnes'",
            (agnes_default_model(), datetime.now(UTC).isoformat()),
        )
        connection.execute("DELETE FROM provider_cooldown WHERE provider!='agnes'")


def secret_value(name):
    if name in os.environ:
        return os.environ[name]
    return dotenv_values(DOTENV_PATH).get(name) or ""


def agnes_configured():
    return bool(secret_value(AGNES_API_KEY))


def client_for_config(config):
    if config.get("provider") != "agnes":
        raise AgnesConfigurationError("这份旧请求使用了已移除的模型服务，请按当前设置重新生成")
    key = secret_value(AGNES_API_KEY)
    if not key:
        raise AgnesConfigurationError(f"请在本机 .env 中配置 {AGNES_API_KEY}")
    return AgnesClient(AgnesSettings(agnes_base_url(), key, config["model"]))


def _insert_request(connection, job_id, module, user_input, config):
    if module in DESIGN_PURPOSES:
        outbound = design_model_input(module, user_input)
        require_design_budget(config['system_prompt'], outbound)
        if outbound is not user_input:
            config = {**config, 'provider_input_json': json.dumps(outbound, ensure_ascii=False)}
    prompt_hash = hashlib.sha256(config["system_prompt"].encode()).hexdigest()
    raw_input = json.dumps(user_input, ensure_ascii=False)
    require_input_budget(user_input)
    connection.execute("INSERT INTO model_request(job_id,module,config_json,input_json,prompt_hash,response_text) VALUES (?,?,?,?,?,NULL)",
                       (job_id, module, json.dumps(config, ensure_ascii=False), raw_input, prompt_hash))
    return dict(connection.execute("SELECT * FROM model_request WHERE job_id=?", (job_id,)).fetchone())


def freeze_request(connection, job_id, module, user_input, config_override=None, *, design_guide=None):
    row = connection.execute("SELECT * FROM model_request WHERE job_id=?", (job_id,)).fetchone()
    if row:
        return dict(row)
    if user_input.get('question_version_id') and 'reference_correction' not in user_input:
        from app.learning.reference_corrections import get_correction
        user_input = {**user_input, 'reference_correction': get_correction(connection, user_input['question_version_id'])}
    if config_override is not None:
        if module == 'theory_design_review':
            if design_guide is None or DesignGuide.from_config(config_override) != design_guide:
                raise ModelInputError('核对需要与原生成请求一致的规范快照')
            return _insert_request(connection, job_id, module, user_input, config_override)
        if module != 'question_quality':
            raise ValueError('frozen config override is only supported for question quality')
        config = {key: value for key, value in config_override.items() if key != 'format_repair'}
        config['generation_provenance'] = {key: user_input.get(key) for key in ('generation_job_id', 'revision_instruction')}
        user_input = {key: value for key, value in user_input.items() if key not in config['generation_provenance']}
        return _insert_request(connection, job_id, module, user_input, config)
    config = get_module_config(connection, module)
    if module == 'interview_feedback' and user_input.get('feedback_format'):
        config['feedback_format'] = user_input['feedback_format']
    definition, _ = _module_definition(connection, module)
    scoped_design = module in DESIGN_PURPOSES and user_input.get('design_context_version') == SCOPED_DESIGN_CONTEXT
    config["system_prompt"] = BOUNDARY + "\n" + config["prompt"]
    if not scoped_design:
        config["system_prompt"] += "\n" + definition["contract"]
    if module == 'question_quality':
        config['generation_provenance'] = {key: user_input.get(key) for key in ('generation_job_id', 'revision_instruction')}
        user_input = {key: value for key, value in user_input.items() if key not in config['generation_provenance']}
        config['system_prompt'] += (QUESTION_QUALITY_PROTOCOL)
    if module == 'source_parsing' and user_input.get('mode') == 'change_review':
        config['system_prompt'] = BOUNDARY + '\n' + config['prompt'] + SOURCE_CHANGE_REVIEW_PROTOCOL
    if module != 'interview_feedback' or config.get('feedback_format'):
        config['response_format'] = {'type': 'json_object'}
        config['system_prompt'] += (JSON_RESPONSE_PROTOCOL)
    if module in {'practice_generation', 'question_quality'}:
        config['system_prompt'] += (REFERENCE_CORRECTION_PROTOCOL)
    if module == 'theory_evaluation' and user_input.get('theory_design_format') == 1:
        config['system_prompt'] += THEORY_DESIGN_EVALUATION_PROTOCOL
    if module in DESIGN_PURPOSES:
        if module == 'theory_design_review' and design_guide is None:
            raise ModelInputError('核对需要本次生成请求的规范快照')
        config = attach_design_guide(config, user_input, design_guide or load_design_guide(), purpose=module)
    return _insert_request(connection, job_id, module, user_input, config)
