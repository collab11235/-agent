import re
from agents.evidence import locate_quote
from tools.parse_result import SourcePart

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
SCORE_RANGE = re.compile(r"^\d+(?:[–-]\d+)?\s*分\s*[：:]\s*")


def score_example_ranges(max_points: int) -> list[tuple[str, int]]:
    ranges = [("0 分", 0)]
    for tier in range(1, 5):
        lower, upper = (tier - 1) * max_points // 4 + 1, tier * max_points // 4
        if lower <= upper:
            label = f"{lower} 分" if lower == upper else f"{lower}–{upper} 分"
            ranges.append((label, tier))
    return ranges


def generate_score_examples(dimension: ScoringDimension, max_points: int) -> list[str]:
    criteria = [
        "简历未提供可核对的相关证据。",
        "简历提到相关技能或场景，具体应用和本人职责仍需核实。",
        "简历给出实际任务或案例，能证明部分岗位要求。",
        "能核对本人负责的关键环节，职责或复杂度与岗位要求接近。",
        "证据覆盖该维度的核心要求，明确交付结果、验收成果或其他可核对的产出。",
    ]
    previous = score_example_ranges(dimension.max_points)
    if len(dimension.anchors) == 5:
        criteria = [SCORE_RANGE.sub("", anchor.strip()).strip() or default
                    for anchor, default in zip(dimension.anchors, criteria)]
    elif len(dimension.anchors) == len(previous) and all(
        anchor.startswith(f"{label}：") for anchor, (label, _) in zip(dimension.anchors, previous)
    ):
        for anchor, (label, tier) in zip(dimension.anchors, previous):
            criteria[tier] = anchor[len(label) + 1:] or criteria[tier]
    return [f"{label}：{criteria[tier][:200 - len(label) - 1]}"
            for label, tier in score_example_ranges(max_points)]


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
    result = []
    for dimension, weight in zip(dims, weights):
        anchors = dimension.anchors
        ranges = score_example_ranges(dimension.max_points)
        if len(anchors) == len(ranges) and all(
            anchor.startswith(f"{label}：") for anchor, (label, _) in zip(anchors, ranges)
        ):
            anchors = generate_score_examples(dimension, weight)
        result.append(dimension.model_copy(update={"max_points": weight, "anchors": anchors}))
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
    return locate_quote(quote, [SourcePart("简历原文", text)]) is not None


def grounded_report(report: dict, text: str, parts: list[SourcePart] | None = None) -> AnalysisReport:
    result = AnalysisReport.model_validate(report)
    source = parts if parts is not None else [SourcePart("简历原文", text)]
    for name in ("observations", "questions"):
        grounded = []
        for item in getattr(result, name):
            if not item.evidence.strip():
                grounded.append(item)
            elif match := locate_quote(item.evidence, source):
                grounded.append(item.model_copy(update={"evidence": match[0], "location": match[1]}))
        setattr(result, name, grounded)
    return result
