"""Extract explicit fields for a quick preview without changing evaluation inputs."""
import re

from models.schemas import JobDescriptionStructured

SKILLS = re.compile(r"(?<![\w.+#])(Python|SQL|JavaScript|TypeScript|Java|C\+\+|C#|Go|Rust|FastAPI|Docker|Kubernetes|PostgreSQL|MySQL|Redis|Excel|pandas)(?![a-zA-Z0-9_.+#])", re.I | re.ASCII)
HEADING = re.compile(r"^(岗位名称|职位名称|岗位|职位|岗位职责|工作职责|职责|岗位要求|任职要求|必备条件|要求|加分项|优先条件)\s*[:：]\s*(.*)$")
YEARS = re.compile(r"(?<!\d)(\d{1,2})\s*年(?:以上|及以上|起)")


def preview_jd(text: str) -> JobDescriptionStructured:
    fields: dict[str, list[str]] = {"title": [], "duties": [], "required": [], "preferred": []}
    mode = "title"
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if match := HEADING.match(line):
            heading, line = match.groups()
            mode = ("duties" if "职责" in heading else "preferred" if heading in {"加分项", "优先条件"}
                    else "title" if heading in {"岗位", "职位", "岗位名称", "职位名称"} else "required")
        if line:
            fields[mode].append(line)

    def skills(lines: list[str]) -> list[str]:
        return list({m.group().lower(): m.group() for line in lines for m in SKILLS.finditer(line)}.values())

    def years(lines: list[str]) -> int | None:
        matches = [int(m[1]) for line in lines for m in YEARS.finditer(line)]
        return matches[0] if len(set(matches)) == 1 else None

    return JobDescriptionStructured(
        role_title=(fields["title"][0][:80] if fields["title"] else "待确认岗位"),
        required_skills=skills(fields["required"]),
        preferred_skills=skills(fields["preferred"]),
        min_years_experience=years(fields["required"]),
        preferred_years_experience=years(fields["preferred"]),
        responsibilities=fields["duties"],
    )
