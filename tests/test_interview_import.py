from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.config import get_settings
from core.model_settings import ModelConfig
from server.routes import history as routes


def preview_client(monkeypatch):
    candidate_id = uuid4()
    batch_id = uuid4()
    report = {
        'candidate_id': str(candidate_id), 'file_name': 'sample.docx', 'score': 70,
        'analysis': {
            'fit_score': 70, 'explanation': [], 'report': {
                'summary': 'Sample report',
                'questions': [{'target': 'experience', 'question': '你负责什么？'}],
            },
        },
    }
    monkeypatch.setattr(get_settings(), 'DATABASE_URL', 'postgresql://unused')
    monkeypatch.setattr(routes.history, 'get_batch', lambda key: {'candidates': [report]} if key == batch_id else None)

    def unexpected_save(*args):
        raise AssertionError('Import preview must not write history')

    monkeypatch.setattr(routes.history, 'save_interview_review', unexpected_save)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), f'/api/history/{batch_id}/candidates/{candidate_id}/interview/import'


def test_transcript_preview_preserves_roles_order_and_original_words(monkeypatch):
    client, url = preview_client(monkeypatch)
    with client:
        response = client.post(url, json={'text': '\n'.join([
            '录音转写', '[00:21] 面试官：你负责什么?', '候选人：我负责报表。',
            '主要对接财务。', '面试官：如何验证？', '候选人：用抽样对账。',
            '面试官：能举个例子吗？', '候选人：上周核对了三家门店。',
            '候选人：团队平时发版频繁吗？', '面试官：每两周一次。',
            '说话人3：我参与了。', '面试官：还有哪些事要补充？',
        ])})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['method'] == 'rules'
    assert [(row['kind'], row['question'], row['answer']) for row in body['exchanges']] == [
        ('interviewer', '你负责什么?', '我负责报表。\n主要对接财务。'),
        ('interviewer', '如何验证？', '用抽样对账。'),
        ('interviewer', '能举个例子吗？', '上周核对了三家门店。'),
        ('candidate', '团队平时发版频繁吗？', '每两周一次。'),
    ]
    assert body['exchanges'][0]['matched_question'] == 'personal-0'
    assert body['exchanges'][0]['source'] == '转写第 2–4 行'
    assert body['exchanges'][0]['source_text'] == '[00:21] 面试官：你负责什么?\n候选人：我负责报表。\n主要对接财务。'
    assert all(row['reference'] == '' for row in body['exchanges'])
    assert body['unresolved'] == ['录音转写', '说话人3：我参与了。', '面试官：还有哪些事要补充？']


def test_model_returns_indices_only_and_cannot_override_known_roles(monkeypatch):
    client, url = preview_client(monkeypatch)
    monkeypatch.setattr(routes, 'get_model_config', lambda: ModelConfig('https://example.invalid', 'demo', 'token'))
    monkeypatch.setattr(routes, 'build_chain', lambda *args: None)

    async def classify(chain, inputs):
        return {'turns': [{'index': 0, 'type': 'candidate_question'},
                          {'index': 1, 'type': 'candidate'}, {'index': 2, 'type': 'unknown'}]}

    monkeypatch.setattr(routes, 'invoke_with_retry', classify)
    with client:
        response = client.post(url, json={'text': '面试官：如何对账？\n\n我做抽样。\n存疑。', 'use_model': True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['method'] == 'model'
    assert [(row['kind'], row['answer']) for row in body['exchanges']] == [('interviewer', '我做抽样。')]
    assert body['unresolved'] == ['存疑。']


def test_model_failure_keeps_ambiguous_text_in_preview(monkeypatch):
    client, url = preview_client(monkeypatch)
    monkeypatch.setattr(routes, 'get_model_config', lambda: ModelConfig('https://example.invalid', 'demo', ''))
    with client:
        response = client.post(url, json={'text': '如何对账？\n我做抽样。', 'use_model': True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['method'] == 'rules'
    assert not body['exchanges']
    assert body['unresolved'] == ['如何对账？', '我做抽样。']
    assert body['warning']


def test_model_adds_new_exchanges_without_extending_rule_answers(monkeypatch):
    client, url = preview_client(monkeypatch)
    monkeypatch.setattr(routes, 'get_model_config', lambda: ModelConfig('https://example.invalid', 'demo', 'token'))
    monkeypatch.setattr(routes, 'build_chain', lambda *args: None)

    async def classify(chain, inputs):
        return {'turns': [{'index': 2, 'type': 'candidate'}, {'index': 3, 'type': 'interviewer_question'},
                          {'index': 4, 'type': 'candidate'}]}

    monkeypatch.setattr(routes, 'invoke_with_retry', classify)
    text = '[面试官] 你负责什么\n[候选人] 我负责报表。\n\n旁白：音频不清。\n怎么核对？\n我做抽样。'
    with client:
        response = client.post(url, json={'text': text, 'use_model': True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['method'] == 'model'
    assert [row['answer'] for row in body['exchanges']] == ['我负责报表。', '我做抽样。']
    assert body['unresolved'] == ['旁白：音频不清。']
