import json
import asyncio

import pytest

from models.interview import InterviewGeneration, InterviewModelOutput
from server.routes import history as routes


def test_long_request_and_global_question_indices_are_supported():
    request = InterviewGeneration(exchanges=[{'question': f'问题{i}', 'answer': f'回答{i}'} for i in range(45)])
    output = InterviewModelOutput.model_validate({'question_assessments': [
        {'exchange_index': i, 'status': 'supports', 'reason': '有依据', 'quote': f'回答{i}'}
        for i in range(1, 46)
    ]})
    assert len(request.exchanges) == len(output.question_assessments) == 45


def test_long_review_covers_every_question_then_scores_once(monkeypatch):
    calls = []
    monkeypatch.setattr(routes, 'build_chain', lambda *args: None)

    async def invoke(chain, inputs):
        rows = json.loads(inputs['exchanges_json'])
        calls.append([row['index'] for row in rows])
        if len(rows) == 45:
            return {'dimensions': [{'name': 'delivery', 'score': 8, 'reason': '最后一题提供证据',
                                   'exchange_index': 45, 'quote': '回答45'}]}
        return {'question_assessments': [
            {'exchange_index': row['index'], 'status': 'supports', 'reason': '逐题核对',
             'quote': row['answer'], 'dimension_names': ['delivery']} for row in rows
        ]}

    monkeypatch.setattr(routes, 'invoke_with_retry', invoke)
    rows = [{'index': i, 'kind': 'interviewer', 'question': f'问题{i}', 'answer': f'回答{i}', 'reference': ''}
            for i in range(1, 46)]
    output = asyncio.run(routes._review_interview({}, [], rows))
    assert [len(call) for call in calls] == [20, 20, 5, 45]
    assert [row.exchange_index for row in output.question_assessments] == list(range(1, 46))
    assert output.dimensions[0].exchange_index == 45


def test_incomplete_long_review_cannot_be_saved_as_complete(monkeypatch):
    monkeypatch.setattr(routes, 'build_chain', lambda *args: None)

    async def invoke(chain, inputs):
        return {'question_assessments': []}

    monkeypatch.setattr(routes, 'invoke_with_retry', invoke)
    rows = [{'index': i, 'question': '问题', 'answer': '回答'} for i in range(1, 22)]
    with pytest.raises(ValueError, match='逐题'):
        asyncio.run(routes._review_interview({}, [], rows))
