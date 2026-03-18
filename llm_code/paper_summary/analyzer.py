#!/usr/bin/env python3
"""
analyzer.py — 论文分析核心流程

实现四步分析流程：
1. 价值判断：基于 Title + Introduction 判断是否值得阅读
2. Introduction 逻辑拆解：解构论证逻辑
3. 方法洞察：挖掘核心技术增量
4. 实验分析：挖掘实验中的关键洞察
"""

import logging
import re
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, List, Tuple
from enum import Enum

from llm_client import LLMClient, LLMResponse
from tex_parser import TexParser, PaperStructure, Section
from prompts import (
    format_value_judgment_prompt,
    format_intro_logic_prompt,
    format_method_insight_prompt,
    format_identify_method_sections_prompt,
    format_experiment_insight_prompt,
    format_identify_experiment_sections_prompt,
    format_extract_affiliations_prompt,
)

logger = logging.getLogger("analyzer")


class ReadingSuggestion(Enum):
    """阅读建议"""
    ESSENTIAL = "Essential"
    OPTIONAL = "Optional"
    SKIP = "Skip"
    UNKNOWN = "Unknown"


@dataclass
class ValueJudgmentResult:
    """价值判断结果"""
    score: int = 0
    suggestion: ReadingSuggestion = ReadingSuggestion.UNKNOWN
    analysis: str = ""
    raw_response: str = ""
    tokens_used: int = 0
    elapsed_time: float = 0.0


@dataclass
class IntroLogicResult:
    """Introduction 逻辑拆解结果"""
    logic_breakdown: str = ""
    raw_response: str = ""
    tokens_used: int = 0
    elapsed_time: float = 0.0


@dataclass
class MethodInsightResult:
    """方法洞察结果"""
    core_method: str = ""
    learnings: str = ""
    pitfalls: str = ""
    reading_value: str = ""
    raw_response: str = ""
    tokens_used: int = 0
    elapsed_time: float = 0.0


@dataclass
class ExperimentInsightResult:
    """实验分析结果"""
    insights: str = ""
    experiment_design: str = ""
    consistency_check: str = ""
    raw_response: str = ""
    tokens_used: int = 0
    elapsed_time: float = 0.0


@dataclass
class AnalysisResult:
    """完整分析结果"""
    arxiv_id: str = ""
    title: str = ""
    authors: List[str] = field(default_factory=list)
    affiliations: List[str] = field(default_factory=list)  # 作者单位
    abstract: str = ""
    
    # 四步分析结果
    value_judgment: Optional[ValueJudgmentResult] = None
    intro_logic: Optional[IntroLogicResult] = None
    method_insight: Optional[MethodInsightResult] = None
    experiment_insight: Optional[ExperimentInsightResult] = None
    
    # 调试信息
    introduction_text: str = ""
    method_text: str = ""
    method_sections: List[str] = field(default_factory=list)
    experiment_text: str = ""
    experiment_sections: List[str] = field(default_factory=list)
    
    def should_continue_analysis(self) -> bool:
        """判断是否应该继续分析"""
        if self.value_judgment is None:
            return False
        return self.value_judgment.suggestion in [
            ReadingSuggestion.ESSENTIAL,
            ReadingSuggestion.OPTIONAL
        ]


class PaperAnalyzer:
    """论文分析器"""
    
    # 方法相关章节的关键词匹配模式
    METHOD_KEYWORDS = [
        r"method", r"approach", r"model", r"methodology",
        r"framework", r"architecture", r"system", r"technique",
        r"proposed\s+\w+", r"our\s+\w+",
    ]
    
    # 实验相关章节的关键词匹配模式
    EXPERIMENT_KEYWORDS = [
        r"experiment", r"evaluation", r"result", r"empirical",
        r"ablation", r"analysis", r"case\s+stud", r"benchmark",
        r"performance", r"comparison",
    ]
    
    # 排除的章节关键词（方法部分）
    EXCLUDE_KEYWORDS = [
        r"related\s*work", r"background", r"preliminary", r"preliminaries",
        r"experiment", r"result", r"evaluation", r"conclusion",
        r"introduction", r"abstract", r"appendix", r"acknowledge",
    ]
    
    # 排除的章节关键词（实验部分）
    EXPERIMENT_EXCLUDE_KEYWORDS = [
        r"related\s*work", r"background", r"preliminary", r"preliminaries",
        r"method", r"approach", r"model", r"conclusion",
        r"introduction", r"abstract", r"appendix", r"acknowledge",
    ]
    
    def __init__(self, llm_client: LLMClient, debug: bool = True):
        """
        初始化分析器
        
        Args:
            llm_client: LLM 客户端
            debug: 是否输出调试信息
        """
        self.llm = llm_client
        self.tex_parser = TexParser()
        self.debug = debug
    
    def analyze(self, structure: PaperStructure, arxiv_id: str = "") -> AnalysisResult:
        """
        执行完整的四步分析
        
        Args:
            structure: 解析后的论文结构
            arxiv_id: arXiv ID（可选，用于日志）
            
        Returns:
            AnalysisResult: 分析结果
        """
        result = AnalysisResult(
            arxiv_id=arxiv_id,
            title=structure.title,
            authors=structure.authors,
            affiliations=[],  # 由 LLM 统一提取
            abstract=structure.abstract,
        )
        
        # 使用 LLM 提取作者单位
        if structure.raw_content:
            self._debug_print("\n[Preprocessing] Extracting affiliations using LLM...")
            result.affiliations = self._extract_affiliations_with_llm(structure.raw_content)
            if result.affiliations:
                self._debug_print(f"  [LLM Extraction] Found organizations: {result.affiliations}")
            else:
                self._debug_print("  [LLM Extraction] No organizations found.")
        
        # 获取 Introduction
        introduction = structure.get_introduction()
        if not introduction:
            logger.error("Introduction section not found")
            return result
        
        result.introduction_text = introduction
        self._debug_print("="*60)
        self._debug_print(f"Paper Title: {structure.title}")
        self._debug_print(f"Author Affiliations: {result.affiliations}")
        self._debug_print(f"Introduction Length: {len(introduction)} chars")
        self._debug_print("="*60)
        
        # ─── 第一步：价值判断 ───
        self._debug_print("\n[Step 1] Paper Value Judgment...")
        result.value_judgment = self._step1_value_judgment(
            structure.title, 
            introduction
        )
        
        self._debug_print(f"  Score: {result.value_judgment.score}/10")
        self._debug_print(f"  Suggestion: {result.value_judgment.suggestion.value}")
        self._debug_print(f"  Token: {result.value_judgment.tokens_used}, Time: {result.value_judgment.elapsed_time:.2f}s")
        
        # 判断是否继续
        if not result.should_continue_analysis():
            self._debug_print("\n[Skip] Paper judged not worth deep reading, skipping further analysis.")
            return result
        
        # ─── 第二步：Introduction 逻辑拆解 ───
        self._debug_print("\n[Step 2] Introduction Logic Breakdown...")
        result.intro_logic = self._step2_intro_logic(
            structure.title,
            introduction
        )
        self._debug_print(f"  Token: {result.intro_logic.tokens_used}, Time: {result.intro_logic.elapsed_time:.2f}s")
        
        # ─── 第三步：方法洞察 ───
        self._debug_print("\n[Step 3] Method Insight...")
        
        # 首先确定方法部分
        method_text, method_sections = self._identify_method_sections(structure)
        result.method_text = method_text
        result.method_sections = method_sections
        
        if method_text:
            self._debug_print(f"  Method Section Length: {len(method_text)} chars")
            self._debug_print(f"  Included Sections: {method_sections}")
            
            # 从价值判断中提取简要痛点
            intro_summary = result.value_judgment.analysis if result.value_judgment else ""
            
            result.method_insight = self._step3_method_insight(
                structure.title,
                intro_summary,
                method_text
            )
            self._debug_print(f"  Token: {result.method_insight.tokens_used}, Time: {result.method_insight.elapsed_time:.2f}s")
        else:
            logger.warning("Method section not found, skipping method insight.")
        
        # ─── 第四步：实验分析 ───
        self._debug_print("\n[Step 4] Experiment Analysis...")
        
        # 确定实验部分
        experiment_text, experiment_sections = self._identify_experiment_sections(structure)
        result.experiment_text = experiment_text
        result.experiment_sections = experiment_sections
        
        if experiment_text:
            self._debug_print(f"  Experiment Section Length: {len(experiment_text)} chars")
            self._debug_print(f"  Included Sections: {experiment_sections}")
            
            result.experiment_insight = self._step4_experiment_insight(
                structure.title,
                experiment_text
            )
            self._debug_print(f"  Token: {result.experiment_insight.tokens_used}, Time: {result.experiment_insight.elapsed_time:.2f}s")
        else:
            logger.warning("Experiment section not found, skipping experiment analysis.")
        
        self._debug_print("\n" + "="*60)
        self._debug_print("Analysis Completed!")
        self._debug_print("="*60)
        
        return result
    
    def _step1_value_judgment(
        self, 
        title: str, 
        introduction: str
    ) -> ValueJudgmentResult:
        """
        第一步：价值判断
        
        根据标题和 Introduction 判断论文是否值得阅读
        """
        prompt = format_value_judgment_prompt(title, introduction)
        
        try:
            response = self.llm.chat(prompt)
            
            result = ValueJudgmentResult(
                raw_response=response.content,
                tokens_used=response.total_tokens,
                elapsed_time=response.elapsed_time,
            )
            
            # 解析响应
            result.score = self._parse_score(response.content)
            result.suggestion = self._parse_suggestion(response.content)
            result.analysis = self._parse_analysis(response.content)
            
            return result
            
        except Exception as e:
            logger.error("价值判断失败: %s", e)
            return ValueJudgmentResult(analysis=f"Error: {e}")
    
    def _step2_intro_logic(
        self,
        title: str,
        introduction: str
    ) -> IntroLogicResult:
        """
        第二步：Introduction 逻辑拆解
        """
        prompt = format_intro_logic_prompt(title, introduction)
        
        try:
            response = self.llm.chat(prompt)
            
            return IntroLogicResult(
                logic_breakdown=response.content,
                raw_response=response.content,
                tokens_used=response.total_tokens,
                elapsed_time=response.elapsed_time,
            )
            
        except Exception as e:
            logger.error("Introduction 逻辑拆解失败: %s", e)
            return IntroLogicResult(logic_breakdown=f"Error: {e}")
    
    def _step3_method_insight(
        self,
        title: str,
        intro_summary: str,
        methodology: str
    ) -> MethodInsightResult:
        """
        第三步：方法洞察
        """
        # 如果方法文本过长，截断
        max_length = 15000  # 约 15K 字符
        if len(methodology) > max_length:
            methodology = methodology[:max_length] + "\n\n[... 内容已截断 ...]"
        
        prompt = format_method_insight_prompt(title, intro_summary, methodology)
        
        try:
            response = self.llm.chat(prompt)
            
            result = MethodInsightResult(
                raw_response=response.content,
                tokens_used=response.total_tokens,
                elapsed_time=response.elapsed_time,
            )
            
            # 解析各个部分
            result.core_method = self._extract_section(response.content, "核心方法")
            result.learnings = self._extract_section(response.content, "如果你精读，你能学到什么")
            result.pitfalls = self._extract_section(response.content, "避坑指南")
            result.reading_value = self._extract_section(response.content, "阅读性价比评分")
            
            return result
            
        except Exception as e:
            logger.error("方法洞察失败: %s", e)
            return MethodInsightResult(core_method=f"Error: {e}")
    
    def _identify_method_sections(
        self, 
        structure: PaperStructure
    ) -> Tuple[str, List[str]]:
        """
        确定论文的方法部分
        
        策略：
        1. 先用规则匹配章节标题
        2. 如果规则匹配失败，调用 LLM 判断
        
        Returns:
            (方法文本, 匹配的章节标题列表)
        """
        # 构建章节标题列表
        all_sections = structure.sections
        matched_sections = []
        
        # 规则匹配
        for section in all_sections:
            title_lower = section.title.lower()
            
            # 排除不相关章节
            if any(re.search(pattern, title_lower) for pattern in self.EXCLUDE_KEYWORDS):
                continue
            
            # 匹配方法相关关键词
            if any(re.search(pattern, title_lower) for pattern in self.METHOD_KEYWORDS):
                matched_sections.append(section)
        
        if matched_sections:
            # 规则匹配成功
            self._debug_print(f"  [规则匹配] 找到方法章节: {[s.title for s in matched_sections]}")
            method_text = "\n\n".join([
                f"## {s.title}\n\n{s.content}" for s in matched_sections
            ])
            return method_text, [s.title for s in matched_sections]
        
        # 规则匹配失败，调用 LLM
        self._debug_print("  [规则匹配失败] 调用 LLM 判断方法章节...")
        section_list = "\n".join([f"- {s.title}" for s in all_sections])
        
        prompt = format_identify_method_sections_prompt(section_list)
        
        try:
            response = self.llm.chat(prompt, max_tokens=512)
            llm_answer = response.content.strip()
            
            if "NOT_FOUND" in llm_answer:
                logger.warning("LLM 未能识别方法章节")
                return "", []
            
            # 解析 LLM 返回的章节标题
            llm_titles = [line.strip().lstrip("- ") for line in llm_answer.split("\n") if line.strip()]
            
            # 查找匹配的章节
            for section in all_sections:
                for llm_title in llm_titles:
                    if llm_title.lower() in section.title.lower() or section.title.lower() in llm_title.lower():
                        matched_sections.append(section)
                        break
            
            if matched_sections:
                self._debug_print(f"  [LLM 匹配] 找到方法章节: {[s.title for s in matched_sections]}")
                method_text = "\n\n".join([
                    f"## {s.title}\n\n{s.content}" for s in matched_sections
                ])
                return method_text, [s.title for s in matched_sections]
            
        except Exception as e:
            logger.error("LLM 识别方法章节失败: %s", e)
        
        return "", []
    
    def _step4_experiment_insight(
        self,
        title: str,
        experiments: str
    ) -> ExperimentInsightResult:
        """
        第四步：实验分析
        """
        # 如果实验文本过长，截断
        max_length = 20000  # 约 20K 字符
        if len(experiments) > max_length:
            experiments = experiments[:max_length] + "\n\n[... 内容已截断 ...]"
        
        prompt = format_experiment_insight_prompt(title, experiments)
        
        try:
            response = self.llm.chat(prompt)
            
            result = ExperimentInsightResult(
                raw_response=response.content,
                tokens_used=response.total_tokens,
                elapsed_time=response.elapsed_time,
            )
            
            # 解析各个部分
            result.insights = self._extract_section(response.content, "关键洞察")
            result.experiment_design = self._extract_section(response.content, "值得复刻的实验设计")
            result.consistency_check = self._extract_section(response.content, "逻辑一致性终审")
            
            return result
            
        except Exception as e:
            logger.error("实验分析失败: %s", e)
            return ExperimentInsightResult(insights=f"Error: {e}")
    
    def _identify_experiment_sections(
        self, 
        structure: PaperStructure
    ) -> Tuple[str, List[str]]:
        """
        确定论文的实验部分
        
        策略：
        1. 先用规则匹配章节标题
        2. 如果规则匹配失败，调用 LLM 判断
        
        Returns:
            (实验文本, 匹配的章节标题列表)
        """
        all_sections = structure.sections
        matched_sections = []
        
        # 规则匹配
        for section in all_sections:
            title_lower = section.title.lower()
            
            # 排除不相关章节
            if any(re.search(pattern, title_lower) for pattern in self.EXPERIMENT_EXCLUDE_KEYWORDS):
                continue
            
            # 匹配实验相关关键词
            if any(re.search(pattern, title_lower) for pattern in self.EXPERIMENT_KEYWORDS):
                matched_sections.append(section)
        
        if matched_sections:
            self._debug_print(f"  [规则匹配] 找到实验章节: {[s.title for s in matched_sections]}")
            experiment_text = "\n\n".join([
                f"## {s.title}\n\n{s.content}" for s in matched_sections
            ])
            return experiment_text, [s.title for s in matched_sections]
        
        # 规则匹配失败，调用 LLM
        self._debug_print("  [规则匹配失败] 调用 LLM 判断实验章节...")
        section_list = "\n".join([f"- {s.title}" for s in all_sections])
        
        prompt = format_identify_experiment_sections_prompt(section_list)
        
        try:
            response = self.llm.chat(prompt, max_tokens=512)
            llm_answer = response.content.strip()
            
            if "NOT_FOUND" in llm_answer:
                logger.warning("LLM 未能识别实验章节")
                return "", []
            
            # 解析 LLM 返回的章节标题
            llm_titles = [line.strip().lstrip("- ") for line in llm_answer.split("\n") if line.strip()]
            
            # 查找匹配的章节
            for section in all_sections:
                for llm_title in llm_titles:
                    if llm_title.lower() in section.title.lower() or section.title.lower() in llm_title.lower():
                        matched_sections.append(section)
                        break
            
            if matched_sections:
                self._debug_print(f"  [LLM 匹配] 找到实验章节: {[s.title for s in matched_sections]}")
                experiment_text = "\n\n".join([
                    f"## {s.title}\n\n{s.content}" for s in matched_sections
                ])
                return experiment_text, [s.title for s in matched_sections]
            
        except Exception as e:
            logger.error("LLM 识别实验章节失败: %s", e)
        
        return "", []
    
    def _extract_affiliations_with_llm(self, raw_content: str) -> List[str]:
        """
        使用 LLM 提取作者单位信息
        """
        # 提取论文开头部分（通常包含作者信息）
        # 找到 \begin{document} 之后到 \section 或 \begin{abstract} 之前的内容
        start_match = re.search(r"\\begin\{document\}", raw_content)
        end_match = re.search(r"\\(?:section|begin\{abstract\})", raw_content)
        
        if start_match and end_match and start_match.end() < end_match.start():
            snippet = raw_content[start_match.end():end_match.start()]
        else:
            # 如果找不到明确边界，取前 3000 字符
            snippet = raw_content[:3000]
        
        # 截断避免太长
        if len(snippet) > 2000:
            snippet = snippet[:2000]
        
        prompt = format_extract_affiliations_prompt(snippet)
        
        try:
            response = self.llm.chat(prompt, max_tokens=512)
            llm_answer = response.content.strip()
            
            if "NOT_FOUND" in llm_answer:
                return []
            
            # 解析 JSON 格式的单位列表
            affiliations = self._parse_affiliations_response(llm_answer)
            
            return affiliations
            
        except Exception as e:
            logger.error("LLM 提取单位失败: %s", e)
            return []
    
    def _parse_affiliations_response(self, response: str) -> List[str]:
        """
        解析 LLM 返回的单位列表
        
        期望格式：
        ```json
        ["机构1", "机构2"]
        ```
        """
        import json
        
        # 尝试提取 JSON 数组
        # 1. 先尝试从 ```json ... ``` 块中提取
        json_block_match = re.search(r"```(?:json)?\s*\n?\s*(\[.*?\])\s*\n?```", response, re.DOTALL)
        if json_block_match:
            try:
                return json.loads(json_block_match.group(1))
            except json.JSONDecodeError:
                pass
        
        # 2. 尝试直接解析整个响应为 JSON 数组
        try:
            # 查找响应中的 JSON 数组
            array_match = re.search(r"\[.*?\]", response, re.DOTALL)
            if array_match:
                result = json.loads(array_match.group(0))
                if isinstance(result, list):
                    return [str(item) for item in result if item]
        except json.JSONDecodeError:
            pass
        
        # 3. 降级处理：按行解析（兼容旧格式）
        affiliations = []
        for line in response.split("\n"):
            line = line.strip().lstrip("- •0123456789.）)")
            if line and not line.startswith("#") and len(line) > 2:
                # 过滤掉明显不是机构名的内容
                if not any(kw in line.lower() for kw in ["not_found", "无法", "没有", "找不到"]):
                    affiliations.append(line)
        
        return affiliations

    def _parse_score(self, text: str) -> int:
        """从响应中解析评分"""
        # 匹配 **Score:** 8 或 Score: 8/10 等格式
        patterns = [
            r"\*\*Score[:\*]*\s*(\d+)",
            r"Score[:\s]+(\d+)",
            r"评分[:\s：]+(\d+)",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                score = int(match.group(1))
                return min(max(score, 1), 10)  # 限制在 1-10
        
        return 5  # 默认中等评分
    
    def _parse_suggestion(self, text: str) -> ReadingSuggestion:
        """从响应中解析阅读建议"""
        text_lower = text.lower()
        
        if "essential" in text_lower:
            return ReadingSuggestion.ESSENTIAL
        elif "optional" in text_lower:
            return ReadingSuggestion.OPTIONAL
        elif "skip" in text_lower:
            return ReadingSuggestion.SKIP
        
        return ReadingSuggestion.UNKNOWN
    
    def _parse_analysis(self, text: str) -> str:
        """从响应中解析简要分析"""
        # 尝试提取 Brief Analysis / Critical Analysis 部分
        patterns = [
            r"\*\*Critical Analysis[:\*]*\s*(.*?)(?=\n\n|\Z)",
            r"Critical Analysis[:\s]*(.*?)(?=\n\n|\Z)",
            r"\*\*Brief Analysis[:\*]*\s*(.*?)(?=\n\n|\Z)",
            r"Brief Analysis[:\s]*(.*?)(?=\n\n|\Z)",
            r"简要分析[:\s：]*(.*?)(?=\n\n|\Z)",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
            if match:
                return match.group(1).strip()
        
        # 如果找不到，返回整个响应的前500字符
        return text[:500] if len(text) > 500 else text
    
    def _extract_section(self, text: str, section_name: str) -> str:
        """从响应中提取指定章节的内容"""
        # 匹配 **章节名:** 或 **章节名**
        pattern = rf"\*\*{re.escape(section_name)}[:\*]*\s*(.*?)(?=\*\*|\Z)"
        match = re.search(pattern, text, re.DOTALL)
        
        if match:
            return match.group(1).strip()
        
        return ""
    
    def _debug_print(self, message: str) -> None:
        """调试输出"""
        if self.debug:
            print(message)


def format_analysis_report(result: AnalysisResult) -> str:
    """
    格式化分析结果为 Markdown 报告
    
    Args:
        result: 分析结果
        
    Returns:
        Markdown 格式的报告
    """
    report = []
    
    # 标题
    report.append(f"# 论文分析报告")
    report.append("")
    report.append(f"**arXiv ID:** {result.arxiv_id}")
    report.append(f"**Title:** {result.title}")
    report.append(f"**Authors:** {', '.join(result.authors[:5])}")
    if len(result.authors) > 5:
        report.append(f" ... 等 {len(result.authors)} 位作者")
    
    # 作者单位
    if result.affiliations:
        report.append("")
        report.append(f"**Affiliations:** {'; '.join(result.affiliations[:3])}")
        if len(result.affiliations) > 3:
            report.append(f" ... 等 {len(result.affiliations)} 个机构")
    report.append("")
    
    # Abstract
    if result.abstract:
        report.append("## Abstract")
        report.append("")
        report.append(result.abstract[:500] + "..." if len(result.abstract) > 500 else result.abstract)
        report.append("")
    
    # 第一步：价值判断
    if result.value_judgment:
        vj = result.value_judgment
        report.append("## 一、论文价值判断")
        report.append("")
        report.append(f"**评分:** {vj.score}/10")
        report.append(f"**阅读建议:** {vj.suggestion.value}")
        report.append("")
        report.append("### 分析")
        report.append("")
        report.append(vj.analysis)
        report.append("")
    
    # 第二步：Introduction 逻辑拆解
    if result.intro_logic:
        il = result.intro_logic
        report.append("## 二、Introduction 逻辑拆解")
        report.append("")
        report.append(il.logic_breakdown)
        report.append("")
    
    # 第三步：方法洞察
    if result.method_insight:
        mi = result.method_insight
        report.append("## 三、方法洞察")
        report.append("")
        if result.method_sections:
            report.append(f"*分析章节: {', '.join(result.method_sections)}*")
            report.append("")
        report.append(mi.raw_response)
        report.append("")
    
    # 第四步：实验分析
    if result.experiment_insight:
        ei = result.experiment_insight
        report.append("## 四、实验分析")
        report.append("")
        if result.experiment_sections:
            report.append(f"*分析章节: {', '.join(result.experiment_sections)}*")
            report.append("")
        report.append(ei.raw_response)
        report.append("")
    
    # 统计信息
    report.append("---")
    report.append("")
    report.append("### 分析统计")
    report.append("")
    
    total_tokens = 0
    total_time = 0.0
    
    if result.value_judgment:
        total_tokens += result.value_judgment.tokens_used
        total_time += result.value_judgment.elapsed_time
    if result.intro_logic:
        total_tokens += result.intro_logic.tokens_used
        total_time += result.intro_logic.elapsed_time
    if result.method_insight:
        total_tokens += result.method_insight.tokens_used
        total_time += result.method_insight.elapsed_time
    if result.experiment_insight:
        total_tokens += result.experiment_insight.tokens_used
        total_time += result.experiment_insight.elapsed_time
    
    report.append(f"- 总 Token 消耗: {total_tokens}")
    report.append(f"- 总耗时: {total_time:.2f}s")
    
    return "\n".join(report)
