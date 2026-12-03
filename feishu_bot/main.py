"""Run the Feishu adapter with the workbench's existing PostgreSQL settings."""
from __future__ import annotations

import argparse
import threading
from pathlib import Path

from core.config import get_settings
from core.logging_config import get_logger, setup_logging
from feishu_bot.client import FeishuClient, run_websocket
from feishu_bot.conversation import Conversation
from feishu_bot.resume_api import ResumeAPI
from feishu_bot.store import Store
from feishu_bot.worker import Worker
from server.storage import feishu_dialogue_settings, feishu_settings


logger = get_logger(__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision")
    args = parser.parse_args()
    setup_logging()
    cfg = get_settings()
    connection = feishu_settings.load_config()
    if (connection.managed or args.revision) and not connection.enabled:
        return
    if args.revision and connection.revision != args.revision:
        return
    if not cfg.DATABASE_URL or not connection.configured:
        raise SystemExit("飞书接入配置不完整。须配置数据库、企业应用、内部令牌、租户和允许用户。")

    state = "starting"
    changed = threading.Event()
    changed.set()
    stopped = threading.Event()

    def on_state(value):
        nonlocal state
        state = value
        changed.set()

    def report_listener():
        while not stopped.is_set():
            changed.wait(feishu_settings.HEARTBEAT_SECONDS)
            changed.clear()
            if stopped.is_set():
                return
            try:
                feishu_settings.record_listener(connection.revision, state)
            except Exception as error:
                logger.warning("feishu_status_write_failed", error_type=type(error).__name__)

    store = Store(cfg.DATABASE_URL)
    store.initialize()
    platform = FeishuClient(connection.app_id, connection.app_secret)
    backend = ResumeAPI(cfg.FEISHU_BACKEND_URL, connection.internal_token)
    conversation = Conversation(backend, platform, Path(cfg.UPLOAD_DIR) / "feishu-inbox",
                                connection.workbench_url, save_pending=store.update_context,
                                dialogue_preferences=feishu_dialogue_settings.load_preferences)
    worker = Worker(store, conversation, platform, settings=connection)
    processing = threading.Thread(target=worker.run, name="feishu-worker", daemon=True)
    reporter = threading.Thread(target=report_listener, name="feishu-status", daemon=True)
    processing.start()
    reporter.start()
    try:
        run_websocket(connection.app_id, connection.app_secret, worker.accept, on_state)
    finally:
        stopped.set()
        changed.set()
        reporter.join(timeout=5)
        worker.stop.set()
        processing.join(timeout=10)
        backend.close()
        platform.close()


if __name__ == "__main__":
    main()
