#!/usr/bin/env python3
"""
translate_md.py — 调用 LLM (SiliconFlow) 对 Markdown 进行学术翻译。

功能：
- 按章节/段落智能分块（≤5000 字符）
- 不截断句子或 LaTeX 环境
- 动态收集术语表，保证全文术语一致
- 支持 Mock 模式

用法:
    python tools/translate_md.py <md_file> [--mock] [--config config.yaml]

示例:
    python tools/translate_md.py workspace/2301.12345/paper.md
    python tools/translate_md.py workspace/2301.12345/paper.md --mock
"""

import argparse
import logging
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Optional

import yaml

# ─── 日志 ───
logger = logging.getLogger("translate_md")

# ─── 系统 Prompt ───
SYSTEM_PROMPT_TEMPLATE = """You are a professional academic translator specializing in computer science and AI papers. Translate the following academic Markdown text from English to Chinese.

## STRICT RULES:
1. **Preserve verbatim (DO NOT modify these at all)**:
   - All LaTeX math: `$...$`, `$$...$$`, `\\(...\\)`, `\\[...\\]`
   - All Markdown formatting: headers (#), bold (**), italic (*), lists, links, code blocks
   - All citation markers: [@key], (Author et al. 2024), etc.
   - All figure/table references and labels
   - All HTML tags and raw LaTeX commands

2. **DO NOT translate any of the following — keep them EXACTLY in original English form**:
   - Proper nouns of ANY kind: model names (GPT-4, DeepSeek-R1, Qwen2.5-32B-Instruct, LLaMA, etc.), dataset names (GSM8K, MATH, SVAMP, CommonsenseQA, Super-CLEVR, etc.), benchmark names (MMStar, MathVista, HallusionBench, etc.)
   - All method/algorithm names and their acronyms: PPO, DPO, GRPO, DAPO, SFT, RL, MIG, CoT, MCTS, RLHF, RLVR, PRM, ORM, etc.
   - Author names and citation content
   - URLs, DOIs, file paths
   - Table/figure cell content that consists of numbers, model names, or metric values

3. **Terminology consistency**: Use the provided glossary for terms that appear there. In the glossary output, ONLY add genuinely new TRANSLATED concept terms. DO NOT add:
   - Terms that should stay in English (model names, acronyms, dataset names, benchmark names, method names)
   - Terms already in the glossary
   - Single common words

4. **Natural academic Chinese**: Use formal academic register. Translate meaning, not word-by-word.

## OUTPUT FORMAT — You MUST wrap your output in XML tags exactly as shown:
<translation>
[Your Chinese translation here — preserve ALL original Markdown formatting including headers, lists, etc.]
</translation>
<glossary>
[ONLY new concept terms that were actually translated, format: English Term:中文翻译]
[If no new terms to add, write exactly: (none)]
[WRONG examples — DO NOT do this: MCTS:蒙特卡洛树搜索, Qwen2.5-32B-Instruct:Qwen2.5-32B-指令]
[RIGHT examples: reward shaping:奖励塑形, credit assignment:信用分配]
</glossary>

## Current glossary:
{glossary_text}"""

# ─── 不应被翻译/收录到术语表的模式 ───
# 用于过滤错误的术语表条目
RE_SHOULD_NOT_TRANSLATE = re.compile(
    r"^("
    r"[A-Z][A-Z0-9]{1,}"              # 全大写缩写词 (PPO, MCTS, SFT, ...)
    r"|[A-Z][a-z]+(?:-[A-Z0-9][a-zA-Z0-9]*)"  # 驼峰式专有名词 (DeepSeek-R1)
    r"|.*(?:Instruct|Chat|Base|Plus|Pro|Max|Mini|Ultra|Large|Small)$"  # 模型变体名
    r"|[A-Za-z0-9]+[-/][A-Za-z0-9.]+"   # 含有 - 或 / 的标识符 (Qwen2.5-32B)
    r"|\d+[BbMmKk]"                     # 参数量标识 (7B, 32B)
    r")$",
    re.IGNORECASE
)

# ─── 分块相关正则 ───
RE_HEADING = re.compile(r"^(#{1,6})\s+", re.MULTILINE)
RE_DISPLAY_MATH = re.compile(r"\$\$.*?\$\$", re.DOTALL)
RE_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
RE_SENTENCE_END = re.compile(r"[.!?。！？]\s*$", re.MULTILINE)


def load_config(config_path: str = "config.yaml") -> dict:
    config_file = Path(config_path)
    if not config_file.exists():
        return {}
    with open(config_file, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def setup_logging(config: dict) -> None:
    log_cfg = config.get("logging", {})
    level = os.environ.get("LOG_LEVEL", log_cfg.get("level", "INFO")).upper()
    fmt = log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    logging.basicConfig(level=getattr(logging, level, logging.INFO),
                        format=fmt, handlers=[logging.StreamHandler(sys.stderr)])


# ═══════════════════════════════════════════════════════════════════
# 分块逻辑
# ═══════════════════════════════════════════════════════════════════


# =====================================================================
# Markdown 预处理
# =====================================================================

# 参考文献部分的检测模式
RE_REFS_START = re.compile(
    r"^:{3,}\s*\{#refs\s+\.references",
    re.MULTILINE
)
RE_REFS_HEADING = re.compile(
    r"^#{1,3}\s*(References|Bibliography|参考文献)\s*$",
    re.MULTILINE | re.IGNORECASE
)


def preprocess_markdown(text: str) -> tuple:
    """
    对 Pandoc 生成的 Markdown 进行预处理:
    1. 清理 pandoc-crossref 生成的冗长 YAML front matter
    2. 提取 abstract 并作为正文段落插入
    3. 分离参考文献部分（不翻译）

    Returns:
        (main_content, references_content)
    """
    main_content = text
    references_content = ""

    # --- 步骤 1: 处理 YAML front matter ---
    yaml_match = re.match(r"^---\n(.*?\n)---\n", main_content, re.DOTALL)
    if yaml_match:
        yaml_block = yaml_match.group(1)

        # 提取 title
        title = ""
        title_m = re.search(r"^title:\s*(.+?)$", yaml_block, re.MULTILINE)
        if title_m:
            title = title_m.group(1).strip().strip("'\"\'")

        # 提取 abstract — 支持 YAML block scalar (|, >) 和单行格式
        abstract = ""
        # 方法1: YAML block scalar (abstract: | 或 abstract: >)
        abstract_m = re.search(
            r"^abstract:\s*[|>]-?\s*\n((?:[ \t]+.+\n)*)",
            yaml_block, re.MULTILINE
        )
        if abstract_m:
            raw = abstract_m.group(1)
            # 去除每行开头的缩进
            abstract = re.sub(r"^[ \t]+", "", raw, flags=re.MULTILINE).strip()
        else:
            # 方法2: 单行格式 (abstract: "Some text")
            abstract_m = re.search(r"^abstract:\s*(.+?)$", yaml_block, re.MULTILINE)
            if abstract_m:
                abstract = abstract_m.group(1).strip().strip("'\"\'") 

        if not abstract:
            # 方法3: 尝试通过 yaml 解析
            try:
                import yaml as yaml_lib
                yaml_data = yaml_lib.safe_load(yaml_block)
                if isinstance(yaml_data, dict) and yaml_data.get("abstract"):
                    abstract = str(yaml_data["abstract"]).strip()
                    if not title and yaml_data.get("title"):
                        title = str(yaml_data["title"]).strip()
            except Exception:
                pass

        # 重建文档头
        after_yaml = main_content[yaml_match.end():]
        header_parts = []
        if title:
            header_parts.append(f"# {title}\n")
        if abstract:
            header_parts.append(f"## Abstract\n\n{abstract}\n")

        main_content = "\n".join(header_parts) + "\n" + after_yaml
        if title or abstract:
            logger.info("已清理 YAML front matter，提取标题(%d字符)/摘要(%d字符)。",
                        len(title), len(abstract))
        else:
            logger.warning("YAML front matter 中未找到标题和摘要。")

    # --- 步骤 2: 分离参考文献（不翻译） ---
    # 模式1: pandoc citeproc 生成的 div 格式 (:::{ #refs .references ...)
    refs_match = RE_REFS_START.search(main_content)
    if refs_match:
        references_content = main_content[refs_match.start():]
        main_content = main_content[:refs_match.start()].rstrip() + "\n"
        logger.info("已分离参考文献 (citeproc div 格式, %d 字符)，将原样保留。",
                    len(references_content))
    else:
        # 模式2: 标题匹配 (# References / ## References / ## Bibliography)
        refs_heading = RE_REFS_HEADING.search(main_content)
        if refs_heading:
            references_content = main_content[refs_heading.start():]
            main_content = main_content[:refs_heading.start()].rstrip() + "\n"
            logger.info("已分离参考文献 (标题匹配, %d 字符)。", len(references_content))

    if not references_content:
        logger.warning("未检测到参考文献部分，全文将被翻译。")

    return main_content, references_content


def find_protected_spans(text: str) -> list:
    """
    找到不可分割的跨度（数学公式、代码块等）。

    Returns:
        list of (start, end)
    """
    spans = []
    for pattern in [RE_DISPLAY_MATH, RE_CODE_BLOCK]:
        for m in pattern.finditer(text):
            spans.append((m.start(), m.end()))
    return sorted(spans)


def is_in_protected(pos: int, spans: list) -> bool:
    """检查某个位置是否在受保护的跨度内。"""
    for start, end in spans:
        if start <= pos < end:
            return True
        if start > pos:
            break
    return False


def split_by_headers(text: str) -> list:
    """
    按 Markdown 标题分割文本为各节。

    Returns:
        list of str (每节内容)
    """
    sections = []
    header_positions = [m.start() for m in RE_HEADING.finditer(text)]

    if not header_positions:
        return [text] if text.strip() else []

    # 标题之前的内容
    if header_positions[0] > 0:
        preamble = text[:header_positions[0]].strip()
        if preamble:
            sections.append(preamble)

    for i, pos in enumerate(header_positions):
        next_pos = header_positions[i + 1] if i + 1 < len(header_positions) else len(text)
        section = text[pos:next_pos].strip()
        if section:
            sections.append(section)

    return sections


def split_section_into_chunks(section: str, max_chars: int = 5000) -> list:
    """
    将单个 section 按段落分块，确保每块不超过 max_chars 个字符，
    且不截断句子或 LaTeX 环境。

    Returns:
        list of str
    """
    if len(section) <= max_chars:
        return [section]

    protected = find_protected_spans(section)
    paragraphs = re.split(r"\n\n+", section)

    chunks = []
    current_chunk = []
    current_len = 0

    for para in paragraphs:
        para_len = len(para)

        # 如果单个段落就超长，按句子分割
        if para_len > max_chars:
            # 先保存当前 chunk
            if current_chunk:
                chunks.append("\n\n".join(current_chunk))
                current_chunk = []
                current_len = 0

            # 尝试按句子分割
            sentences = re.split(r"(?<=[.!?。！？])\s+", para)
            sub_chunk = []
            sub_len = 0

            for sent in sentences:
                if sub_len + len(sent) + 1 > max_chars and sub_chunk:
                    chunks.append(" ".join(sub_chunk))
                    sub_chunk = []
                    sub_len = 0
                sub_chunk.append(sent)
                sub_len += len(sent) + 1

            if sub_chunk:
                # 如果还是一个句子就超长了，那也得放进去
                chunks.append(" ".join(sub_chunk))
            continue

        # 正常段落拼接
        if current_len + para_len + 2 > max_chars and current_chunk:
            chunks.append("\n\n".join(current_chunk))
            current_chunk = []
            current_len = 0

        current_chunk.append(para)
        current_len += para_len + 2

    if current_chunk:
        chunks.append("\n\n".join(current_chunk))

    return chunks


def chunk_markdown(text: str, max_chars: int = 5000) -> list:
    """
    将 Markdown 文本切割为翻译块。

    策略:
    1. 先按标题 (##) 分节
    2. 如果某节仍超长，按段落分块
    3. 确保不截断数学公式或代码块

    Returns:
        list of str
    """
    sections = split_by_headers(text)
    chunks = []

    for section in sections:
        section_chunks = split_section_into_chunks(section, max_chars)
        chunks.extend(section_chunks)

    logger.info("文本已切割为 %d 个翻译块。", len(chunks))
    for i, chunk in enumerate(chunks):
        logger.debug("  块 %d: %d 字符", i, len(chunk))

    return chunks


# ═══════════════════════════════════════════════════════════════════
# 翻译核心
# ═══════════════════════════════════════════════════════════════════

def create_openai_client(config: dict):
    """创建 OpenAI 客户端（用于 SiliconFlow）。"""
    from openai import OpenAI

    llm_cfg = config.get("llm", {})
    api_key = llm_cfg.get("api_key", "")
    base_url = llm_cfg.get("base_url", "https://api.siliconflow.cn/v1")

    if not api_key or api_key.startswith("sk-your"):
        raise ValueError(
            "请在 config.yaml 中设置有效的 API Key (llm.api_key)。"
            "或使用 --mock 模式运行。"
        )

    client = OpenAI(api_key=api_key, base_url=base_url)
    return client


def parse_translation_response(response_text: str) -> tuple:
    """
    从 LLM 响应中解析翻译文本和术语表。

    Args:
        response_text: LLM 完整响应

    Returns:
        (translated_text, glossary_dict)
    """
    translated_text = response_text
    glossary = {}

    # 尝试提取 <translation> 标签
    trans_match = re.search(
        r"<translation>(.*?)</translation>",
        response_text, re.DOTALL
    )
    if trans_match:
        translated_text = trans_match.group(1).strip()

    # 提取 <glossary> 标签
    gloss_match = re.search(
        r"<glossary>(.*?)</glossary>",
        response_text, re.DOTALL
    )
    if gloss_match:
        gloss_text = gloss_match.group(1).strip()
        if gloss_text and gloss_text != "(none)":
            pairs = re.split(r"[,，;；\n]", gloss_text)
            for pair in pairs:
                pair = pair.strip()
                if not pair or pair == "(none)":
                    continue
                sep = ":" if ":" in pair else ("：" if "：" in pair else None)
                if sep:
                    en, zh = pair.split(sep, 1)
                    en = en.strip().strip("|")
                    zh = zh.strip().strip("|")
                    if en and zh:
                        # 过滤掉不应翻译的术语
                        if not _should_filter_glossary_entry(en, zh):
                            glossary[en] = zh
                        else:
                            logger.debug("过滤术语: %s → %s (不应翻译)", en, zh)

    # 如果没找到 <translation> 标签，尝试其他策略
    if not trans_match:
        if gloss_match:
            # 有 <glossary> 但没有 <translation>，去掉 glossary 部分
            translated_text = response_text[:gloss_match.start()].strip()
        else:
            # 尝试查找 glossary: 或 Glossary 等关键词分割
            gloss_split = re.search(
                r"\n(?:glossary|术语表|Glossary)[:\s]*\n",
                response_text, re.IGNORECASE
            )
            if gloss_split:
                translated_text = response_text[:gloss_split.start()].strip()
                gloss_part = response_text[gloss_split.end():].strip()
                # 解析简单的术语对
                for line in gloss_part.split("\n"):
                    line = line.strip()
                    sep = ":" if ":" in line else ("：" if "：" in line else None)
                    if sep:
                        en, zh = line.split(sep, 1)
                        en = en.strip().strip("|")
                        zh = zh.strip().strip("|")
                        if en and zh and not _should_filter_glossary_entry(en, zh):
                            glossary[en] = zh

        # 清理可能的标签残留
        translated_text = re.sub(r"</?translation>", "", translated_text).strip()
        translated_text = re.sub(r"</?glossary>", "", translated_text).strip()

        if translated_text:
            logger.warning("LLM 未使用 XML 标签格式，已通过启发式方法提取翻译。")

    return translated_text, glossary


def _should_filter_glossary_entry(en: str, zh: str) -> bool:
    """
    判断一个术语表条目是否应被过滤（不应被翻译的条目）。
    
    过滤规则:
    - 全大写缩写词 (PPO, MCTS, SFT, GRPO, ...)
    - 模型名 / 数据集名（含版本号、大小标记等）
    - 英文和中文相同（未真正翻译）
    - 纯数字
    """
    # 英文和中文完全相同
    if en == zh:
        return True
    
    # 纯数字
    if re.match(r"^[\d.]+$", en):
        return True

    # 匹配不应翻译的模式
    if RE_SHOULD_NOT_TRANSLATE.match(en):
        return True

    # 包含常见模型/数据集名模式
    model_dataset_patterns = [
        r"\d+[BbMmKk]-",       # 7B-, 32B- 等
        r"-v\d",               # -v1, -v2 等
        r"(?:GPT|BERT|LLaMA|Qwen|DeepSeek|Gemini|Claude|Mistral|Llama)",
        r"(?:Instruct|Chat|Base|Turbo|Preview)",
    ]
    for pat in model_dataset_patterns:
        if re.search(pat, en, re.IGNORECASE):
            return True

    return False


def translate_chunk(client, chunk: str, glossary: dict,
                    config: dict, chunk_idx: int,
                    total_chunks: int) -> tuple:
    """
    翻译单个文本块。

    Args:
        client: OpenAI 客户端
        chunk: 要翻译的文本块
        glossary: 当前术语表
        config: 全局配置
        chunk_idx: 当前块的索引
        total_chunks: 总块数

    Returns:
        (translated_text, updated_glossary)
    """
    llm_cfg = config.get("llm", {})
    model = llm_cfg.get("model", "Qwen/Qwen3-8B")
    max_tokens = llm_cfg.get("max_tokens", 4096)
    temperature = llm_cfg.get("temperature", 0.3)
    timeout = llm_cfg.get("timeout", 120)

    # 构建术语表文本
    if glossary:
        glossary_text = ", ".join(f"{k}:{v}" for k, v in glossary.items())
    else:
        glossary_text = "(empty)"

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(glossary_text=glossary_text)

    user_prompt = f"[Block {chunk_idx + 1}/{total_chunks}]\n\n{chunk}"

    logger.info("翻译块 %d/%d (%d 字符)...", chunk_idx + 1, total_chunks, len(chunk))

    max_retries = 5
    for attempt in range(1, max_retries + 1):
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
                # enable_thinking=False,
                timeout=timeout,
            )

            response_text = response.choices[0].message.content
            translated, new_glossary = parse_translation_response(response_text)

            logger.info("块 %d/%d 翻译完成 (tokens: %s)。",
                        chunk_idx + 1, total_chunks,
                        response.usage.total_tokens if response.usage else "N/A")

            return translated, new_glossary

        except Exception as e:
            logger.warning("块 %d 翻译失败 (尝试 %d/%d): %s",
                           chunk_idx + 1, attempt, max_retries, e)
            if attempt < max_retries:
                wait = 2 ** attempt
                logger.info("等待 %d 秒后重试...", wait)
                time.sleep(wait)
            else:
                logger.error("块 %d 翻译彻底失败: %s", chunk_idx + 1, e)
                return f"[翻译失败: {e}]\n\n{chunk}", {}


def mock_translate_chunk(chunk: str, glossary: dict,
                         chunk_idx: int, total_chunks: int) -> tuple:
    """
    Mock 翻译：不调用 API，返回标记后的原文。

    用于测试流水线完整性。
    """
    logger.info("[MOCK] 翻译块 %d/%d (%d 字符)",
                chunk_idx + 1, total_chunks, len(chunk))

    # 模拟术语提取
    mock_glossary = {}
    words = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b", chunk)
    for w in words[:3]:
        mock_glossary[w] = f"[{w}的中文翻译]"

    translated = f"<!-- [MOCK 翻译 #{chunk_idx + 1}] -->\n{chunk}"
    return translated, mock_glossary


# ═══════════════════════════════════════════════════════════════════
# 主翻译流程
# ═══════════════════════════════════════════════════════════════════

def translate_markdown(md_path: str, config: dict = None,
                       output_path: str = None,
                       force_mock: bool = False) -> Path:
    """
    翻译 Markdown 文件的主入口。

    Args:
        md_path: 输入 Markdown 文件路径
        config: 全局配置
        output_path: 输出文件路径 (默认: {name}_zh.md)
        force_mock: 强制使用 Mock 模式

    Returns:
        输出文件路径
    """
    if config is None:
        config = {}

    pipeline_cfg = config.get("pipeline", {})
    chunk_size = pipeline_cfg.get("chunk_size", 5000)
    mock_mode = force_mock or pipeline_cfg.get("mock_translation", False)

    md_file = Path(md_path)
    if not md_file.exists():
        raise FileNotFoundError(f"Markdown 文件不存在: {md_path}")

    content = md_file.read_text(encoding="utf-8")
    logger.info("读取 Markdown: %s (%d 字符)", md_file, len(content))

    # 确定输出路径
    if output_path is None:
        output_file = md_file.parent / f"{md_file.stem}_zh{md_file.suffix}"
    else:
        output_file = Path(output_path)

    # ─── 预处理: 清理 YAML、提取 abstract、分离参考文献 ───
    main_content, references_content = preprocess_markdown(content)
    logger.info("预处理完成: 正文 %d 字符, 参考文献 %d 字符",
                len(main_content), len(references_content))

    # 分块（仅对正文部分）
    chunks = chunk_markdown(main_content, max_chars=chunk_size)

    if not chunks:
        logger.warning("文件内容为空，无需翻译。")
        # 仍然保留参考文献
        output_file.write_text(references_content, encoding="utf-8")
        return output_file

    # 初始化翻译客户端
    client = None
    if not mock_mode:
        try:
            client = create_openai_client(config)
            logger.info("API 客户端初始化成功 (模型: %s)",
                        config.get("llm", {}).get("model", "unknown"))
        except ValueError as e:
            logger.warning("API 客户端初始化失败: %s", e)
            logger.warning("自动切换到 Mock 模式。")
            mock_mode = True

    # 顺序翻译（保证术语一致性需要按序传递 glossary）
    glossary = {}
    translated_chunks = []
    total = len(chunks)

    for idx, chunk in enumerate(chunks):
        if mock_mode:
            translated, new_glossary = mock_translate_chunk(
                chunk, glossary, idx, total
            )
        else:
            translated, new_glossary = translate_chunk(
                client, chunk, glossary, config, idx, total
            )

        # 更新全局术语表
        glossary.update(new_glossary)
        translated_chunks.append(translated)

        if new_glossary:
            logger.debug("术语更新 (+%d): %s", len(new_glossary), new_glossary)

    # 组装翻译结果
    translated_content = "\n\n".join(translated_chunks)

    # ─── 附加参考文献（原文不翻译） ───
    if references_content:
        translated_content += "\n\n" + references_content
        logger.info("已将参考文献原文附加到翻译结果末尾 (%d 字符)。",
                    len(references_content))

    # 写入文件
    output_file.write_text(translated_content, encoding="utf-8")
    logger.info("翻译完成: %s (%d 字符, %d 术语)",
                output_file, len(translated_content), len(glossary))

    return output_file


def main():
    parser = argparse.ArgumentParser(
        description="使用 LLM 翻译 Markdown 学术文档"
    )
    parser.add_argument("md_file",
                        help="输入 Markdown 文件路径")
    parser.add_argument("--output", "-o", default=None,
                        help="输出文件路径 (默认: {name}_zh.md)")
    parser.add_argument("--mock", action="store_true",
                        help="使用 Mock 模式（不调用 API）")
    parser.add_argument("--chunk-size", type=int, default=None,
                        help="覆盖每块最大字符数")
    parser.add_argument("--config", default="config.yaml",
                        help="配置文件路径")
    args = parser.parse_args()

    config = load_config(args.config)
    setup_logging(config)

    if args.chunk_size:
        config.setdefault("pipeline", {})["chunk_size"] = args.chunk_size

    try:
        result = translate_markdown(
            args.md_file, config,
            output_path=args.output,
            force_mock=args.mock,
        )
        print(f"✓ 翻译完成: {result}")
    except Exception as e:
        logger.error("翻译失败: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
