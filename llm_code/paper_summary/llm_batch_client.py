#!/usr/bin/env python3
"""
llm_batch_client.py — 支持 vLLM 批量处理的 LLM 客户端

提供批量请求接口，充分利用 vLLM 的批处理能力。
支持两种模式：
1. HTTP API 模式（OpenAI 兼容）：通过并发请求实现批处理
2. Native 模式：直接使用 vLLM Python API，一次性输入 List[str] 批量推理
"""

import logging
import time
import asyncio
from typing import List, Optional, Dict, Any, Union
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor

try:
    from vllm import LLM, SamplingParams
    VLLM_AVAILABLE = True
except ImportError:
    VLLM_AVAILABLE = False

from openai import OpenAI

logger = logging.getLogger("llm_batch_client")
logging.getLogger("httpx").setLevel(logging.WARNING)


@dataclass
class BatchLLMResponse:
    """批量 LLM 响应结果"""
    contents: List[str]  # 响应内容列表
    successes: List[bool]  # 每个请求是否成功
    errors: List[Optional[str]]  # 错误信息（如有）
    elapsed_time: float  # 总请求耗时(秒)
    
    @property
    def success_count(self) -> int:
        return sum(self.successes)
    
    @property
    def failure_count(self) -> int:
        return len(self.successes) - self.success_count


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


class BatchLLMClient:
    """
    支持批量处理的 LLM 客户端
    
    支持两种模式：
    1. HTTP 模式（默认）：使用 OpenAI 兼容 API，通过并发请求实现批量生成
    2. Native 模式：直接使用 vLLM Python API，一次性批量推理（更高效）
    
    Native 模式需要安装 vllm 包，并且模型在本地可访问。
    """
    
    def __init__(
        self,
        base_url: str = "http://localhost:8000/v1",
        model: str = "Qwen.Qwen3-30B-A3B-Thinking-2507",
        api_key: str = "internal-dev-key",
        max_tokens: int = 8192,
        temperature: float = 0.7,
        max_concurrent: int = 32,  # HTTP 模式最大并发数
        mode: str = "http",  # "http" 或 "native"
        model_path: Optional[str] = None,  # Native 模式模型路径
        tensor_parallel_size: int = 1,  # Native 模式张量并行
        gpu_memory_utilization: float = 0.9,  # Native 模式 GPU 内存利用率
    ):
        """
        初始化批量 LLM 客户端
        
        Args:
            base_url: API 服务地址（HTTP 模式）
            model: 模型名称
            api_key: API Key
            max_tokens: 最大输出 token 数
            temperature: 采样温度
            max_concurrent: 最大并发请求数（HTTP 模式）
            mode: 运行模式，"http" 或 "native"
            model_path: 模型路径（Native 模式，None 则使用 model 参数）
            tensor_parallel_size: 张量并行大小（Native 模式）
            gpu_memory_utilization: GPU 内存利用率（Native 模式）
        """
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.max_concurrent = max_concurrent
        self.mode = mode
        self.model_path = model_path or model
        self.tensor_parallel_size = tensor_parallel_size
        self.gpu_memory_utilization = gpu_memory_utilization
        
        self.client = None
        self.vllm_model = None
        
        if mode == "http":
            self.client = OpenAI(
                base_url=base_url,
                api_key=api_key,
            )
            logger.info(
                "Batch LLM Client initialized (HTTP mode): base_url=%s, model=%s, max_concurrent=%d",
                base_url, model, max_concurrent
            )
        elif mode == "native":
            if not VLLM_AVAILABLE:
                raise ImportError("vLLM is not installed. Install it with: pip install vllm")
            logger.info(
                "Batch LLM Client initializing (Native mode): model_path=%s, tensor_parallel=%d",
                self.model_path, tensor_parallel_size
            )
            self.vllm_model = LLM(
                model=self.model_path,
                tensor_parallel_size=tensor_parallel_size,
                gpu_memory_utilization=gpu_memory_utilization,
                trust_remote_code=True,
            )
            logger.info("vLLM model loaded successfully")
        else:
            raise ValueError(f"Unknown mode: {mode}. Use 'http' or 'native'.")
    
    @classmethod
    def from_config(cls, config: dict) -> "BatchLLMClient":
        """从配置字典创建客户端"""
        llm_cfg = config.get("llm", {})
        return cls(
            base_url=llm_cfg.get("base_url", "http://localhost:8000/v1"),
            model=llm_cfg.get("model", "Qwen.Qwen3-30B-A3B-Thinking-2507"),
            api_key=llm_cfg.get("api_key", "internal-dev-key"),
            max_tokens=llm_cfg.get("max_tokens", 8192),
            temperature=llm_cfg.get("temperature", 0.7),
            max_concurrent=llm_cfg.get("max_concurrent", 32),
            mode=llm_cfg.get("mode", "http"),
            model_path=llm_cfg.get("model_path"),
            tensor_parallel_size=llm_cfg.get("tensor_parallel_size", 1),
            gpu_memory_utilization=llm_cfg.get("gpu_memory_utilization", 0.9),
        )
    
    def _single_chat(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> tuple:
        """
        单个请求
        
        Returns:
            (content, error): 成功时 error 为 None，失败时 content 为空字符串
        """
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        
        temp = temperature if temperature is not None else self.temperature
        max_tok = max_tokens if max_tokens is not None else self.max_tokens
        
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temp,
                max_tokens=max_tok,
                stream=False,
            )
            
            raw_content = response.choices[0].message.content or ""
            # 处理 thinking 模型的输出
            content, _ = strip_thinking_content(raw_content)
            
            return content, None
            
        except Exception as e:
            logger.error("Single LLM request failed: %s", e)
            return "", str(e)
    
    def _build_chat_prompt(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
    ) -> str:
        """
        构建完整的聊天提示词（用于 native 模式）
        
        使用 ChatML 格式或模型的 chat template
        """
        # 简单的 ChatML 格式
        parts = []
        if system_prompt:
            parts.append(f"<|im_start|>system\n{system_prompt}<|im_end|>")
        parts.append(f"<|im_start|>user\n{prompt}<|im_end|>")
        parts.append("<|im_start|>assistant\n")
        return "\n".join(parts)
    
    def _batch_native(
        self,
        prompts: List[str],
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        show_progress: bool = True,
    ) -> BatchLLMResponse:
        """
        使用 vLLM Native API 进行批量推理
        
        直接将所有 prompts 作为 List[str] 一次性输入 vLLM，
        充分利用 GPU 批处理能力。
        """
        start_time = time.time()
        
        temp = temperature if temperature is not None else self.temperature
        max_tok = max_tokens if max_tokens is not None else self.max_tokens
        
        # 构建采样参数
        sampling_params = SamplingParams(
            temperature=temp,
            max_tokens=max_tok,
            stop=["<|im_end|>"],  # ChatML stop token
        )
        
        # 构建完整的提示词列表
        full_prompts = [
            self._build_chat_prompt(prompt, system_prompt)
            for prompt in prompts
        ]
        
        if show_progress:
            print(f"    vLLM Native: 批量推理 {len(prompts)} 个请求...")
        
        try:
            # 一次性批量推理
            outputs = self.vllm_model.generate(full_prompts, sampling_params)
            
            contents = []
            successes = []
            errors = []
            
            for output in outputs:
                if output.outputs:
                    raw_content = output.outputs[0].text
                    # 处理 thinking 模型的输出
                    content, _ = strip_thinking_content(raw_content)
                    contents.append(content.strip())
                    successes.append(True)
                    errors.append(None)
                else:
                    contents.append("")
                    successes.append(False)
                    errors.append("Empty output")
            
            elapsed = time.time() - start_time
            
            if show_progress:
                success_count = sum(successes)
                print(f"    vLLM Native: 完成 {success_count}/{len(prompts)} (耗时 {elapsed:.2f}s)")
            
            return BatchLLMResponse(
                contents=contents,
                successes=successes,
                errors=errors,
                elapsed_time=elapsed,
            )
            
        except Exception as e:
            logger.error("vLLM Native batch inference failed: %s", e)
            elapsed = time.time() - start_time
            return BatchLLMResponse(
                contents=[""] * len(prompts),
                successes=[False] * len(prompts),
                errors=[str(e)] * len(prompts),
                elapsed_time=elapsed,
            )
    
    def _batch_http(
        self,
        prompts: List[str],
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        show_progress: bool = True,
    ) -> BatchLLMResponse:
        """
        使用 HTTP API 进行批量请求（并发模式）
        """
        start_time = time.time()
        contents = [""] * len(prompts)
        successes = [False] * len(prompts)
        errors = [None] * len(prompts)
        
        completed = [0]  # 使用列表以便在闭包中修改
        total = len(prompts)
        
        def process_single(idx: int, prompt: str):
            content, error = self._single_chat(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            contents[idx] = content
            successes[idx] = error is None
            errors[idx] = error
            
            completed[0] += 1
            # 每 50 个或结束时显示进度
            if show_progress and (completed[0] % 50 == 0 or completed[0] == total):
                print(f"    LLM Progress: {completed[0]}/{total}")
        
        # 使用线程池并发执行
        with ThreadPoolExecutor(max_workers=self.max_concurrent) as executor:
            futures = [
                executor.submit(process_single, i, prompt)
                for i, prompt in enumerate(prompts)
            ]
            # 等待所有任务完成
            for future in futures:
                future.result()
        
        elapsed = time.time() - start_time
        
        success_count = sum(successes)
        logger.debug(
            "Batch LLM requests completed: Success=%d, Fail=%d, Time=%.2fs",
            success_count, len(prompts) - success_count, elapsed
        )
        
        return BatchLLMResponse(
            contents=contents,
            successes=successes,
            errors=errors,
            elapsed_time=elapsed,
        )
    
    def batch_chat(
        self,
        prompts: List[str],
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        show_progress: bool = True,
    ) -> BatchLLMResponse:
        """
        批量发送聊天请求
        
        根据初始化时的 mode 自动选择：
        - HTTP 模式：使用线程池并发发送请求
        - Native 模式：一次性输入 List[str] 批量推理
        
        Args:
            prompts: 提示词列表
            system_prompt: 系统提示词（所有请求共用）
            temperature: 采样温度
            max_tokens: 最大输出 token
            show_progress: 是否显示进度
            
        Returns:
            BatchLLMResponse: 批量响应结果
        """
        if not prompts:
            return BatchLLMResponse(
                contents=[],
                successes=[],
                errors=[],
                elapsed_time=0.0
            )
        
        logger.debug("Starting batch LLM requests (%s mode): %d requests", 
                    self.mode, len(prompts))
        
        if self.mode == "native":
            return self._batch_native(
                prompts=prompts,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                show_progress=show_progress,
            )
        else:
            return self._batch_http(
                prompts=prompts,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                show_progress=show_progress,
            )
    
    def _messages_to_prompt(self, messages: List[Dict[str, str]]) -> str:
        """将 messages 列表转换为 ChatML 格式的字符串"""
        parts = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            parts.append(f"<|im_start|>{role}\n{content}<|im_end|>")
        parts.append("<|im_start|>assistant\n")
        return "\n".join(parts)
    
    def _batch_native_with_messages(
        self,
        prompts_list: List[List[Dict[str, str]]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        show_progress: bool = True,
    ) -> BatchLLMResponse:
        """
        使用 vLLM Native API 进行批量推理（使用完整 messages）
        """
        start_time = time.time()
        
        temp = temperature if temperature is not None else self.temperature
        max_tok = max_tokens if max_tokens is not None else self.max_tokens
        
        sampling_params = SamplingParams(
            temperature=temp,
            max_tokens=max_tok,
            stop=["<|im_end|>"],
        )
        
        # 将 messages 转换为完整的提示词
        full_prompts = [
            self._messages_to_prompt(messages)
            for messages in prompts_list
        ]
        
        if show_progress:
            print(f"    vLLM Native: 批量推理 {len(prompts_list)} 个请求...")
        
        try:
            outputs = self.vllm_model.generate(full_prompts, sampling_params)
            
            contents = []
            successes = []
            errors = []
            
            for output in outputs:
                if output.outputs:
                    raw_content = output.outputs[0].text
                    content, _ = strip_thinking_content(raw_content)
                    contents.append(content.strip())
                    successes.append(True)
                    errors.append(None)
                else:
                    contents.append("")
                    successes.append(False)
                    errors.append("Empty output")
            
            elapsed = time.time() - start_time
            
            if show_progress:
                success_count = sum(successes)
                print(f"    vLLM Native: 完成 {success_count}/{len(prompts_list)} (耗时 {elapsed:.2f}s)")
            
            return BatchLLMResponse(
                contents=contents,
                successes=successes,
                errors=errors,
                elapsed_time=elapsed,
            )
            
        except Exception as e:
            logger.error("vLLM Native batch inference (messages) failed: %s", e)
            elapsed = time.time() - start_time
            return BatchLLMResponse(
                contents=[""] * len(prompts_list),
                successes=[False] * len(prompts_list),
                errors=[str(e)] * len(prompts_list),
                elapsed_time=elapsed,
            )
    
    def _batch_http_with_messages(
        self,
        prompts_list: List[List[Dict[str, str]]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        show_progress: bool = True,
    ) -> BatchLLMResponse:
        """
        使用 HTTP API 进行批量请求（使用完整 messages，并发模式）
        """
        start_time = time.time()
        contents = [""] * len(prompts_list)
        successes = [False] * len(prompts_list)
        errors = [None] * len(prompts_list)
        
        temp = temperature if temperature is not None else self.temperature
        max_tok = max_tokens if max_tokens is not None else self.max_tokens
        
        completed = [0]
        total = len(prompts_list)
        
        def process_single(idx: int, messages: List[Dict[str, str]]):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=temp,
                    max_tokens=max_tok,
                    stream=False,
                )
                
                raw_content = response.choices[0].message.content or ""
                content, _ = strip_thinking_content(raw_content)
                
                contents[idx] = content
                successes[idx] = True
                
            except Exception as e:
                logger.debug("Single LLM request failed [%d]: %s", idx, e)
                contents[idx] = ""
                successes[idx] = False
                errors[idx] = str(e)
            
            completed[0] += 1
            if show_progress and (completed[0] % 50 == 0 or completed[0] == total):
                print(f"    LLM 进度: {completed[0]}/{total}")
        
        with ThreadPoolExecutor(max_workers=self.max_concurrent) as executor:
            futures = [
                executor.submit(process_single, i, messages)
                for i, messages in enumerate(prompts_list)
            ]
            for future in futures:
                future.result()
        
        elapsed = time.time() - start_time
        
        success_count = sum(successes)
        logger.debug(
            "批量 LLM 请求完成: 成功=%d, 失败=%d, 耗时=%.2fs",
            success_count, len(prompts_list) - success_count, elapsed
        )
        
        return BatchLLMResponse(
            contents=contents,
            successes=successes,
            errors=errors,
            elapsed_time=elapsed,
        )
    
    def batch_chat_with_prompts_list(
        self,
        prompts_list: List[List[Dict[str, str]]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        show_progress: bool = True,
    ) -> BatchLLMResponse:
        """
        批量发送聊天请求（使用完整的 messages 列表）
        
        根据初始化时的 mode 自动选择：
        - HTTP 模式：使用线程池并发发送请求
        - Native 模式：一次性输入批量推理
        
        Args:
            prompts_list: messages 列表的列表，每个元素是一个对话
            temperature: 采样温度
            max_tokens: 最大输出 token
            show_progress: 是否显示进度
            
        Returns:
            BatchLLMResponse: 批量响应结果
        """
        if not prompts_list:
            return BatchLLMResponse(
                contents=[],
                successes=[],
                errors=[],
                elapsed_time=0.0
            )
        
        logger.debug("Starting batch LLM requests (messages, %s mode): %d requests", 
                    self.mode, len(prompts_list))
        
        if self.mode == "native":
            return self._batch_native_with_messages(
                prompts_list=prompts_list,
                temperature=temperature,
                max_tokens=max_tokens,
                show_progress=show_progress,
            )
        else:
            return self._batch_http_with_messages(
                prompts_list=prompts_list,
                temperature=temperature,
                max_tokens=max_tokens,
                show_progress=show_progress,
            )


def test_batch_client():
    """测试批量客户端（HTTP 模式）"""
    logging.basicConfig(level=logging.INFO)
    
    client = BatchLLMClient(mode="http")
    
    prompts = [
        "1+1等于多少？",
        "什么是人工智能？",
        "请用一句话介绍Python。",
    ]
    
    response = client.batch_chat(prompts)
    
    print("="*50)
    for i, (content, success, error) in enumerate(zip(
        response.contents, response.successes, response.errors
    )):
        print(f"\n[请求 {i+1}] 成功={success}")
        if success:
            print(f"响应: {content[:200]}...")
        else:
            print(f"错误: {error}")
    print("="*50)
    print(f"总耗时: {response.elapsed_time:.2f}s")


def test_batch_client_native():
    """测试批量客户端（Native 模式）"""
    if not VLLM_AVAILABLE:
        print("vLLM not installed, skipping native mode test")
        return
    
    logging.basicConfig(level=logging.INFO)
    
    # 需要本地可访问的模型路径
    model_path = "Qwen/Qwen2.5-7B-Instruct"  # 示例路径
    
    client = BatchLLMClient(
        mode="native",
        model_path=model_path,
        tensor_parallel_size=1,
    )
    
    prompts = [
        "1+1等于多少？",
        "什么是人工智能？",
        "请用一句话介绍Python。",
    ]
    
    response = client.batch_chat(prompts)
    
    print("="*50)
    for i, (content, success, error) in enumerate(zip(
        response.contents, response.successes, response.errors
    )):
        print(f"\n[请求 {i+1}] 成功={success}")
        if success:
            print(f"响应: {content[:200]}...")
        else:
            print(f"错误: {error}")
    print("="*50)
    print(f"总耗时: {response.elapsed_time:.2f}s")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "native":
        test_batch_client_native()
    else:
        test_batch_client()
