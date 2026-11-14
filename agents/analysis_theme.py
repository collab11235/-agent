from models.schemas import AnalysisReport, AnalysisTheme, DimensionEvaluation, DimensionScore, ScoringDimension, ScoringSchema

PRESETS = {
    "delivery": [
        ("ownership", "个人贡献与独立交付", "核实独立负责的模块、交付边界和后续维护", 20),
        ("reliability", "异常处理与方案取舍", "核实实际故障、替代方案、恢复和预防措施", 15),
    ],
    "impact": [
        ("impact", "成果与业务影响", "核实影响范围、指标基线和统计口径", 20),
        ("contribution", "贡献与成果归属", "区分个人动作与团队结果，核实成果如何验收", 15),
    ],
}
THEME_TITLES = {"general": "通用简历分析", "delivery": "独立交付", "impact": "业务成果"}


def theme_title(theme: AnalysisTheme) -> str:
    return theme.title.strip() or THEME_TITLES.get(theme.preset, "自定义主题")


def build_rubric(base: ScoringSchema, theme: AnalysisTheme) -> ScoringSchema:
    dims = base.dimensions
    used = {d.name for d in dims}
    if not dims or len(dims) > 30 or len(used) != len(dims):
        raise ValueError("评分维度不能为空、重复或超过 30 项。")
    if any(d.max_points <= 0 for d in dims) or sum(d.max_points for d in dims) != 100:
        raise ValueError("每项评分必须为正数，总分必须为 100。")
    if theme.preset == "general" and not theme.dimensions:
        return base
    if theme.dimensions:
        extra = [(d.name, d.label, d.description, d.max_points) for d in theme.dimensions]
        if (len({d.name for d in theme.dimensions}) != len(theme.dimensions)
                or sum(d.max_points for d in theme.dimensions) != 35
                or any(d.max_points <= 0 or not d.name.strip() or not d.label.strip() or not d.description.strip()
                       for d in theme.dimensions)):
            raise ValueError("主题各维度须填写名称与标准，分数合计 35 分。")
    elif theme.preset == "custom":
        if not theme.title.strip() or not theme.focus.strip():
            raise ValueError("自定义主题需要名称和岗位相关的核验要求。")
        extra = [("custom", theme.title.strip(), theme.focus.strip(), 35)]
    else:
        extra = PRESETS[theme.preset]
    quotients = [divmod((d.max_points - 1) * (65 - len(dims)), 100 - len(dims)) for d in dims]
    weights = [1 + points for points, _ in quotients]
    order = sorted(range(len(dims)), key=lambda i: -quotients[i][1])
    for i in order[:65 - sum(weights)]:
        weights[i] += 1
    result = [d.model_copy(update={"max_points": w}) for d, w in zip(dims, weights)]
    for name, label, description, weight in extra:
        name = f"theme_{name}"
        while name in used:
            name += "_"
        used.add(name)
        result.append(ScoringDimension(name=name, label=label, description=description, max_points=weight))
    return ScoringSchema(dimensions=result)


def validate_dimensions(rubric: ScoringSchema, evaluation: DimensionEvaluation) -> list[DimensionScore]:
    scores = {d.name: d for d in evaluation.scores}
    if len(scores) != len(evaluation.scores) or scores.keys() != {d.name for d in rubric.dimensions}:
        raise ValueError("评分存在缺失、重复或未知维度。")
    return [
        scores[d.name].model_copy(update={"score": max(0, min(d.max_points, scores[d.name].score))})
        for d in rubric.dimensions
    ]


def match_evidence(quote: str, text: str) -> bool:
    normalized = " ".join(quote.split())
    return bool(normalized) and normalized in " ".join(text.split())


def grounded_report(report: dict, text: str) -> AnalysisReport:
    result = AnalysisReport.model_validate(report)
    result.observations = [
        item for item in result.observations
        if not item.evidence.strip() or match_evidence(item.evidence, text)
    ]
    result.questions = [
        item for item in result.questions
        if not item.evidence.strip() or match_evidence(item.evidence, text)
    ]
    return result
