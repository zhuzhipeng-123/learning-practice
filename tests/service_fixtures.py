"""Shared synthetic test fixtures; no test-module imports."""

import json
from types import SimpleNamespace
from typing import Any

from app.adapters.lark_cli import LarkCliResult
from tests.source_fixtures import heading, text_block


class FakeClient:
    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = replies

    def run_read(self, arguments: list[str]) -> LarkCliResult:
        return LarkCliResult(data=self.replies.pop(0), identity="bot")


DOCX = 'https://team.feishu.cn/docx/RootDoc'


WIKI = 'https://team.feishu.cn/wiki/RootNode'


class SourceClient:
    def __init__(self, *, partial=False):
        self.partial = partial

    def run_read(self, args):
        if args[:2] == ['drive', '+inspect']:
            return SimpleNamespace(data={'type': 'docx', 'token': 'RootDoc'})
        if args[:2] == ['wiki', '+node-get']:
            return SimpleNamespace(data=self._node('RootNode', 'RootDoc', True))
        if args[:2] == ['wiki', '+node-list']:
            return SimpleNamespace(data={'nodes': [self._node('ChildNode', 'ChildDoc', False, 'RootNode')],
                                         'has_more': self.partial, 'page_token': 'same' if self.partial else None})
        if args[:2] == ['api', 'GET']:
            document = args[2].split('/')[5]
            if args[2].endswith('/blocks'):
                blocks = [heading('module-' + document, 2, 'Topic ' + document),
                          heading('question-' + document, 3, 'Explain ' + document + '?'),
                          text_block('answer-' + document, 'Because ' + document + ' works.')]
                return SimpleNamespace(data={'items': blocks, 'has_more': False})
            return SimpleNamespace(data={'document': {'revision_id': 1}})
        raise AssertionError(args)

    @staticmethod
    def _node(token, document, has_child, parent=''):
        return {'node_token': token, 'parent_node_token': parent, 'space_id': 'space',
                'obj_token': document, 'obj_type': 'docx', 'title': token, 'has_child': has_child}


class TableMedia:
    def download_media(self, token, output, identity):
        output.write_bytes(b'\x89PNG\r\n\x1a\ncell-image')


class BrokenTableMedia:
    def download_media(self, token, output, identity):
        output.write_bytes(b'not-an-image')


class TableSheet:
    def run_read(self, args):
        if args[1] == '+workbook-info':
            return SimpleNamespace(data={
                'sheets': [{'sheet_id': 'sheet', 'row_count': 2, 'column_count': 2}],
            })
        return SimpleNamespace(data={
            'has_more': False,
            'annotated_csv': 'name,value\nlatency,42',
        })


class TableResources(TableMedia, TableSheet):
    pass


def model_reply(messages, **kwargs):
    context = json.loads(messages[1]['content'])
    assert kwargs['max_tokens'] == 6144
    return SimpleNamespace(content=json.dumps({'questions': [
        {'base_question_id': q['id'], 'prompt': '新的约束下如何求解？' + q['prompt'],
         'reference_text': '先检查边界，再给出解法并说明复杂度。'} for q in context['questions']]}), model='fake')
