"""Synthetic talent pool. The vendor integration requires an approved contract."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    name: str
    resume: str


class DemoCandidateSource:
    records = (
        Candidate("demo-01", "林示例", "独立开发 Python 财务月报，负责需求、部署和维护。"),
        Candidate("demo-02", "陈示例", "使用 SQL 和 Excel 核对销售数据并维护报表。"),
        Candidate("demo-03", "周示例", "使用 Python 建立数据清洗流程，编写异常重试测试。"),
    )

    def search(self, keywords: list[str], limit: int) -> list[Candidate]:
        terms = [item.strip().casefold() for item in keywords if item.strip()]
        return [row for row in self.records if terms and any(term in row.resume.casefold() for term in terms)][:limit]

    def read(self, candidate_id: str) -> Candidate | None:
        return next((row for row in self.records if row.candidate_id == candidate_id), None)
