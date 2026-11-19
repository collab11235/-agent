from copy import deepcopy
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.flywheel import summarize_feedback
from scripts.compare_analysis_versions import compare
from tests.test_compare_analysis_versions import sample_data


def test_summary_deduplicates_and_excludes_new_facts_and_conflicting_labels():
    dataset, _ = sample_data()
    record = dataset['samples'][0]
    batch = {'id': str(uuid4()), 'role': 'Engineer', 'configuration': record['configuration_snapshot'],
             'candidates': [{'candidate_id': 'person-1', 'name': 'Test', 'resume_fingerprint': 'resume-hash'}],
             'analysis_feedback': {'person-1': [record, {**record, 'request_id': 'case-2'},
                 {**record, 'request_id': 'case-3', 'kind': 'new_information', 'expected_status': None}]}}
    result = summarize_feedback([batch])
    assert result['stats'] == {'total': 3, 'pending': 0, 'accepted': 3, 'labeled': 2, 'samples': 1, 'conflicts': 0}
    assert len(result['dataset']['samples']) == 1
    batch['analysis_feedback']['person-1'].append({**record, 'request_id': 'case-4', 'expected_status': 'supported'})
    result = summarize_feedback([batch])
    assert result['stats']['conflicts'] == 1
    assert result['stats']['samples'] == 0
    assert summarize_feedback([batch], 'Different')['stats']['total'] == 0


def test_compare_exposes_regression_even_if_overall_counts_improve():
    dataset, old = sample_data()
    # Same sample gets worse: old is correct, new is not.
    old['candidates'][0]['analysis']['required_checks'][1]['status'] = 'partial'
    new = deepcopy(old)
    new['candidates'][0]['analysis']['required_checks'][1]['status'] = 'supported'
    result = compare(dataset, old, new, 'v1', 'v2')
    assert result['changes'][0]['change'] == 'regressed'
    assert result['changes'][0]['evidence'] == ''
    assert result['regressed'] == 1
    assert not result['sample_check_passed']


def test_review_requires_nonempty_reason():
    from server.routes.history import router
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        url = f'/api/history/{uuid4()}/candidates/{uuid4()}/analysis-feedback/{uuid4()}'
        assert client.put(url, json={'status': 'accepted'}).status_code == 422
        assert client.put(url, json={'status': 'accepted', 'reason': '   '}).status_code == 422


def test_compare_rejects_changed_hard_gates_and_malformed_uploads():
    import pytest
    dataset, batch = sample_data()
    dataset['samples'][0]['configuration_snapshot']['hard_gates'] = ['Certificate']
    changed = deepcopy(batch)
    changed['configuration']['hard_gates'] = []
    with pytest.raises(ValueError):
        compare(dataset, batch, changed, 'v1', 'v2')
    for malformed in ({'samples': [None]}, {'samples': [{}]}):
        with pytest.raises(ValueError):
            compare(malformed, batch, batch, 'v1', 'v2')


def test_import_rejects_another_job_and_inconsistent_label_fields(monkeypatch):
    import pytest
    from server.routes.flywheel import router
    from server.storage import configuration
    monkeypatch.setattr(configuration, 'write', lambda *args: True)
    from core.config import get_settings
    monkeypatch.setattr(get_settings(), 'DATABASE_URL', 'postgresql://unused')
    dataset, batch = sample_data()
    batch['configuration']['job_name'] = 'Job B'
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.post('/api/flywheel/evaluations', json={
            'job': 'Job A', 'baseline_version': 'v1', 'candidate_version': 'v2', 'purpose': 'development',
            'dataset': dataset, 'baseline': batch, 'candidate': batch})
        assert response.status_code == 422
    for patch in ({'kind': 'unknown'}, {'section': 'dimensions', 'expected_status': 'partial'},
                  {'expected_score': 12}):
        altered = deepcopy(dataset)
        altered['samples'][0].update(patch)
        with pytest.raises(ValueError):
            compare(altered, batch, batch, 'v1', 'v2')
