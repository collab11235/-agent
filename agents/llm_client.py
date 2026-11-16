"""
Shared LangChain LLM client and prompt loader.
All LLM calls go through here with retry logic and JSON parsing.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Type

import yaml
from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import JsonOutputParser
from openai import OpenAIError
from pydantic import BaseModel
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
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
        timeout=timeout,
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
    def __init__(self, status: int | None):
        self.status = status
        super().__init__(f"模型调用失败（HTTP {status}）。" if status else "无法连接模型服务。")

    @property
    def authorization_failed(self) -> bool:
        return self.status in {401, 402, 403}


async def invoke_with_retry(chain, inputs: dict[str, Any]) -> dict[str, Any]:
    """Invoke a LangChain chain with exponential backoff retries."""

    @retry(
        stop=stop_after_attempt(settings.MAX_LLM_RETRIES),
        wait=wait_exponential(
            min=settings.LLM_RETRY_MIN_WAIT,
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
            status = getattr(error, "status_code", None)
            raise ModelCallError(status) from None

    return await _invoke()


async def probe_model(config: ModelConfig) -> None:
    llm = _build_llm(config, timeout=12)
    try:
        response = await llm.bind(max_tokens=256).ainvoke(
            'This is a connection test. Return just this JSON object: {"ok": true}.'
        )
    finally:
        await llm.root_async_client.close()
        llm.root_client.close()
    if JsonOutputParser().invoke(response) != {"ok": True}:
        raise ValueError("模型未返回预期的 JSON。")
