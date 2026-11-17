"""
Shared LangChain LLM client and prompt loader.
All LLM calls go through here with retry logic and JSON parsing.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Type
from urllib.parse import urlsplit

import yaml
import httpx
from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import JsonOutputParser
from openai import APIConnectionError, OpenAIError
from pydantic import BaseModel
from tenacity import (
    retry,
    retry_if_exception,
    wait_exponential_jitter,
)

from core.config import get_settings
from core.logging_config import get_logger
from core.model_settings import ModelConfig, get_model_config

logger = get_logger(__name__)
settings = get_settings()

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"


def _build_llm(config: ModelConfig, *, timeout: float | None = None) -> ChatOpenAI:
    return ChatOpenAI(
        model=config.model,
        openai_api_key=config.api_key,
        openai_api_base=config.base_url,
        timeout=timeout if timeout is not None else httpx.Timeout(120, connect=8, write=25, pool=10),
        temperature=0,
        max_retries=0,  # retries handled by tenacity below
        model_kwargs={"response_format": {"type": "json_object"}},
    )


_get_llm = lru_cache(maxsize=8)(_build_llm)


def load_prompt(name: str) -> dict[str, str]:
    """Load a prompt template from the prompts directory."""
    path = PROMPTS_DIR / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_chain(prompt_name: str, pydantic_model: Type[BaseModel]):
    """Build a LangChain LCEL chain: prompt | llm | json_parser."""
    templates = load_prompt(prompt_name)
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", templates["system_template"]),
            ("human", templates["human_template"]),
        ]
    )
    llm = _get_llm(get_model_config())
    parser = JsonOutputParser(pydantic_object=pydantic_model)
    return prompt | llm | parser


class ModelCallError(RuntimeError):
    def __init__(self, status: int | None, *, transport: bool = False):
        self.status = status
        self.transport = transport
        if transport:
            message = "连接模型服务失败，已自动重试。请检查网络或代理，恢复后可重新分析。"
        else:
            message = f"模型调用失败（HTTP {status}）。" if status else "无法连接模型服务。"
        super().__init__(message)

    @property
    def authorization_failed(self) -> bool:
        return self.status in {401, 402, 403}


def log_model_transport_failure(error: APIConnectionError, config: ModelConfig, *, operation: str) -> None:
    causes = []
    cause = error
    while cause is not None and len(causes) < 8:
        causes.append({"type": type(cause).__name__, "errno": getattr(cause, "errno", None),
                       "winerror": getattr(cause, "winerror", None)})
        cause = cause.__cause__
    logger.warning("model_transport_failed", host=urlsplit(config.base_url).hostname,
                   operation=operation, causes=causes)


def _stop_model_attempt(state) -> bool:
    error = state.outcome.exception() if state.outcome and state.outcome.failed else None
    limit = max(settings.MAX_LLM_RETRIES, settings.MAX_LLM_TRANSPORT_RETRIES) if (
        isinstance(error, ModelCallError) and error.transport) else settings.MAX_LLM_RETRIES
    return state.attempt_number >= limit


async def invoke_with_retry(chain, inputs: dict[str, Any]) -> dict[str, Any]:
    """Invoke a LangChain chain with exponential backoff retries."""

    @retry(
        stop=_stop_model_attempt,
        wait=wait_exponential_jitter(
            initial=settings.LLM_RETRY_MIN_WAIT,
            max=settings.LLM_RETRY_MAX_WAIT,
        ),
        retry=retry_if_exception(lambda error: isinstance(error, Exception)
                                 and not (isinstance(error, ModelCallError) and error.authorization_failed)),
        reraise=True,
    )
    async def _invoke():
        try:
            return await chain.ainvoke(inputs)
        except OpenAIError as error:
            transport = isinstance(error, APIConnectionError)
            if transport:
                log_model_transport_failure(error, get_model_config(), operation="analysis")
            status = getattr(error, "status_code", None)
            raise ModelCallError(status, transport=transport) from None

    return await _invoke()


async def probe_model(config: ModelConfig) -> None:
    llm = _build_llm(config, timeout=12)
    try:
        response = await llm.bind(max_tokens=256).ainvoke(
            'This is a connection test. Return just this JSON object: {"ok": true}.'
        )
    except APIConnectionError as error:
        log_model_transport_failure(error, config, operation="probe")
        raise
    finally:
        await llm.root_async_client.close()
        llm.root_client.close()
    if JsonOutputParser().invoke(response) != {"ok": True}:
        raise ValueError("模型未返回预期的 JSON。")
