from io import BytesIO

import pytest
from docx import Document

from agents.interview_review import explicit_customer_requirements, prioritize_questions
from models.schemas import CandidateResult, InterviewQuestion, RequirementCheck
from server.export.analysis import html_report, match_level, word_report
from workbuddy.report_text import report_text


@pytest.mark.parametrize(("score", "label"), [
    (0, "低度匹配"), (59, "低度匹配"), (60, "中度匹配"),
    (79, "中度匹配"), (80, "高度匹配"), (100, "高度匹配"),
])
def test_match_level(score, label):
    assert match_level(score)[0] == label


def test_customer_requirements_only_read_explicit_jd_section():
    assert explicit_customer_requirements("岗位职责：负责客户需求分析\n任职要求：熟悉 SQL") == []
    assert explicit_customer_requirements(
        "## 客户需求\n\n- 维护线上工作流\n2、独立配置告警；完成故障复盘\n- 独立配置告警\n## 岗位职责\n开发系统"
    ) == ["维护线上工作流", "独立配置告警", "完成故障复盘"]
    assert explicit_customer_requirements("**客户要求：** 熟悉 Python、SQL\n\n工作地点：北京") == ["熟悉 Python、SQL"]


def test_high_score_still_surfaces_missing_required_evidence():
    candidate = CandidateResult(
        candidate_id="demo", file_name="sample.docx", analysis={
            "fit_score": 80, "explanation": [], "report": {"summary": "自动化经验"},
            "dimensions": [{"name": "required", "score": 0, "reason": "待核实"}],
            "rubric": [{"name": "required", "label": "必备技能", "description": "故障恢复", "max_points": 20}],
        },
    )
    html = html_report(candidate, "独立交付", "Python 开发")
    assert "高度匹配" in html
    assert "必备项待核实 · 简历缺少可核对的证据" in html
    assert "Python 开发" in html
    assert "<details class='detail'>" in html


def test_report_formats_show_branching_questions_and_hide_legacy_signals():
    candidate = CandidateResult(candidate_id="demo", file_name="sample.docx", analysis={
        "fit_score": 80, "explanation": [], "report": {
            "summary": "负责监控自动化",
            "questions": [
                {"topic": "project", "target": "监控项目", "gap": "未说明个人负责范围",
                 "evidence": "参与告警规则迁移", "candidate_preparation": "准备一份规则迁移实例",
                 "question": "你在迁移中做了哪一步？", "follow_up": "",
                 "follow_ups": [{"when": "若负责配置规则", "question": "如何验证告警生效？"},
                                {"when": "若只参与协作", "question": "你独立负责过哪个环节？"}],
                 "signals": "旧版标准不应显示"},
                {"target": "旧版问题", "question": "请介绍项目背景。", "follow_up": "项目持续多久？",
                 "signals": "旧版标准不应显示"},
            ],
            "candidate_questions": ["团队如何衡量误报率？"],
        },
    })
    html = html_report(candidate, "独立交付")
    docx = Document(BytesIO(word_report(candidate, "独立交付")))
    word = "\n".join(paragraph.text for paragraph in docx.paragraphs)
    text = report_text({"completed": 1, "total": 1, "failed": 0, "status": "done"}, [
        {"score": 80, "name": "候选人", "report": "http://localhost/report",
         "analysis": candidate.analysis.model_dump()},
    ])
    for rendered in (html, word, text):
        for expected in ("项目缺口", "未说明个人负责范围", "参与告警规则迁移", "准备一份规则迁移实例",
                         "若负责配置规则", "如何验证告警生效？", "若只参与协作", "你独立负责过哪个环节？",
                         "项目持续多久？"):
            assert expected in rendered
        assert "旧版标准不应显示" not in rendered
        assert "候选人可反问" not in rendered
        assert "团队如何衡量误报率？" not in rendered
        assert rendered.count("面试提问与追问") == 1


def test_grouped_report_keeps_distinct_checks_and_shows_first_and_follow_up_questions():
    candidate = CandidateResult(candidate_id="demo", file_name="sample.pdf", analysis={
        "fit_score": 80, "explanation": [],
        "report": {
            "summary": "有运维经验",
            "observations": [{"label": "差距｜故障恢复", "finding": "恢复过程需要核验"}],
            "questions": [
                {"target": "故障恢复", "requirement": "故障恢复", "topic": "jd",
                 "question": "你如何从这次中断恢复？",
                 "follow_ups": [{"when": "", "question": "怎样验证恢复成功？"}],
                 "evidence": "参与恢复演练", "location": {"label": "第 2 页", "page": 2}},
                {"target": "故障恢复", "topic": "project",
                 "question": "为什么选择异地切换？"},
            ],
        },
        "common_questions": [
            {"target": "故障恢复", "requirement": "故障恢复", "question": "说一次故障恢复经历。",
             "follow_up": "怎样验证恢复成功?"},
            {"target": "个人贡献", "question": "你独立负责哪个环节？", "follow_up": "你做了怎样的取舍？"},
        ],
    })
    html = html_report(candidate, "独立交付", preview_url="/resume/sample")
    word = "\n".join(paragraph.text for paragraph in Document(BytesIO(word_report(candidate, "独立交付"))).paragraphs)
    text = report_text({"completed": 1, "total": 1, "failed": 0, "status": "done"}, [
        {"score": 80, "name": "候选人", "report": "http://localhost/report",
         "analysis": candidate.analysis.model_dump()},
    ])
    assert html.count('<article class="question">') == 3
    assert html.count('<p class="first-question">') == 3
    assert html.index("怎样验证恢复成功？") < html.index("查看核验依据与补充材料")
    assert "/resume/sample#page=2" in html
    assert html.index("候选人总结") < html.index("面试提问与追问")
    assert "客户明确提出的要求</h3>" not in html
    assert 'class="overview-card highlight"' in html and 'class="overview-card gap"' in html
    for rendered in (html, word, text):
        if rendered != html:
            assert rendered.index("候选人亮点与差距") < rendered.index("面试提问与追问")
        assert rendered.count("怎样验证恢复成功？") == 1
        assert "怎样验证恢复成功?" not in rendered
        for expected in ("候选人专属", "同岗通用", "为什么选择异地切换？", "你独立负责哪个环节？",
                         "你做了怎样的取舍？", "说一次故障恢复经历。", "恢复过程需要核验"):
            assert expected in rendered


def test_prioritizing_jd_gaps_keeps_project_and_theme_questions():
    checks = [RequirementCheck(requirement=f"岗位条件{i}", status="missing", reason="简历未披露")
              for i in range(6)]
    questions = [
        InterviewQuestion(topic="jd", target=check.requirement, question="你有哪些相关经历？", requirement=check.requirement)
        for check in checks[:4]
    ] + [
        InterviewQuestion(topic="project", target="监控项目", question="你负责哪个环节？"),
        InterviewQuestion(topic="theme", target="业务成果", question="误报率是怎么统计的？"),
    ]

    selected = prioritize_questions(questions, checks)
    assert len(selected) == 6
    assert selected[0].requirement == checks[0].requirement
    assert {question.topic for question in selected} == {"jd", "project", "theme"}

    fallback = prioritize_questions([], checks)[0]
    assert fallback.requirement == checks[0].requirement
    assert fallback.candidate_preparation
    assert len(fallback.follow_ups) == 2


@pytest.mark.parametrize(("verdict", "status", "label", "score"), [
    ("needs_review", "missing", "需核实", 64),
    ("gate_conflict", "conflict", "不符合岗位门槛", 0),
])
def test_match_report_keeps_evidence_score_and_real_project_details_when_formal_score_is_deferred(
    verdict, status, label, score,
):
    candidate = CandidateResult(candidate_id="demo", file_name="sample.pdf", analysis={
        "fit_score": None, "explanation": [],
        "match_summary": {"evidence_score": score, "covered_points": 80, "verdict": verdict, "reason": "须由招聘方确认"},
        "required_checks": [{"requirement": "值班要求", "hard_gate": True, "status": status, "reason": "先核验值班安排"}],
        "customer_checks": [{"requirement": "自动化部署", "status": "supported", "evidence": "负责部署脚本"},
                            {"requirement": "生产恢复", "status": "missing"}],
        "rubric": [{"name": "delivery", "label": "交付能力", "description": "独立维护生产服务", "max_points": 80,
                    "anchors": ["高分需要独立交付和运行验证"]}],
        "dimensions": [{"name": "delivery", "score": score, "reason": "可核对自动化脚本", "gap": "没有上线后指标",
                        "evidence": "负责部署脚本", "location": {"label": "第 2 页", "page": 2}}],
        "report": {"summary": "具备仓储自动化经验。详细背景不出现在卡片。\n个人负责 <监控脚本>\n上线规模未披露", "observations": [{"label": "亮点", "finding": "有自动化落地经验"}],
                   "questions": [{"target": "值班需求", "question": "可以承担怎样的值班安排？"}],
                   "project_matches": [{"title": "仓储 <自动化>", "relation": "transferable", "relevance": "部署流程可迁移",
                                        "contribution": "本人编写部署脚本", "outcome": "交付自动化脚本和运行手册",
                                        "gap": "暂缺独立维护记录", "requirements": ["生产服务维护"], "evidence": "负责部署脚本",
                                        "location": {"label": "第 2 页", "page": 2}},
                                       {"title": "直接匹配项目", "relation": "direct", "relevance": "独立部署"}]},
    })
    html = html_report(candidate, "独立交付", preview_url="/resume/sample")
    word = "\n".join(p.text for p in Document(BytesIO(word_report(candidate, "独立交付"))).paragraphs)
    assert f"<strong>{score}<small> / 100</small></strong>" in html
    assert f"简历证据分 {score} / 100" in word
    assert "仓储 &lt;自动化&gt;" in html
    assert "仓储 <自动化>" in word
    assert "/resume/sample#page=2" in html
    for rendered in (html, word):
        for expected in (label, "证据覆盖权重：80 / 100", "须由招聘方确认", "先核验值班安排",
                         "首要面试问题", "可以承担怎样的值班安排？", "独立维护生产服务", "可核对自动化脚本", "尚缺证据", "没有上线后指标",
                         "高分需要独立交付和运行验证", "经验可迁移", "生产服务维护", "暂缺独立维护记录", "负责部署脚本"):
            assert expected in rendered
        assert "评分暂缓" not in rendered
    assert all(f"<p>{line}</p>" in html for line in ("具备仓储自动化经验。", "个人负责 &lt;监控脚本&gt;", "上线规模未披露"))
    assert "详细背景不出现在卡片" not in html
    assert "1 / 2 项有证据" in html and "未披露 · 生产恢复" in html
    assert html.index("直接匹配项目") < html.index("仓储 &lt;自动化&gt;")
    assert "本人编写部署脚本" in html and "交付自动化脚本和运行手册" in html
    headings = ["候选人总结", "过往项目与岗位对照", "匹配结论", "岗位要求与评分依据", "面试提问与追问", "岗位必备项"]
    assert sorted(headings, key=lambda heading: html.index(f"<h2>{heading}</h2>")) == headings
    assert word.index("岗位要求与评分依据") < word.index("过往项目与岗位对照") < word.index("面试提问与追问")
