from agents.initial_screen import HardRequirement, find_conflict


def test_only_explicit_candidate_statement_can_end_screening():
    rule = HardRequirement(requirement="做过 Python 项目", statement="本人没有 Python 项目经验")
    assert find_conflict("技能：熟悉 Python", [rule]) is None
    assert find_conflict("面试题：本人没有 Python 项目经验。", [rule]) is None
    assert find_conflict("本人没有 Python 项目经验，但做过 Python 报表。", [rule]) is None
    assert find_conflict("面试题示例\n本人没有 Python 项目经验。", [rule]) is None
    assert find_conflict("本人没有 Python 项目经验。\n后来做过 Python 报表。", [rule]) is None
    assert find_conflict("本人没有 Python 项目经验。\n技能：Excel", [rule]) == (rule, "本人没有 Python 项目经验。")
