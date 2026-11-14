"""Run with python -m workbuddy.mcp_server (stdio)."""
from io import BytesIO
import json
import os
from typing import Annotated, Any
from urllib.parse import quote, urlsplit
from uuid import UUID

from docx import Document
import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .candidate_source import DemoCandidateSource
from .task_store import lookup, remember

server = FastMCP("简历分析 Agent")
source = DemoCandidateSource()


def origin() -> str:
    value = os.getenv("HOPEWISE_LOCAL_URL", "http://127.0.0.1:8090").rstrip("/")
    url = urlsplit(value)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1", "localhost"}
            or url.username or url.password or url.path or url.query or url.fragment):
        raise ValueError("HOPEWISE_LOCAL_URL 必须是本机 HTTP 地址。")
    return value


async def request(method: str, path: str, **kwargs) -> dict | list:
    try:
        async with httpx.AsyncClient(base_url=origin(), timeout=25, trust_env=False) as client:
            response = await client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404 and path.startswith("/api/resumes/results/"):
            raise ValueError("网页服务已找不到该任务。服务重启或结束任务后会清除结果。") from None
        raise ValueError(f"网页服务请求失败（HTTP {exc.response.status_code}）。请确认岗位、主题和网页服务状态。") from None
    except httpx.RequestError:
        raise ValueError("本机简历分析服务暂不可用。请先启动网页测试版。") from None


@server.tool(structured_output=True)
def browser_upload() -> dict[str, Any]:
    """返回本机网页上传入口。用于用户手动提交 PDF 或 Word。"""
    return {"url": origin() + "/", "instructions": "打开网页，选择岗位和主题，再上传 PDF 或 DOCX。"}


@server.tool(structured_output=True)
async def list_configurations() -> dict[str, Any]:
    """列出已有岗位和分析主题，供用户确认本轮评分标准。"""
    jobs = await request("GET", "/api/jobs/saved")
    themes = await request("GET", "/api/themes")
    return {
        "jobs": [{"name": row["name"], "role_title": row["role_title"]} for row in jobs["jobs"]],
        "themes": [{"id": row["id"], "title": row["theme"]["title"]} for row in themes],
    }


@server.tool(structured_output=True)
def search_demo_candidates(keywords: Annotated[list[str], Field(min_length=1, max_length=10)],
                           limit: Annotated[int, Field(ge=1, le=10)] = 5) -> dict[str, Any]:
    """按关键词查询合成人才库，返回候选人编号。"""
    return {"source": "合成数据", "candidates": [
        {"id": row.candidate_id, "name": row.name} for row in source.search(keywords, limit)
    ]}


@server.tool(structured_output=True)
async def start_demo_analysis(job_name: Annotated[str, Field(min_length=1, max_length=150)],
                              theme_id: Annotated[str, Field(min_length=1, max_length=80)],
                              candidate_ids: Annotated[list[str], Field(min_length=1, max_length=10)]) -> dict[str, Any]:
    """用户确定岗位、主题和候选人后，提交合成简历进行批量分析，立即返回任务编号。"""
    records = [source.read(key) for key in dict.fromkeys(candidate_ids)]
    if any(row is None for row in records):
        raise ValueError("只接受合成人才库返回的候选人编号。")
    job = (await request("GET", f"/api/jobs/saved/{quote(job_name, safe='')}"))["job"]
    themes = await request("GET", "/api/themes")
    theme = next((row["theme"] for row in themes if row["id"] == theme_id), None)
    if theme is None:
        raise ValueError("找不到所选主题。")
    files = []
    for row in records:
        document = Document()
        document.add_paragraph(f"合成候选人：{row.name}")
        document.add_paragraph(row.resume)
        stream = BytesIO()
        document.save(stream)
        files.append(("files", (f"{row.candidate_id}.docx", stream.getvalue())))
    result = await request("POST", "/api/resumes/process", data={
        "jd_text": job["jd_text"], "saved_job_name": job["name"],
        "scoring_schema_json": json.dumps(job["scoring_schema"], ensure_ascii=False),
        "analysis_theme_json": json.dumps(theme, ensure_ascii=False),
    }, files=files)
    session = str(UUID(result["session_id"]))
    remember(origin(), session, {f"{row.candidate_id}.docx": row.name for row in records})
    return {"source": "合成数据", "session_id": session, "total": result["total_files"], "status": "processing"}


@server.tool(structured_output=True)
async def get_demo_analysis(session_id: str) -> dict[str, Any]:
    """查询本机连接器提交的合成任务。完成后返回分数和本机报告链接。"""
    try:
        session_id = str(UUID(session_id.strip()))
    except ValueError:
        raise ValueError("任务编号格式有误。") from None
    names = lookup(origin(), session_id)
    if names is None:
        raise ValueError("本机连接器没有该任务的登记记录。旧版提交的任务不包含持久登记。")
    result = await request("GET", f"/api/resumes/results/{session_id}")
    progress = result.get("progress", [])
    ranked = []
    for row in result["results"]:
        if row["stage"] == "done":
            candidate_id = str(UUID(row["candidate_id"]))
            ranked.append({"file_name": row["file_name"], "score": row["score"],
                           "name": names.get(row["file_name"], row["file_name"]),
                           "report": f"{origin()}/api/resumes/report/{session_id}/{candidate_id}.html"})
    completed = sum(row["stage"] == "done" for row in progress) if progress else result["completed"]
    failed = sum(row["stage"] == "error" for row in progress) if progress else result["failed"]
    return {"status": result["status"], "total": result["total"], "completed": completed,
            "failed": failed, "ranked": sorted(ranked, key=lambda row: -row["score"]), "progress": progress}


if __name__ == "__main__":
    server.run(transport="stdio")
