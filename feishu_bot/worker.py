"""Durable work between the fast Feishu callback and the workbench."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

from core.logging_config import get_logger
from feishu_bot import cards
from feishu_bot.client import FeishuAPIError
from feishu_bot.conversation import UserMessage, event_key, owner, show, text
from feishu_bot.resume_api import BackendError
from server.storage import job_drafts
from server.storage import feishu_dialogue_settings, feishu_settings


logger = get_logger(__name__)


def address(event):
    return event["tenant_key"], event["chat_id"], event["open_id"]


class Worker:
    def __init__(self, store, conversation, transport, stop=None, *, settings=None):
        self.store = store
        self.conversation = conversation
        self.transport = transport
        self.stop = stop or threading.Event()
        self.settings = settings

    def accept(self, event):
        if self.settings and not self.settings.permits(event):
            return False
        return self.store.enqueue(event, require_sent_card=event["kind"] == "action")

    def process(self, item):
        event = dict(item["event"])
        if self.settings and not self.settings.permits(event):
            self.store.complete(item["id"], item["lease_token"])
            return
        if event["kind"] == "text" and event.get("target_message_id"):
            event["reply_context"] = self.store.card_reference(*address(event), event["target_message_id"])
        key = event_key(event)
        ctx = self.store.get_context(*address(event))
        if self.settings:
            if ctx.get("feishu_app_id") not in {None, self.settings.app_id}:
                ctx = {}
            ctx["feishu_app_id"] = self.settings.app_id
        action_handled = False
        try:
            payload = self.verification_reply(event, key) or self.conversation.handle(event, ctx)
            action_handled = event["kind"] == "action"
            if payload["kind"] == "card" and payload["card"]["header"]["title"]["content"].startswith("终选建议"):
                case = ctx["cases"][ctx["active"]]
                case["final_card_key"] = key
                case.pop("final_invalidated", None)
                case["final_revisions"] = {
                    row["alias"]: row["review"]["revision"]
                    for row in self.conversation.rows(case) if row["review"].get("confirmed")
                }
        except (UserMessage, BackendError, FeishuAPIError) as error:
            if getattr(error, "retryable", False) and item["attempts"] < self.store.max_attempts:
                self.store.retry(item["id"], item["lease_token"], type(error).__name__,
                                 delay_seconds=getattr(error, "retry_after", None))
                return
            msg = str(error) if not isinstance(error, FeishuAPIError) else (
                "暂时无法从飞书读取附件，请重新上传可读文件。"
            )
            payload = text(msg)
        except Exception as error:
            logger.error("feishu_event_failed", error_type=type(error).__name__, event_type=event["kind"])
            if item["attempts"] < self.store.max_attempts:
                self.store.retry(item["id"], item["lease_token"], type(error).__name__)
                return
            payload = text("本次操作暂时未完成，请发送「进度」查看已保存状态。")
        target = event.get("target_message_id") if event["kind"] == "action" else event.get("message_id")
        if target:
            payload["reply_to"] = target
        self.stamp_owner(event, payload)
        self.annotate(event, ctx.get("cases", {}).get(ctx.get("active")), payload)
        saved = self.store.ack_event(item["id"], item["lease_token"], event, ctx, dedupe_key=key, payload=payload)
        if saved and action_handled and self.settings:
            try:
                feishu_dialogue_settings.record_card_action(self.settings.revision)
            except Exception as error:
                logger.warning("feishu_card_verification_write_failed", error_type=type(error).__name__)

    def verification_reply(self, event, key):
        if not self.settings or event["kind"] != "text" or not (event.get("text") or "").strip().startswith("连接验收"):
            return None
        challenge = feishu_settings.receive_challenge(self.settings, event, key)
        if not challenge:
            return text("没有匹配的验收口令。请回到系统设置重新发起私聊验证。")
        return {**text(f"已收到 {challenge['code']}"), "verification": {
            "revision": self.settings.revision, "id": challenge["id"], "message_key": key,
        }}

    def stamp_owner(self, event, payload):
        if self.settings:
            payload["delivery_owner"] = {field: event[field] for field in ("tenant_key", "open_id", "app_id")}

    @staticmethod
    def annotate(event, case, payload):
        if not case or payload["kind"] != "card" or "reference" in payload:
            return
        actions = [action for element in payload["card"]["elements"]
                   for action in element.get("actions", [])]
        title = payload["card"]["header"]["title"]["content"]
        candidate_card = title.startswith(("推荐理由", "面试提纲", "工作台报告", "逐题核对", "复评草稿",
                                           "面试问答待核对", "复测问答待核对"))
        candidates = {item["value"]["candidate"] for item in actions
                      if candidate_card and item.get("value", {}).get("candidate")}
        links = [item["url"] for item in actions if item.get("url")]
        payload["reference"] = {"tenant_key": event["tenant_key"], "open_id": event["open_id"],
                                "case_id": case["id"],
                                "candidate": next(iter(candidates)) if len(candidates) == 1 else None,
                                "links": links}

    def persist(self, event, ctx, key, payload, *, case=None, reminder=None):
        self.stamp_owner(event, payload)
        self.annotate(event, case, payload)
        if reminder:
            self.stamp_owner(event, reminder)
        self.store.persist_context_and_outbox(*address(event), ctx, key, payload, reminder=reminder)

    def poll_owner(self, incoming):
        event = dict(zip(("tenant_key", "chat_id", "open_id"), address(incoming)))
        ctx = self.store.get_context(*address(event))
        if self.settings:
            event["app_id"] = ctx.get("feishu_app_id") or self.settings.app_id
            if not self.settings.permits(event):
                return
        cases = ctx.get("cases", {})
        if not cases:
            return
        draft_owner = owner(event)
        draft_ids = {case["draft_id"] for case in cases.values() if case.get("draft_id")}
        saved_drafts = job_drafts.pending_saved_drafts(draft_owner) if draft_ids else []
        for saved in saved_drafts:
            for case in cases.values():
                if case.get("draft_id") == saved["id"]:
                    case["job"] = saved["saved_job_name"]
                    case["draft_saved_notified"] = True
                    payload = self.conversation.ready(case)
                    message_id = self.store.get_sent_message(case["draft_card_key"]) if case.get("draft_card_key") else None
                    if message_id:
                        payload.update(progress_target=message_id, progress_card=payload["card"])
                    self.persist(event, ctx, f"draft-saved:{saved['id']}", payload, case=case)
                    job_drafts.mark_saved_notified(draft_owner, saved["id"])
                    break
        for case in cases.values():
            now = time.time()
            expired = [entry for entry in case["files"] if entry.get("expires_at", float("inf")) <= now]
            if expired:
                case["files"] = [entry for entry in case["files"] if entry not in expired]
                group = hashlib.sha256("|".join(sorted(entry["path"] for entry in expired)).encode()).hexdigest()
                self.persist(event, ctx, "expired:" + group,
                             text(f"有 {len(expired)} 份未提交简历已到暂存期。如需处理，请重新上传。"))
            if case.get("final_invalidated"):
                key = case.get("final_card_key")
                message_id = self.store.get_sent_message(key) if key else None
                if message_id:
                    case.pop("final_invalidated", None)
                    self.persist(event, ctx, f"invalidated:{key}", {
                        "kind": "patch", "message_id": message_id,
                        "card": cards.card("终选建议 · 待复核", ["相关复评已有变化，请查看更新后的候选人比较。"], [
                            cards.button("重新比较", "final", case_id=case["id"])]),
                    })
            if case.get("draft_id") and not case["job"]:
                self.poll_draft(event, draft_owner, ctx, case)
            for task in case["tasks"]:
                if task["status"] == "processing":
                    self.poll_task(event, ctx, case, task)

    def poll_draft(self, event, draft_owner, ctx, case):
        draft = job_drafts.get_draft(draft_owner, case["draft_id"])
        if not draft:
            return
        state = draft["status"]
        if state == "parsing":
            retry = case.get("draft_parse_retry") or {}
            if retry.get("revision") != draft["revision"]:
                retry = {"revision": draft["revision"], "attempts": 0}
            if retry.get("after", 0) > time.time():
                return
            try:
                parsed = self.conversation.api.parse_job(draft["original_text"])
            except BackendError as error:
                retry["attempts"] += 1
                if error.status == 0 and retry["attempts"] < 3:
                    retry["after"] = time.time() + 5 * retry["attempts"]
                    case["draft_parse_retry"] = retry
                    self.store.update_context(*address(event), ctx)
                    return
                draft = job_drafts.finish_parse(draft_owner, draft["id"], draft["revision"], error=str(error))
            else:
                draft = job_drafts.finish_parse(draft_owner, draft["id"], draft["revision"], parsed=parsed)
            if not draft:
                return
            state = draft["status"]
        if state not in {"review", "failed"}:
            return
        notice = "review" if state == "review" else f"failed:{draft['revision']}"
        if case.get("draft_notice") == notice:
            return
        payload = self.conversation.open_job(event, case)
        key = f"draft-{notice}:{draft['id']}"
        case["draft_notice"] = notice
        if state == "review":
            case["draft_card_key"] = key
        self.persist(event, ctx, key, payload, case=case)

    def poll_task(self, event, ctx, case, task):
        try:
            snapshot = self.conversation.api.results(task["id"])
        except BackendError as error:
            if error.status != 404:
                raise
            notice_key = f"missing:{task['id']}:{task['generation']}"
            if task.get("missing_notice") != notice_key:
                task["missing_notice"] = notice_key
                self.persist(event, ctx, notice_key, text("暂时找不到该分析任务。请在工作台核对队列和历史。"))
            return
        status = snapshot["status"]
        message_id = self.store.get_sent_message(task["card_key"])
        load_preferences = self.conversation.dialogue_preferences
        preferences = load_preferences() if load_preferences else None
        if status == "done" and snapshot.get("history_saved"):
            if not message_id and self.store.outbox_status(task["card_key"]) in {"queued", "processing"}:
                return
            task["status"] = "done"
            try:
                rows = self.conversation.rows(case)
            except Exception:
                task["status"] = "processing"
                raise
            if task["type"] == "retry":
                rows = [row for row in rows if row["alias"] == task.get("replacement_alias")]
            payload = show(cards.completion(case, rows, snapshot, upload_skipped=len(task.get("initial_skipped", []))))
            if message_id:
                payload.update(progress_target=message_id, progress_card=payload["card"], replace_card=True)
            if task.get("reply_to"):
                payload["reply_to"] = task["reply_to"]
            reminder = text(f"「{case['job']}」分析已完成，可以在上方分析卡查看结果。") if (
                message_id and preferences and preferences.completion_reminder
            ) else None
            self.persist(event, ctx, f"finish:{task['id']}:{task['generation']}", payload, case=case, reminder=reminder)
        elif status in {"failed", "interrupted"}:
            task["status"] = status
            update = cards.progress(task, snapshot, error=True)
            payload = show(update)
            if message_id:
                payload.update(progress_target=message_id, progress_card=update)
            self.persist(event, ctx, f"error:{task['id']}:{task['generation']}", payload)
        elif status == "processing" and message_id and not ctx.get("quiet", preferences.quiet if preferences else False):
            rendered = cards.progress(task, snapshot)
            signature = hashlib.sha256(json.dumps(rendered, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            if signature != task.get("signature"):
                task["signature"] = signature
                self.persist(event, ctx, f"progress:{task['id']}:{task['generation']}:{signature}", {
                    "kind": "patch", "message_id": message_id, "card": rendered,
                    "task_id": task["id"], "signature": signature, "address": list(address(event)),
                })

    def is_latest_patch(self, payload):
        if not payload.get("task_id"):
            return True
        ctx = self.store.get_context(*payload["address"])
        return any(task["id"] == payload["task_id"] and task["status"] == "processing"
                   and task.get("signature") == payload["signature"]
                   for case in ctx.get("cases", {}).values() for task in case["tasks"])

    def deliver(self, item):
        row_id, lease = item["id"], item["lease_token"]
        payload = item["payload"]
        verification = payload.get("verification")
        if self.settings:
            delivery_owner = payload.get("delivery_owner")
            if (delivery_owner and not self.settings.permits(delivery_owner)) or (
                not delivery_owner and self.settings.managed
            ) or (
                verification and verification["revision"] != self.settings.revision
            ):
                self.store.fail_outbox(row_id, lease, "delivery_owner_not_authorized", permanent=True)
                return
        chat, key = item["chat_id"], item["dedupe_key"]
        reply_to = payload.get("reply_to")
        message_id = None
        target = payload.get("progress_target")
        replaces_existing = bool(target and (payload.get("replace_card") or key.startswith("draft-saved:")))
        if target:
            try:
                self.transport.update_card(target, payload["progress_card"])
            except FeishuAPIError as error:
                if replaces_existing and (error.retryable or error.ambiguous):
                    raise
                logger.warning("feishu_progress_update_failed", error_type=type(error).__name__, code=error.code)
            else:
                if replaces_existing:
                    message_id = target
        if payload["kind"] == "patch":
            if self.is_latest_patch(payload):
                self.transport.update_card(payload["message_id"], payload["card"])
        elif payload["kind"] == "card":
            if message_id is None:
                message_id = self.transport.send_card(chat, payload["card"], dedupe_key=key, reply_to=reply_to)
        elif payload["kind"] == "file":
            remote = payload.get("file_key")
            if not remote:
                filename, content = self.conversation.api.file(payload["batch_id"], payload["candidate_id"], payload["format"])
                remote = self.transport.upload_file(filename, content)
                if not self.store.replace_outbox_payload(row_id, lease, {**payload, "file_key": remote}):
                    return
            message_id = self.transport.send_uploaded_file(chat, remote, dedupe_key=key, reply_to=reply_to)
        else:
            message_id = self.transport.send_text(chat, payload["text"], dedupe_key=key, reply_to=reply_to)
        if message_id and verification:
            feishu_settings.mark_challenge_sent(verification["revision"], verification["id"], verification["message_key"])
        self.store.mark_sent(row_id, lease, message_id=message_id)

    def outbox_loop(self):
        while not self.stop.is_set():
            try:
                item = self.store.claim_outbox()
                if not item:
                    self.stop.wait(0.3)
                    continue
                try:
                    self.deliver(item)
                except (FeishuAPIError, BackendError) as error:
                    self.store.fail_outbox(item["id"], item["lease_token"], type(error).__name__,
                                           delay_seconds=getattr(error, "retry_after", None),
                                           permanent=not error.retryable,
                                           ambiguous=getattr(error, "ambiguous", False))
            except Exception as error:
                logger.warning("feishu_outbox_error", error_type=type(error).__name__)
                self.stop.wait(1)

    def cleanup_spool(self, contexts):
        pending = {entry["path"] for value in contexts for case in value["context"].get("cases", {}).values()
                   for entry in case["files"]}
        cutoff = time.time() - 3600
        for path in self.conversation.directory.iterdir():
            if path.name not in pending and path.suffix in {".pdf", ".docx", ".part"}:
                with suppress(FileNotFoundError, PermissionError):
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink()

    def run(self):
        with self.store.worker_lock() as leader:
            if not leader:
                logger.warning("feishu_worker_already_running")
                return
            self.store.recover_claims()
            delivery = threading.Thread(target=self.outbox_loop, name="feishu-outbox", daemon=True)
            delivery.start()
            try:
                self.dispatch()
            finally:
                self.stop.set()
                delivery.join(timeout=5)

    def dispatch(self):
        busy = {}
        last_polled = {}
        next_poll = next_cleanup = 0.0
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="feishu-work") as pool:
            while not self.stop.is_set():
                try:
                    for key, future in tuple(busy.items()):
                        if future.done():
                            busy.pop(key)
                            if error := future.exception():
                                logger.warning("feishu_work_retry", error_type=type(error).__name__)
                    if len(busy) < 6 and (claimed := self.store.claim(exclude=busy)):
                        key = address(claimed["event"])
                        busy[key] = pool.submit(self.process, claimed)
                    now = time.monotonic()
                    if now >= next_poll:
                        next_poll = now + 2
                        contexts = self.store.list_contexts()
                        for record in sorted(contexts, key=lambda row: last_polled.get(address(row), 0)):
                            key = address(record)
                            if key not in busy and len(busy) < 6 and self.has_background_work(record["context"]):
                                busy[key] = pool.submit(self.poll_owner, record)
                                last_polled[key] = now
                        if now >= next_cleanup:
                            self.cleanup_spool(contexts)
                            next_cleanup = now + 3600
                except Exception as error:
                    logger.warning("feishu_worker_loop_error", error_type=type(error).__name__)
                self.stop.wait(0.2)

    @staticmethod
    def has_background_work(context):
        now = time.time()
        return any((case.get("draft_id") and not case.get("draft_saved_notified"))
                   or case.get("final_invalidated")
                   or any(entry.get("expires_at", float("inf")) <= now for entry in case["files"])
                   or any(task["status"] == "processing" for task in case["tasks"])
                   for case in context.get("cases", {}).values())
