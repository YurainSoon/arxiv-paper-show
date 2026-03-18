#!/usr/bin/env python3
"""
llm_client.py — 基于 OpenAI 接口的 LLM 调用客户端

提供统一的接口调用 LLM，支持流式输出和日志记录。
"""

import logging
import time
from typing import Optional, Generator, Any
from dataclasses import dataclass

from openai import OpenAI

logger = logging.getLogger("llm_client")


@dataclass
class LLMResponse:
    """LLM 响应结果"""
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    elapsed_time: float  # 请求耗时(秒)
    thinking_content: str = ""  # thinking 模型的思考内容（如有）


# Thinking 模型特殊 token 分隔符
THINKING_TOKEN_SEPARATOR = "\n</think>\n\n"


def strip_thinking_content(content: str) -> tuple:
    """
    处理 thinking 模型的输出，分离思考内容和实际响应
    
    Args:
        content: LLM 原始输出
        
    Returns:
        (actual_content, thinking_content): 实际响应内容和思考内容
    """
    if THINKING_TOKEN_SEPARATOR in content:
        parts = content.split(THINKING_TOKEN_SEPARATOR, 1)
        if len(parts) == 2:
            thinking_content = parts[0]
            actual_content = parts[1]
            # 清理 thinking 开头的 <think> 标签（如果有）
            if thinking_content.startswith("<think>"):
                thinking_content = thinking_content[7:]
            return actual_content.strip(), thinking_content.strip()
    return content, ""


class LLMClient:
    """
    LLM 调用客户端
    
    支持标准 OpenAI 接口调用，包括流式输出。
    """
    
    def __init__(
        self,
        base_url: str = "http://localhost:8000/v1",
        model: str = "Qwen.Qwen3-30B-A3B-Thinking-2507",
        api_key: str = "internal-dev-key",
        max_tokens: int = 8192,
        temperature: float = 0.7,
    ):
        """
        初始化 LLM 客户端
        
        Args:
            base_url: API 服务地址
            model: 模型名称
            api_key: API Key
            max_tokens: 最大输出 token 数
            temperature: 采样温度
        """
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.temperature = temperature
        
        self.client = OpenAI(
            base_url=base_url,
            api_key=api_key,
        )
        
        logger.info(
            "LLM Client initialized: base_url=%s, model=%s",
            base_url, model
        )
    
    @classmethod
    def from_config(cls, config: dict) -> "LLMClient":
        """从配置字典创建客户端"""
        llm_cfg = config.get("llm", {})
        return cls(
            base_url=llm_cfg.get("base_url", "http://localhost:8000/v1"),
            model=llm_cfg.get("model", "Qwen.Qwen3-30B-A3B-Thinking-2507"),
            api_key=llm_cfg.get("api_key", "internal-dev-key"),
            max_tokens=llm_cfg.get("max_tokens", 8192),
            temperature=llm_cfg.get("temperature", 0.7),
        )
    
    def chat(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stream: bool = False,
    ) -> LLMResponse:
        """
        发送聊天请求
        
        Args:
            prompt: 用户提示词
            system_prompt: 系统提示词（可选）
            temperature: 采样温度（可选，覆盖默认值）
            max_tokens: 最大输出 token（可选，覆盖默认值）
            stream: 是否流式输出
            
        Returns:
            LLMResponse: 响应结果
        """
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        
        return self.chat_messages(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=stream,
        )
    
    def chat_messages(
        self,
        messages: list,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stream: bool = False,
    ) -> LLMResponse:
        """
        发送多轮对话请求
        
        Args:
            messages: 消息列表 [{"role": "user/assistant/system", "content": "..."}]
            temperature: 采样温度（可选）
            max_tokens: 最大输出 token（可选）
            stream: 是否流式输出
            
        Returns:
            LLMResponse: 响应结果
        """
        temp = temperature if temperature is not None else self.temperature
        max_tok = max_tokens if max_tokens is not None else self.max_tokens
        
        logger.info("Sending request to LLM: messages=%d, temperature=%.2f, max_tokens=%d",
                    len(messages), temp, max_tok)
        
        start_time = time.time()
        
        try:
            if stream:
                return self._chat_stream(messages, temp, max_tok, start_time)
            else:
                return self._chat_sync(messages, temp, max_tok, start_time)
        except Exception as e:
            logger.error("LLM call failed: %s", e)
            raise
    
    def _chat_sync(
        self,
        messages: list,
        temperature: float,
        max_tokens: int,
        start_time: float,
    ) -> LLMResponse:
        """同步请求"""
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
        )
        
        elapsed = time.time() - start_time
        raw_content = response.choices[0].message.content or ""
        usage = response.usage
        
        # 处理 thinking 模型的输出
        content, thinking_content = strip_thinking_content(raw_content)
        
        if thinking_content:
            logger.debug("检测到 thinking 模型输出，已分离思考内容 (%d 字符)", len(thinking_content))
        
        logger.info(
            "LLM 响应完成: tokens=%d (prompt=%d, completion=%d), 耗时=%.2fs",
            usage.total_tokens if usage else 0,
            usage.prompt_tokens if usage else 0,
            usage.completion_tokens if usage else 0,
            elapsed
        )
        
        return LLMResponse(
            content=content,
            model=response.model,
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            total_tokens=usage.total_tokens if usage else 0,
            elapsed_time=elapsed,
            thinking_content=thinking_content,
        )
    
    def _chat_stream(
        self,
        messages: list,
        temperature: float,
        max_tokens: int,
        start_time: float,
    ) -> LLMResponse:
        """流式请求（收集完整响应）"""
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        
        content_parts = []
        for chunk in response:
            if chunk.choices and chunk.choices[0].delta.content:
                content_parts.append(chunk.choices[0].delta.content)
        
        elapsed = time.time() - start_time
        raw_content = "".join(content_parts)
        
        # 处理 thinking 模型的输出
        content, thinking_content = strip_thinking_content(raw_content)
        
        logger.info("LLM 流式响应完成: 内容长度=%d, 耗时=%.2fs",
                    len(content), elapsed)
        
        # 流式模式下没有 usage 信息，估算 token 数
        estimated_tokens = len(raw_content) // 4
        
        return LLMResponse(
            content=content,
            model=self.model,
            prompt_tokens=0,
            completion_tokens=estimated_tokens,
            total_tokens=estimated_tokens,
            elapsed_time=elapsed,
            thinking_content=thinking_content,
        )
    
    def stream_chat(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> Generator[str, None, None]:
        """
        流式生成响应
        
        Yields:
            str: 每个 token 片段
        """
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        
        temp = temperature if temperature is not None else self.temperature
        max_tok = max_tokens if max_tokens is not None else self.max_tokens
        
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temp,
            max_tokens=max_tok,
            stream=True,
        )
        
        for chunk in response:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content


def test_client():
    """测试客户端"""
    logging.basicConfig(level=logging.INFO)
    
    client = LLMClient()
    response = client.chat("你好，请介绍一下你自己。")
    print("="*50)
    print("响应内容:")
    print(response.content)
    print("="*50)
    print(f"Tokens: {response.total_tokens}")
    print(f"耗时: {response.elapsed_time:.2f}s")


if __name__ == "__main__":
    test_client()
