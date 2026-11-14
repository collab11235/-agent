from agents.jd_preview import preview_jd


def test_preview_keeps_original_requirements_and_distinguishes_preferred_years():
    job = preview_jd("岗位名称：Python 开发工程师\n职责：维护报表\n要求：3年以上 Python、SQL 经验\n加分项：5年以上 Docker 经验")
    assert job.role_title == "Python 开发工程师"
    assert job.min_years_experience == 3
    assert job.preferred_years_experience == 5
    assert job.required_skills == ["Python", "SQL"]
    assert job.preferred_skills == ["Docker"]
    assert job.responsibilities == ["维护报表"]
