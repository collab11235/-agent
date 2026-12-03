"""The bot's HTTP client for the existing HopeWise backend."""
from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlsplit

import httpx


class BackendError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status

    @property
    def retryable(self) -> bool:
        return self.status == 0 or self.status == 429 or self.status >= 500


class ResumeAPI:
    def __init__(self, base_url: str, token: str):
        origin = urlsplit(base_url)
        if origin.scheme not in {"http", "https"} or not origin.hostname or any(
            (origin.username, origin.password, origin.query, origin.fragment)
        ):
            raise ValueError("FEISHU_BACKEND_URL 无效。")
        self.http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"X-HopeWise-Internal-Token": token},
            timeout=httpx.Timeout(210, connect=3), trust_env=False,
        )

    def close(self):
        self.http.close()

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.RequestError as error:
            raise BackendError("暂时无法连接简历分析服务。") from error
        if response.is_error:
            detail = None
            if response.status_code in {400, 404, 409, 413, 422}:
                try:
                    detail = response.json().get("detail")
                except (ValueError, AttributeError):
                    pass
            raise BackendError(detail[:300] if isinstance(detail, str)
                               else "简历分析服务暂时无法处理该操作。", response.status_code)
        return response

    def parse_job(self, text: str) -> dict:
        return self.request("POST", "/api/jobs/parse", json={"jd_text": text}).json()

    def interpret(self, text: str, context: dict) -> dict:
        return self.request("POST", "/api/feishu/internal/interpret", json={"text": text, "context": context},
                            timeout=35).json()

    def jobs(self) -> list[dict]:
        return self.request("GET", "/api/jobs/saved", timeout=12).json()["jobs"]

    def job(self, name: str) -> dict:
        return self.request("GET", f"/api/jobs/saved/{quote(name, safe='')}", timeout=12).json()["job"]

    def submit(self, job_name: str, files: list, key: str, focus: str = "", *, jd_text: str) -> dict:
        return self.request("POST", "/api/resumes/process", data={
            "jd_text": jd_text, "saved_job_name": job_name,
            "queue": "true", "round_focus": focus,
        }, files=files, headers={"X-HopeWise-Idempotency-Key": key}, timeout=60).json()

    def results(self, task_id: str) -> dict:
        return self.request("GET", f"/api/resumes/results/{task_id}", timeout=12).json()

    def retry(self, task_id: str):
        return self.request("POST", f"/api/resumes/queue/{task_id}/retry", timeout=15).json()

    def retry_candidate(self, batch_id: str, candidate_id: str, key: str, replacement=None) -> dict:
        return self.request(
            "POST", f"/api/resumes/history/{batch_id}/candidates/{candidate_id}/retry",
            headers={"X-HopeWise-Idempotency-Key": key},
            files={"file": replacement} if replacement else None, timeout=30,
        ).json()

    def history(self, batch_id: str) -> dict:
        return self.request("GET", f"/api/history/{batch_id}", timeout=15).json()

    def interview(self, batch_id: str, candidate_id: str, action: str, body: dict) -> dict:
        path = f"/api/history/{batch_id}/candidates/{candidate_id}/interview"
        return self.request("POST", path + (f"/{action}" if action else ""), json=body).json()

    def ask(self, batch_id: str, candidate_id: str, question: str, recent: list[dict]) -> dict:
        return self.request("POST", "/api/feishu/internal/report-question", json={
            "batch_id": batch_id, "candidate_id": candidate_id,
            "question": question, "recent": recent,
        }, timeout=35).json()

    def file(self, batch_id: str, candidate_id: str, kind: str) -> tuple[str, bytes]:
        if kind == "report":
            response = self.request("GET", f"/api/history/{batch_id}/report/{candidate_id}.docx", timeout=30)
        else:
            base = f"/api/history/{batch_id}/candidates/{candidate_id}/original"
            try:
                response = self.request("GET", base + ".pdf", params={"download": "true"}, timeout=30)
            except BackendError as error:
                if error.status != 404:
                    raise
                response = self.request("GET", base + ".docx", params={"download": "true"}, timeout=30)
        disposition = response.headers.get("content-disposition", "")
        original = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.I)
        simple = re.search(r'filename="?([^";]+)"?', disposition, re.I)
        filename = unquote(original[1]) if original else simple[1] if simple else "resume.docx"
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        return filename, response.content
