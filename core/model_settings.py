"""Effective model configuration and task-local pinning for analysis batches."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.fernet import Fernet, InvalidToken

from core.config import get_settings


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str = field(repr=False)

    @property
    def cache_key(self) -> str:
        config = json.dumps((self.base_url, self.model, self.api_key))
        return hashlib.sha256(config.encode()).hexdigest()

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key and self.api_key not in {"changeme", "your_xai_api_key_here"})


class ModelSettingsError(RuntimeError):
    pass


_active_model: ContextVar[ModelConfig | None] = ContextVar("active_model", default=None)


@contextmanager
def use_model_config(config: ModelConfig):
    token = _active_model.set(config)
    try:
        yield
    finally:
        _active_model.reset(token)


def _directory() -> Path:
    return Path(get_settings().CACHE_DIR) / "model-settings"


def settings_cipher(*, create_key: bool = False) -> Fernet:
    """Use the workbench's existing encryption key for protected settings."""
    configured_key = get_settings().MODEL_SETTINGS_ENCRYPTION_KEY.get_secret_value()
    if configured_key:
        return Fernet(configured_key.encode())
    key_path = _directory() / "key"
    if create_key and not key_path.exists():
        key_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Publish the completed file without replacing a key written by another process.
        with NamedTemporaryFile(dir=key_path.parent, delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(Fernet.generate_key())
        try:
            try:
                os.link(temp_path, key_path)
            except FileExistsError:
                pass
        finally:
            temp_path.unlink(missing_ok=True)
    return Fernet(key_path.read_bytes())


def load_model_config() -> ModelConfig:
    settings = get_settings()
    try:
        encrypted = (_directory() / "provider.enc").read_bytes()
    except FileNotFoundError:
        return ModelConfig(settings.XAI_BASE_URL.rstrip("/"), settings.MODEL_NAME, settings.XAI_API_KEY)
    except OSError:
        raise ModelSettingsError("无法读取模型配置。") from None
    try:
        return ModelConfig(**json.loads(settings_cipher().decrypt(encrypted)))
    except (InvalidToken, OSError, TypeError, ValueError):
        raise ModelSettingsError("无法解密模型配置，请检查服务端的加密密钥。") from None


def get_model_config() -> ModelConfig:
    return _active_model.get() or load_model_config()


def store_model_config(config: ModelConfig) -> None:
    directory = _directory()
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        encrypted = settings_cipher(create_key=not (directory / "provider.enc").exists()).encrypt(
            json.dumps(asdict(config)).encode()
        )
        with NamedTemporaryFile(dir=directory, delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(encrypted)
        try:
            temp_path.replace(directory / "provider.enc")
        finally:
            temp_path.unlink(missing_ok=True)
    except (OSError, ValueError):
        raise ModelSettingsError("无法保存模型配置，请检查服务端的存储权限和加密密钥。") from None
