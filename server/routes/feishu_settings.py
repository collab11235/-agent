"""Loopback-only administration of the workbench's Feishu connection."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import re
from threading import Lock
from time import monotonic

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.concurrency import run_in_threadpool

from core.config import get_settings
from feishu_bot.client import FeishuAPIError, FeishuClient
from feishu_bot.language import LanguageRequest
from server.routes import feishu_language
from server.routes.settings import local_only
from server.storage import feishu_dialogue_settings as dialogue_storage
from server.storage import feishu_settings as storage


router = APIRouter(prefix="/api/settings/feishu", tags=["settings"], dependencies=[Depends(local_only)])
_probe_lock = Lock()
_probes: dict[tuple[str, str], float] = {}
_PROBE_SECONDS = 300


class Application(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9_-]+$", max_length=100)
    app_secret: SecretStr | None = None


class SettingsDraft(Application):
    tenant_key: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=160)
    allowed_open_ids: str = Field(min_length=1, max_length=10000)
    workbench_url: str = Field(min_length=1, max_length=500)


class EnableRequest(BaseModel):
    enabled: bool


class DialogueDraft(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    enabled: bool
    default_scope: dialogue_storage.QueryScope
    quiet: bool
    completion_reminder: bool


class InterpretationDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, strict=True, extra="forbid")
    text: str = Field(min_length=1, max_length=500)
    default_scope: dialogue_storage.QueryScope
    quiet: bool


@contextmanager
def settings_errors():
    try:
        yield
    except storage.FeishuConflict as error:
        raise HTTPException(409, str(error)) from None
    except storage.FeishuConfigError as error:
        raise HTTPException(503, str(error)) from None
    except psycopg.Error:
        raise HTTPException(503, "飞书配置数据库不可用，请检查工作台 PostgreSQL。") from None


async def parse_draft(request: Request, shape, *, invalid: str = "请检查飞书应用配置和字段格式。"):
    try:
        raw = await request.json()
        return shape.model_validate(raw)
    except (ValidationError, ValueError):
        raise HTTPException(422, invalid) from None


def overview(config):
    try:
        origin = storage.workbench_origin(config.workbench_url)
    except ValueError:
        origin = ""
    listener, detail = storage.listener_status(config)
    return {
        "app_id": config.app_id, "has_app_secret": bool(config.app_secret),
        "tenant_key": config.tenant_key, "allowed_open_ids": ", ".join(config.allowed_open_ids),
        "workbench_url": config.workbench_url,
        "oauth_redirect_url": origin + "/api/job-drafts/auth/callback" if origin else "",
        "enabled": config.enabled, "configured": config.configured,
        "credentials": storage.credential_status(config),
        "listener": listener, "listener_detail": detail,
        "verification": storage.verification_status(config),
        "card_action_verified_at": dialogue_storage.card_action_verified_at(config.revision) if config.configured else None,
    }


def require_database():
    if not get_settings().DATABASE_URL:
        raise HTTPException(503, "请先启动工作台的 PostgreSQL，再保存飞书连接设置。")


def supplied_secret(draft: Application, current) -> str:
    secret = (draft.app_secret.get_secret_value() if draft.app_secret else "").strip()
    if not secret and draft.app_id == current.app_id:
        secret = current.app_secret
    if not 1 <= len(secret) <= 300:
        raise HTTPException(422, "请填写此应用对应的 App Secret。")
    return secret


def probe_application(app_id: str, secret: str) -> None:
    client = FeishuClient(app_id, secret, timeout=8.0)
    try:
        client.check_credentials()
    finally:
        client.close()


def _proof_key(app_id: str, secret: str):
    return app_id, sha256(secret.encode()).hexdigest()


def _remember_proof(app_id: str, secret: str, allowed: bool):
    now = monotonic()
    key = _proof_key(app_id, secret)
    with _probe_lock:
        for prior, expires in tuple(_probes.items()):
            if expires <= now or prior == key:
                _probes.pop(prior, None)
        if allowed:
            _probes[key] = now + _PROBE_SECONDS


def _credentials_verified(app_id, secret, current):
    with _probe_lock:
        if _probes.get(_proof_key(app_id, secret), 0) > monotonic():
            return True
    return current.app_id == app_id and current.app_secret == secret and storage.credential_status(current) == "passed"


@router.get("")
def get_connection_settings():
    with settings_errors():
        return overview(storage.load_config())


def test_draft(draft: Application):
    with settings_errors():
        current = storage.load_config()
        secret = supplied_secret(draft, current)
    testing_stored = current.app_id == draft.app_id and current.app_secret == secret
    try:
        probe_application(draft.app_id, secret)
    except FeishuAPIError as error:
        _remember_proof(draft.app_id, secret, False)
        if testing_stored and not error.retryable:
            with settings_errors():
                storage.record_credentials(current, False)
        status = 502 if error.retryable else 422
        detail = "暂时无法检测飞书凭证，请检查网络后重试。" if error.retryable else "飞书拒绝了凭证，请检查 App ID 和 App Secret。"
        raise HTTPException(status, detail) from None
    _remember_proof(draft.app_id, secret, True)
    if testing_stored:
        with settings_errors():
            storage.record_credentials(current, True)
    return {"ok": True}


@router.post("/test")
async def test_connection_credentials(request: Request):
    draft = await parse_draft(request, Application)
    return await run_in_threadpool(test_draft, draft)


def save_draft(draft: SettingsDraft):
    require_database()
    with settings_errors():
        current = storage.load_config()
        secret = supplied_secret(draft, current)
        try:
            origin = storage.workbench_origin(draft.workbench_url)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        users = storage.split_users(draft.allowed_open_ids)
        if not 1 <= len(users) <= 100 or any(not re.fullmatch(r"ou_[A-Za-z0-9_-]{1,150}", user) for user in users):
            raise HTTPException(422, "请输入 1 至 100 个飞书用户 Open ID，使用逗号分隔。")
        if not _credentials_verified(draft.app_id, secret, current):
            raise HTTPException(409, "请先测试这组应用凭证，测试通过后再保存。")
        proposal = storage.with_credentials(current, draft.app_id, secret, draft.tenant_key, users, origin)
        if current.managed and replace(proposal, enabled=current.enabled) == current:
            return overview(current)
        return overview(storage.save_config(proposal, expected_revision=current.revision))


@router.put("")
async def save_connection_settings(request: Request):
    draft = await parse_draft(request, SettingsDraft)
    return await run_in_threadpool(save_draft, draft)


@router.post("/enable")
def enable_connection(body: EnableRequest):
    require_database()
    with settings_errors():
        current = storage.load_config()
        if current.enabled == body.enabled:
            return overview(current)
        if body.enabled and (not current.configured or storage.credential_status(current) != "passed"):
            raise HTTPException(422, "请先测试凭证并保存完整的飞书配置。")
        settings = replace(current, enabled=body.enabled,
                           verified=storage.credential_status(current) == "passed")
        return overview(storage.save_config(settings, expected_revision=current.revision))


@router.post("/verify")
def verify_private_messages():
    with settings_errors():
        current = storage.load_config()
        if storage.listener_status(current)[0] != "online":
            raise HTTPException(409, "飞书长连接上线后再验证私聊收发。")
        storage.begin_challenge(current)
        return overview(current)


@router.get("/dialogue")
def get_dialogue_preferences() -> dialogue_storage.DialoguePreferences:
    with settings_errors():
        return dialogue_storage.load_preferences()


@router.put("/dialogue")
async def save_dialogue_preferences(request: Request) -> dialogue_storage.DialoguePreferences:
    draft = await parse_draft(request, DialogueDraft, invalid="请检查对话开关、默认查询范围和通知设置。")
    if not get_settings().DATABASE_URL:
        raise HTTPException(503, "请先启动工作台的 PostgreSQL，再保存对话偏好。")
    preferences = dialogue_storage.DialoguePreferences(**draft.model_dump())
    with settings_errors():
        await run_in_threadpool(dialogue_storage.save_preferences, preferences)
    return preferences


@router.post("/dialogue/interpret")
async def preview_interpretation(request: Request):
    draft = await parse_draft(request, InterpretationDraft, invalid="请输入 1 至 500 字的测试句子，并检查查询偏好。")
    decision = await feishu_language.interpret_language(LanguageRequest(
        text=draft.text, context={"default_scope": draft.default_scope, "quiet": draft.quiet},
    ))
    visible_arguments = {
        "scope", "date_from", "date_to", "follow_up_status", "match_status", "quiet", "min_score", "max_score", "limit", "sort",
    }
    return {"kind": decision.kind, "calls": [{
        "name": call.name,
        "arguments": call.arguments.model_dump(mode="json", include=visible_arguments, exclude_none=True),
        "requires_previous_completed": call.requires_previous_completed,
    } for call in decision.calls]}
