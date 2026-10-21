from app.core.model_jobs import ModelJobError


def validate_pair(value, question_field='question', question_limit=4000):
    if not isinstance(value, dict):
        raise ModelJobError('模型没有返回成对的问题和参考答案，请重试')
    for field, limit in ((question_field, question_limit), ('reference_text', 20000)):
        if not isinstance(value.get(field), str) or not 5 <= len(value[field].strip()) <= limit:
            raise ModelJobError('模型缺少完整问题或对应参考答案，本次没有创建题目，请重试')
    return value
