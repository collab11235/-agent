"""Actual feedback and reproducible version evaluations for the workbench."""
import json
from datetime import datetime, timezone
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from scripts.compare_analysis_versions import compare
from server.flywheel import summarize_feedback
from server.routes.history import _access, REPORT_HEADERS
from server.storage import configuration, history

router = APIRouter(prefix='/api/flywheel', tags=['flywheel'])


@router.get('')
def overview(response: Response, job: str = ''):
    response.headers['Cache-Control'] = 'no-store'
    result = summarize_feedback(_access(history.list_candidate_batches), job)
    result.pop('dataset')
    result['evaluations'] = sorted(
        [value for value in _access(configuration.load_all, 'version_evaluations').values()
         if not job or value.get('job') == job], key=lambda r: r['created_at'], reverse=True)
    return result


@router.get('/dataset')
def dataset(job: str = ''):
    result = summarize_feedback(_access(history.list_candidate_batches), job)
    return Response(json.dumps(result['dataset'], ensure_ascii=False, indent=2), media_type='application/json',
                    headers={**REPORT_HEADERS, 'Content-Disposition': 'attachment; filename="feedback-dataset.json"'})


class VersionEvaluation(BaseModel):
    job: str = Field(min_length=1, max_length=150)
    baseline_version: str = Field(min_length=1, max_length=80)
    candidate_version: str = Field(min_length=1, max_length=80)
    purpose: Literal['development', 'holdout']
    dataset: dict
    baseline: dict
    candidate: dict


@router.post('/evaluations')
def evaluate(request: VersionEvaluation):
    if len(request.model_dump_json()) > 8_000_000:
        raise HTTPException(413, '评估数据超过 8 MB，请减少样本后重试。')
    try:
        result = compare(request.dataset, request.baseline, request.candidate,
                         request.baseline_version, request.candidate_version)
        snapshots = [request.baseline.get('configuration', {}), request.candidate.get('configuration', {})]
        snapshots.extend(s.get('configuration_snapshot', {}) for s in request.dataset['samples'])
        if any(s.get('job_name') and s['job_name'] != request.job for s in snapshots):
            raise ValueError('Imported data belongs to another job')
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(422, '评估数据无效，请检查样本标签、岗位标准和结果文件。') from exc
    result.update(id=str(uuid4()), job=request.job, purpose=request.purpose,
                  created_at=datetime.now(timezone.utc).isoformat())
    _access(configuration.write, 'version_evaluations', result['id'], result)
    return result
