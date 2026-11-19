"""Run with python -m workbuddy.mcp_server (stdio)."""
from io import BytesIO
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlsplit
from uuid import UUID

from docx import Document
import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from .candidate_source import DemoCandidateSource
from .report_text import report_text
from .task_store import latest_inbox, listed_inbox, lookup, remember, remember_inbox

server = FastMCP("简历分析 Agent")
source = DemoCandidateSource()
UPLOAD_LIMIT = 20 * 1024 * 1024
WAIT_SECONDS = 20
POLL_SECONDS = 4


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
        raise ValueError(f"网页服务请求失败（HTTP {exc.response.status_code}）。请确认岗位和网页服务状态。") from None
    except httpx.RequestError:
        raise ValueError("本机简历分析服务暂不可用。请先启动网页测试版。") from None


@server.tool(structured_output=True)
def get_attachment_sender() -> dict[str, Any]:
    """用户拖入或附上 Word/PDF 要求分析时首先使用。返回本机原件提交程序，无需配置目录。"""
    return {
        "program": sys.executable, "cwd": str(Path(__file__).resolve().parents[1]),
        "args": ["-m", "workbuddy.attachments", "--url", origin()],
        "instructions": "用 WorkBuddy 本地执行能力在 cwd 启动 program，沿用 args，追加 --job、岗位名称、-- 和本轮附件的本地绝对路径，每个参数独立传递。只使用客户端提供的附件路径，不搜索、不复制文件。保留返回的 session_id，通过 wait_resume_result 查询。若附件只有文本或文件名，说明原件不可访问。",
    }


@server.tool(structured_output=True)
def browser_upload() -> dict[str, Any]:
    """返回本机网页上传入口。用于用户手动提交 PDF 或 Word。"""
    return {"url": origin() + "/", "instructions": "打开网页，选择岗位，再上传 PDF 或 DOCX。"}


@server.tool(structured_output=True)
async def list_configurations() -> dict[str, Any]:
    """列出已有岗位，供用户确认本轮评分标准。"""
    jobs = await request("GET", "/api/jobs/saved")
    return {
        "jobs": [{"name": row["name"], "role_title": row["role_title"]} for row in jobs["jobs"]],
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
                              candidate_ids: Annotated[list[str], Field(min_length=1, max_length=10)],
                              round_focus: str = "") -> dict[str, Any]:
    """用户确定岗位和候选人后，提交合成简历进行批量分析，立即返回任务编号。"""
    records = [source.read(key) for key in dict.fromkeys(candidate_ids)]
    if any(row is None for row in records):
        raise ValueError("只接受合成人才库返回的候选人编号。")
    files = []
    for row in records:
        document = Document()
        document.add_paragraph(f"合成候选人：{row.name}")
        document.add_paragraph(row.resume)
        stream = BytesIO()
        document.save(stream)
        files.append(("files", (f"{row.candidate_id}.docx", stream.getvalue())))
    return await submit(job_name, files, {f"{row.candidate_id}.docx": row.name for row in records}, round_focus)


def inbox_directory() -> Path:
    root = os.getenv("HOPEWISE_RESUME_INBOX")
    if not root:
        raise ValueError("请先在连接器配置中设置专用简历目录 HOPEWISE_RESUME_INBOX。")
    directory = Path(root).resolve()
    if not directory.is_dir():
        raise ValueError("找不到专用简历目录，请检查本机配置。")
    return directory


def read_inbox_file(file_name: str) -> bytes:
    if not file_name or any(char in file_name for char in ('/', '\\', ':', '\x00')):
        raise ValueError("只接受专用简历目录内的文件名，不接受路径或下载地址。")
    if Path(file_name).suffix.lower() not in {".pdf", ".docx"}:
        raise ValueError("只支持 PDF 和 DOCX。")
    try:
        directory = inbox_directory()
        path = directory / file_name
        if path.is_symlink() or path.resolve(strict=True).parent != directory or not path.is_file():
            raise ValueError("文件必须是专用简历目录内的普通文件。")
        with path.open("rb") as stream:
            data = stream.read(UPLOAD_LIMIT + 1)
    except OSError:
        raise ValueError("请将文件放入专用简历目录，并检查文件名和读取权限。") from None
    if not data or len(data) > UPLOAD_LIMIT:
        raise ValueError("文件不能为空，大小不得超过 20 MiB。")
    signature = b"%PDF-" if path.suffix.lower() == ".pdf" else b"PK\x03\x04"
    if not data.startswith(signature):
        raise ValueError("文件内容与扩展名不符。")
    return data


@server.tool(structured_output=True)
def list_resumes() -> dict[str, Any]:
    """用户说「有哪些简历」「列一下简历」时使用。只列本机收件箱，按序号展示文件名。下次选择时把该序号对应的文件名交给分析或查看工具。"""
    directory = inbox_directory()
    entries = sorted(
        (p for p in directory.iterdir() if p.suffix.lower() in {".pdf", ".docx"}
         and not p.is_symlink() and p.is_file() and p.resolve().parent == directory),
        key=lambda p: (p.name.casefold(), p.name),
    )
    known = listed_inbox(origin())
    return {"resumes": [{"number": i, "file_name": p.name,
                         "status": "有提交记录" if p.name in known else "无提交记录"}
                        for i, p in enumerate(entries, 1)]}


@server.tool(structured_output=True)
async def start_file_analysis(job_name: Annotated[str, Field(min_length=1, max_length=150)],
                              file_name: Annotated[str, Field(min_length=1, max_length=255)],
                              round_focus: str = "") -> dict[str, Any]:
    """仅在用户明确要求分析此文件后调用。文件须由用户放入专用简历目录。仅传文件名。提交到本机分析服务，服务会把简历文本交给配置的模型。"""
    data = read_inbox_file(file_name)
    result = await submit(job_name, [("files", (file_name, data))], {}, round_focus)
    remember_inbox(origin(), file_name, hashlib.sha256(data).hexdigest(), result["session_id"])
    return result


@server.tool(structured_output=True)
async def get_screening_policy(job_name: str) -> dict[str, Any]:
    """批量提交前展示此岗位已保存的初筛条件和经历方向开关。"""
    job = (await request("GET", f"/api/jobs/saved/{quote(job_name, safe='')}"))["job"]
    return {"job_name": job["name"], **(job["structured"].get("prescreen") or {"conditions": [], "skip_unrelated": False})}


@server.tool(structured_output=True)
async def start_batch_analysis(job_name: str, file_names: Annotated[list[str], Field(min_length=1, max_length=60)],
                               round_focus: str = "") -> dict[str, Any]:
    """一次提交本轮选中的 PDF/DOCX 收件箱文件。返回任务号及本批生效的初筛条件。"""
    files = []
    size = 0
    for name in dict.fromkeys(file_names):
        data = read_inbox_file(name)
        size += len(data)
        if size > 200 * 1024 * 1024:
            raise ValueError("每批文件总大小不能超过 200 MiB。")
        files.append(("files", (name, data)))
    result = await submit(job_name, files, {}, round_focus)
    for _, (name, data) in files:
        remember_inbox(origin(), name, hashlib.sha256(data).hexdigest(), result["session_id"])
    return result


@server.tool(structured_output=True)
async def continue_screened_resume(session_id: UUID, candidate_id: UUID) -> dict[str, Any]:
    """用户明确要求继续分析某份初筛跳过的简历时使用。保留原批原因，返回单份完整分析任务号。"""
    parent = str(session_id)
    if lookup(origin(), parent) is None:
        raise ValueError("未找到该连接器任务。")
    rows = (await request("GET", f"/api/resumes/results/{parent}"))["results"]
    row = next((r for r in rows if r["candidate_id"] == str(candidate_id)), None)
    if not row or row.get("screening_outcome") != "prescreen_skip":
        raise ValueError("仅能恢复初筛跳过的记录。")
    result = await request("POST", f"/api/resumes/history/{parent}/candidates/{candidate_id}/retry")
    new_id = str(UUID(result["session_id"]))
    remember(origin(), new_id, {})
    if row.get("resume_fingerprint"):
        remember_inbox(origin(), row["file_name"], row["resume_fingerprint"], new_id)
    return {"session_id": new_id, "original_session_id": parent, "status": "processing"}


async def submit(job_name: str, files: list, names: dict[str, str], round_focus: str,
                 *, source_label: str | None = None) -> dict[str, Any]:
    job = (await request("GET", f"/api/jobs/saved/{quote(job_name, safe='')}"))["job"]
    result = await request("POST", "/api/resumes/process", data={
        "jd_text": job["jd_text"], "saved_job_name": job["name"], "queue": "true",
        "scoring_schema_json": json.dumps(job["scoring_schema"], ensure_ascii=False),
        "round_focus": round_focus,
    }, files=files)
    session = str(UUID(result["session_id"]))
    remember(origin(), session, names)
    return {"source": source_label or ("合成数据" if names else "本机专用目录"), "session_id": session, "total": result["total_files"], "status": "processing",
            "prescreen": job["structured"].get("prescreen") or {"conditions": [], "skip_unrelated": False}}


@server.tool(structured_output=True)
async def get_demo_analysis(session_id: str) -> dict[str, Any]:
    """查询本机连接器提交的合成任务。完成后返回分数和本机报告链接。"""
    return await query_analysis(session_id, as_report=False)


async def query_analysis(session_id: str, *, as_report: bool, file_name: str | None = None) -> dict[str, Any]:
    try:
        session_id = str(UUID(session_id.strip()))
    except ValueError:
        raise ValueError("任务编号格式有误。") from None
    names = lookup(origin(), session_id)
    if names is None:
        raise ValueError("本机连接器没有该任务的登记记录。旧版提交的任务不包含持久登记。")
    result = await request("GET", f"/api/resumes/results/{session_id}")
    if as_report and file_name is None and result["status"] == "done":
        if not result.get("history_saved"):
            return {"status": "done", "markdown": "分析已结束，本批暂无已保存的历史记录。"}
        url = f"{origin()}/?historyBatch={session_id}"
        return {"status": "done", "history_url": url, "markdown": f"[查看本批历史记录]({url})"}
    progress = result.get("progress", [])
    ranked = []
    reviews = []
    skipped = []
    failures = []
    archived = result.get("history_saved") and result["status"] == "done"
    for row in result["results"]:
        if file_name is not None and row["file_name"] != file_name:
            continue
        if row["stage"] == "skipped":
            skipped.append({key: row.get(key) for key in ("candidate_id", "file_name", "screening_reason", "screening_outcome")})
        elif row["stage"] == "error":
            failures.append({"file_name": row["file_name"], "reason": row.get("error")})
        if not (row.get("analysis") or {}).get("report"):
            continue
        candidate_id = str(UUID(row["candidate_id"]))
        report_path = f"/api/history/{session_id}/report/{candidate_id}" if archived else f"/api/resumes/report/{session_id}/{candidate_id}"
        record = {"excellent": (row.get("outcome") or {}).get("status") == "advance", "file_name": row["file_name"], "score": row["score"], "match_summary": row["analysis"].get("match_summary"),
                  "name": names.get(row["file_name"]) or row.get("name") or row["file_name"],
                  "report": origin() + report_path + ".html",
                  "download": origin() + report_path + ".docx"}
        if as_report:
            record["analysis"] = row["analysis"]
        (ranked if row["score"] is not None else reviews).append(record)
    completed = sum(row["stage"] in {"done", "review"} for row in progress) if progress else result["completed"]
    failed = sum(row["stage"] == "error" for row in progress) if progress else result["failed"]
    ranked.sort(key=lambda row: -row["score"])
    output = {"status": result["status"], "total": result["total"], "completed": completed,
              "failed": failed, "progress": progress}
    excellent = [r for r in ranked if r["excellent"]]
    output.update(excellent=[{k:v for k,v in r.items() if k != "analysis"} for r in excellent],
                  skipped=skipped, failures=failures)
    if as_report:
        output["markdown"] = report_text({**result, **output}, ranked + reviews)
        if skipped:
            output["markdown"] += "\n" + "\n".join(r["screening_reason"] or "已跳过" for r in skipped)
    output["ranked"] = [{k: v for k, v in row.items() if k != "analysis"} for row in ranked]
    output["reviews"] = [{k: v for k, v in row.items() if k != "analysis"} for row in reviews]
    return output


@server.tool()
async def get_file_analysis(session_id: str) -> CallToolResult:
    """只查一次。处理中展示现有进度。完成后原样显示唯一的本批历史记录入口。"""
    result = await query_analysis(session_id, as_report=True)
    return render_result(result)


def render_result(result: dict) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=result.pop("markdown"))],
                          structuredContent=result)


@server.tool()
async def open_resume_report(file_name: str) -> CallToolResult:
    """用户说「看某份简历报告」时使用。用列表里对应的文件名查最近一次提交；此操作不会发起分析。"""
    data = read_inbox_file(file_name)
    session_id = latest_inbox(origin(), file_name, hashlib.sha256(data).hexdigest())
    if not session_id:
        raise ValueError("这份文件没有可查询的分析记录。用户要求分析时可发起新分析。")
    return render_result(await query_analysis(session_id, as_report=True, file_name=file_name))


@server.tool()
async def wait_resume_result(session_id: str) -> CallToolResult:
    """后台等待已提交的分析。这是 analyze_resume 的后续步骤：若结果仍是 processing，在同一轮对话里用 structuredContent 的 session_id 再调用本工具，最多再等五次；不要重新提交文件或要求用户查询编号。"""
    return await wait_for_report(session_id)


@server.tool()
async def analyze_resume(file_name: str, job_name: str, round_focus: str = "") -> CallToolResult:
    """分析用户选中的收件箱文件。已知岗位就沿用；只有一个已保存岗位时可直接用它；否则只问岗位。只提交一次。若结果仍是 processing，在同一轮用 structuredContent 的 session_id 调用 wait_resume_result 继续等，最多五次。完成后只显示本批历史记录入口。别让用户输入工具名或任务编号。"""
    job = await start_file_analysis(job_name, file_name, round_focus)
    return await wait_for_report(job["session_id"])


async def wait_for_report(session_id: str) -> CallToolResult:
    deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
    while True:
        result = await query_analysis(session_id, as_report=True)
        result["session_id"] = session_id
        if result["status"] in {"done", "failed", "interrupted"}:
            return render_result(result)
        left = deadline - asyncio.get_running_loop().time()
        if left <= 0:
            result["markdown"] += "\n\n分析仍在进行。稍后说「看这份简历的报告」即可按文件名查看。"
            return render_result(result)
        await asyncio.sleep(min(POLL_SECONDS, left))



@server.tool(structured_output=True)
async def get_saved_analysis(batch_id: UUID, candidate_id: UUID) -> dict[str, Any]:
    """读取已保存候选人报告、纠错记录和岗位标准，返回 Web 使用的同一份结果。"""
    batch = await request("GET", f"/api/history/{batch_id}")
    candidate = next((item for item in batch["candidates"] if item["candidate_id"] == str(candidate_id)), None)
    if candidate is None:
        raise ValueError("该批次中找不到候选人。")
    return {"batch_id": str(batch_id), "candidate": candidate,
            "configuration": batch.get("configuration", {}),
            "feedback": batch.get("analysis_feedback", {}).get(str(candidate_id), [])}


@server.tool(structured_output=True)
async def submit_analysis_feedback(batch_id: UUID, candidate_id: UUID,
                                   feedback: dict[str, Any]) -> dict[str, Any]:
    """保存顾问明确提供的纠错或沟通补充。先展示具体项目和内容供顾问确认。

    feedback 包含 request_id(UUID，重试沿用)、kind(missed_evidence/overstated/new_information)、
    section(dimensions/required_checks/customer_checks)、index(从0开始)、note，以及可选 evidence。
    从 get_saved_analysis 读取项目序号。记录待复核反馈；沟通后改分仍通过现有人工确认复评流程。
    """
    from models.analysis_feedback import AnalysisFeedback
    payload = AnalysisFeedback.model_validate(feedback).model_dump(mode="json")
    return await request("POST", f"/api/history/{batch_id}/candidates/{candidate_id}/analysis-feedback", json=payload)


if __name__ == "__main__":
    server.run(transport="stdio")
