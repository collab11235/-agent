"""Conversation preferences and current-connection card action evidence."""
from dataclasses import asdict, dataclass
from time import time
from typing import Literal

from core.config import get_settings
from server.storage import configuration


QueryScope = Literal["current", "mine"]
_PREFERENCES = "feishu_dialogue"
_CARD_ACTIONS = "feishu_card_action"


@dataclass(frozen=True)
class DialoguePreferences:
    enabled: bool = False
    default_scope: QueryScope = "current"
    quiet: bool = False
    completion_reminder: bool = False


def load_preferences() -> DialoguePreferences:
    row = configuration.load(_PREFERENCES, "preferences") if get_settings().DATABASE_URL else None
    return DialoguePreferences(**(row or {}))


def save_preferences(preferences: DialoguePreferences) -> None:
    configuration.write(_PREFERENCES, "preferences", asdict(preferences))


def record_card_action(revision: str) -> None:
    if get_settings().DATABASE_URL:
        configuration.write(_CARD_ACTIONS, revision, {"verified_at": time()})


def card_action_verified_at(revision: str) -> float | None:
    row = configuration.load(_CARD_ACTIONS, revision) if get_settings().DATABASE_URL else None
    return row["verified_at"] if row else None
