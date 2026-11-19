"""Feedback aggregation; never mutates candidate scores or interview records."""
import json


def summarize_feedback(batches, job=''):
    records, groups = [], {}
    jobs = sorted({b.get('configuration', {}).get('job_name') or b.get('role') or '未命名岗位' for b in batches})
    for batch in batches:
        name = batch.get('configuration', {}).get('job_name') or batch.get('role') or '未命名岗位'
        if job and name != job:
            continue
        candidates = {c['candidate_id']: c for c in batch.get('candidates', [])}
        for candidate_id, items in batch.get('analysis_feedback', {}).items():
            candidate = candidates.get(candidate_id)
            if candidate is None:
                continue
            for item in items:
                record = {**item, 'batch_id': batch['id'], 'candidate_id': candidate_id,
                          'resume_fingerprint': candidate.get('resume_fingerprint'), 'job': name,
                          'candidate_name': candidate.get('name') or candidate.get('file_name') or candidate_id}
                records.append(record)
                if (item.get('status') != 'accepted' or item['kind'] == 'new_information'
                    or item.get('expected_status') is None and item.get('expected_score') is None):
                    continue
                snapshot = item.get('item_snapshot', {})
                key = (candidate.get('resume_fingerprint') or candidate_id, item['section'],
                       snapshot.get('name') or snapshot.get('requirement'),
                       json.dumps(item.get('configuration_snapshot', {}), sort_keys=True, ensure_ascii=False))
                groups.setdefault(key, []).append(record)
    samples, conflicts = [], 0
    for values in groups.values():
        if len({(r.get('expected_status'), r.get('expected_score')) for r in values}) != 1:
            conflicts += 1
            for r in values:
                r['label_conflict'] = True
        else:
            samples.append(values[-1])
    return {'jobs': jobs, 'records': records, 'stats': {
        'total': len(records), 'pending': sum(r['status'] == 'pending_review' for r in records),
        'accepted': sum(r['status'] == 'accepted' for r in records),
        'labeled': sum(len(g) for g in groups.values()), 'samples': len(samples), 'conflicts': conflicts},
        'dataset': {'schema_version': 1, 'samples': samples}}
