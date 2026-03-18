#!/usr/bin/env python3
"""
batch_analyzer.py — 论文批量分析器

实现批量论文分析流程：
1. 批量下载论文源码
2. 批量解析 LaTeX 结构
3. 批量调用 LLM 进行多步分析
4. 自动清理临时文件
"""

import logging
import os
import re
import shutil
import time
import random
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Dict, Optional, Tuple, Any
from concurrent.futures import ThreadPoolExecutor, as_completed

from llm_batch_client import BatchLLMClient
from tex_parser import TexParser, PaperStructure
from downloader import download_and_extract, normalize_arxiv_id, load_config
from prompts import (
    format_value_judgment_prompt,
    format_intro_logic_prompt,
    format_method_insight_prompt,
    format_experiment_insight_prompt,
    format_extract_affiliations_prompt,
)

logger = logging.getLogger("batch_analyzer")


@dataclass
class PaperAnalysisData:
    """单篇论文的分析数据（用于存储到MongoDB）"""
    paper_id: str = ""
    title: str = ""
    
    # 作者单位
    affiliations: List[str] = field(default_factory=list)
    
    # 价值判断
    value_score: int = 0
    value_suggestion: str = "Unknown"
    value_analysis: str = ""
    
    # Introduction 逻辑拆解
    intro_logic: str = ""
    
    # 方法洞察
    method_insight: str = ""
    
    # 实验分析
    experiment_insight: str = ""
    
    # 元信息
    error: Optional[str] = None
    analyzed_at: str = ""
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式（用于存储到MongoDB）"""
        return {
            "affiliations": self.affiliations,
            "value_score": self.value_score,
            "value_suggestion": self.value_suggestion,
            "value_analysis": self.value_analysis,
            "intro_logic": self.intro_logic,
            "method_insight": self.method_insight,
            "experiment_insight": self.experiment_insight,
            "error": self.error,
            "analyzed_at": self.analyzed_at or datetime.now().isoformat(),
        }


@dataclass
class ParsedPaper:
    """解析后的论文数据"""
    paper_id: str
    db_paper: Dict[str, Any]  # 数据库中的论文数据
    structure: Optional[PaperStructure] = None
    work_dir: Optional[Path] = None
    error: Optional[str] = None
    
    # 提取的文本内容
    title: str = ""
    introduction: str = ""
    method_text: str = ""
    experiment_text: str = ""


class BatchPaperAnalyzer:
    """
    批量论文分析器
    
    支持批量下载、解析和分析论文，利用 vLLM 批处理能力。
    """
    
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
    
    # 排除的章节关键词
    METHOD_EXCLUDE = [
        r"related\s*work", r"background", r"preliminary", r"preliminaries",
        r"experiment", r"result", r"evaluation", r"conclusion",
        r"introduction", r"abstract", r"appendix", r"acknowledge",
    ]
    
    EXPERIMENT_EXCLUDE = [
        r"related\s*work", r"background", r"preliminary", r"preliminaries",
        r"method", r"approach", r"model", r"conclusion",
        r"introduction", r"abstract", r"appendix", r"acknowledge",
    ]
    
    def __init__(
        self,
        llm_client: BatchLLMClient,
        config: dict,
        workspace_dir: str = "workspace",
        batch_size: int = 200,
        download_workers: int = 8,
        cleanup_after_batch: bool = True,
        download_delay: float = 0.5,
    ):
        """
        初始化批量分析器
        
        Args:
            llm_client: 批量 LLM 客户端
            config: 配置字典
            workspace_dir: 工作目录
            batch_size: 每批处理的论文数量
            download_workers: 下载并发数
            cleanup_after_batch: 是否在每批处理后清理临时文件
            download_delay: 每次下载的延时（秒），避免触发反爬
        """
        self.llm = llm_client
        self.config = config
        self.workspace_dir = Path(workspace_dir)
        self.batch_size = batch_size
        self.download_workers = download_workers
        self.cleanup_after_batch = cleanup_after_batch
        self.download_delay = download_delay
        
        self.tex_parser = TexParser()
        
        # 确保工作目录存在
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
    
    def analyze_papers(
        self,
        papers: List[Dict[str, Any]],
        skip_low_value: bool = True,
        min_score: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        批量分析论文
        
        Args:
            papers: 论文数据列表（从数据库获取）
            skip_low_value: 是否跳过低价值论文的深度分析
            min_score: 最低价值分数阈值
            
        Returns:
            分析结果列表 [{"paper_id": str, "analysis": dict}, ...]
        """
        if not papers:
            logger.warning("没有论文需要分析")
            return []
        
        total_papers = len(papers)
        all_results = []
        
        # 分批处理
        for batch_idx in range(0, total_papers, self.batch_size):
            batch_papers = papers[batch_idx:batch_idx + self.batch_size]
            batch_num = batch_idx // self.batch_size + 1
            total_batches = (total_papers - 1) // self.batch_size + 1
            
            print(f"\n[Batch {batch_num}/{total_batches}] Processing {len(batch_papers)} papers...")
            
            # 处理当前批次
            batch_results = self._process_batch(
                batch_papers,
                skip_low_value=skip_low_value,
                min_score=min_score,
            )
            
            all_results.extend(batch_results)
            
            success_count = sum(1 for r in batch_results if not r['analysis'].get('error'))
            print(f"  ✓ Batch Completed: Success {success_count}/{len(batch_papers)}")
        
        logger.info("All paper analysis completed: Total %d papers", len(all_results))
        return all_results
    
    def _process_batch(
        self,
        papers: List[Dict[str, Any]],
        skip_low_value: bool = True,
        min_score: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        处理单个批次的论文
        
        流程：
        1. 并发下载和解析所有论文
        2. 批量执行 Step 1: 价值判断
        3. 筛选高价值论文
        4. 批量执行 Step 2/3/4: 深度分析
        5. 清理临时文件
        """
        # Step 0: 下载和解析
        parsed_papers = self._download_and_parse_batch(papers)
        
        valid_papers = [p for p in parsed_papers if p.error is None and p.introduction]
        failed_papers = [p for p in parsed_papers if p.error is not None]
        
        print(f"  Download & Parse: {len(valid_papers)} Success, {len(failed_papers)} Failed")
        
        if not valid_papers:
            logger.warning("No papers successfully parsed")
            return []
        
        # 初始化分析结果
        analysis_results: Dict[str, PaperAnalysisData] = {}
        for p in valid_papers:
            analysis_results[p.paper_id] = PaperAnalysisData(
                paper_id=p.paper_id,
                title=p.title,
            )
        
        # 记录失败的论文
        for p in failed_papers:
            analysis_results[p.paper_id] = PaperAnalysisData(
                paper_id=p.paper_id,
                error=p.error,
            )
        
        # Step 1: 批量价值判断
        self._batch_value_judgment(valid_papers, analysis_results)
        
        # 筛选高价值论文
        if skip_low_value:
            high_value_papers = [
                p for p in valid_papers
                if analysis_results[p.paper_id].value_score >= min_score
            ]
            low_value_count = len(valid_papers) - len(high_value_papers)
            print(f"  Value Filter: {len(high_value_papers)} High Value, {low_value_count} Low Value")
        else:
            high_value_papers = valid_papers
        
        if high_value_papers:
            # Step 2-4: 批量深度分析
            print(f"  Deep Analysis: {len(high_value_papers)} papers (Intro/Method/Experiment)...")
            self._batch_intro_logic(high_value_papers, analysis_results)
            self._batch_method_insight(high_value_papers, analysis_results)
            self._batch_experiment_insight(high_value_papers, analysis_results)
        
        # 使用 LLM 批量提取所有论文的作者单位信息
        self._batch_extract_affiliations(valid_papers, analysis_results)
        
        # 清理临时文件
        if self.cleanup_after_batch:
            self._cleanup_batch(parsed_papers)
        
        # 转换结果格式
        results = [
            {
                "paper_id": paper_id,
                "analysis": data.to_dict(),
            }
            for paper_id, data in analysis_results.items()
        ]
        
        return results
    
    def _download_and_parse_batch(
        self,
        papers: List[Dict[str, Any]],
    ) -> List[ParsedPaper]:
        """
        顺序下载和解析论文（带延时避免反爬）
        """
        parsed_papers = []
        total = len(papers)
        
        for i, paper in enumerate(papers):
            paper_id = paper.get('number', '')
            
            result = ParsedPaper(
                paper_id=paper_id,
                db_paper=paper,
            )
            
            try:
                # 下载前延时（随机化避免被识别）
                if i > 0 and self.download_delay > 0:
                    delay = self.download_delay * (0.5 + random.random())  # 0.5x ~ 1.5x
                    time.sleep(delay)
                
                # 下载
                download_result = download_and_extract(paper_id, self.config)
                result.work_dir = download_result['work_dir']
                
                # 解析
                structure = self.tex_parser.parse(
                    download_result['main_tex'],
                    flatten=True
                )
                result.structure = structure
                result.title = structure.title
                
                # 提取各部分文本
                result.introduction = structure.get_introduction() or ""
                result.method_text = self._extract_method_text(structure)
                result.experiment_text = self._extract_experiment_text(structure)
                
            except Exception as e:
                logger.debug("下载/解析论文 %s 失败: %s", paper_id, e)
                result.error = str(e)
            
            parsed_papers.append(result)
            
            # 进度显示（每 50 篇或结束时）
            if (i + 1) % 50 == 0 or (i + 1) == total:
                success = sum(1 for p in parsed_papers if p.error is None)
                print(f"  下载进度: {i+1}/{total} (成功 {success})")
        
        return parsed_papers
    
    def _extract_method_text(self, structure: PaperStructure) -> str:
        """从论文结构中提取方法部分文本"""
        matched_sections = []
        
        for section in structure.sections:
            title_lower = section.title.lower()
            
            # 排除不相关章节
            if any(re.search(pattern, title_lower) for pattern in self.METHOD_EXCLUDE):
                continue
            
            # 匹配方法相关关键词
            if any(re.search(pattern, title_lower) for pattern in self.METHOD_KEYWORDS):
                matched_sections.append(section)
        
        if matched_sections:
            return "\n\n".join([
                f"## {s.title}\n\n{s.content}" for s in matched_sections
            ])
        
        return ""
    
    def _extract_experiment_text(self, structure: PaperStructure) -> str:
        """从论文结构中提取实验部分文本"""
        matched_sections = []
        
        for section in structure.sections:
            title_lower = section.title.lower()
            
            # 排除不相关章节
            if any(re.search(pattern, title_lower) for pattern in self.EXPERIMENT_EXCLUDE):
                continue
            
            # 匹配实验相关关键词
            if any(re.search(pattern, title_lower) for pattern in self.EXPERIMENT_KEYWORDS):
                matched_sections.append(section)
        
        if matched_sections:
            return "\n\n".join([
                f"## {s.title}\n\n{s.content}" for s in matched_sections
            ])
        
        return ""
    
    def _batch_value_judgment(
        self,
        parsed_papers: List[ParsedPaper],
        analysis_results: Dict[str, PaperAnalysisData],
    ) -> None:
        """批量执行价值判断"""
        # 构建 prompts
        prompts = []
        paper_ids = []
        
        for p in parsed_papers:
            prompt = format_value_judgment_prompt(p.title, p.introduction)
            prompts.append(prompt)
            paper_ids.append(p.paper_id)
        
        # 批量调用 LLM
        response = self.llm.batch_chat(prompts, show_progress=True)
        
        # 解析响应
        for i, (paper_id, content, success) in enumerate(zip(
            paper_ids, response.contents, response.successes
        )):
            if success and content:
                score = self._parse_score(content)
                suggestion = self._parse_suggestion(content)
                analysis = self._parse_analysis(content)
                
                analysis_results[paper_id].value_score = score
                analysis_results[paper_id].value_suggestion = suggestion
                analysis_results[paper_id].value_analysis = analysis
            else:
                logger.warning("论文 %s 价值判断失败", paper_id)
    
    def _batch_intro_logic(
        self,
        parsed_papers: List[ParsedPaper],
        analysis_results: Dict[str, PaperAnalysisData],
    ) -> None:
        """批量执行 Introduction 逻辑拆解"""
        prompts = []
        paper_ids = []
        
        for p in parsed_papers:
            prompt = format_intro_logic_prompt(p.title, p.introduction)
            prompts.append(prompt)
            paper_ids.append(p.paper_id)
        
        response = self.llm.batch_chat(prompts, show_progress=True)
        
        for paper_id, content, success in zip(
            paper_ids, response.contents, response.successes
        ):
            if success and content:
                analysis_results[paper_id].intro_logic = content
    
    def _batch_method_insight(
        self,
        parsed_papers: List[ParsedPaper],
        analysis_results: Dict[str, PaperAnalysisData],
    ) -> None:
        """批量执行方法洞察"""
        prompts = []
        paper_ids = []
        
        for p in parsed_papers:
            if not p.method_text:
                continue
            
            # 截断过长的方法文本
            method_text = p.method_text
            if len(method_text) > 15000:
                method_text = method_text[:15000] + "\n\n[... 内容已截断 ...]"
            
            intro_summary = analysis_results[p.paper_id].value_analysis
            prompt = format_method_insight_prompt(p.title, intro_summary, method_text)
            prompts.append(prompt)
            paper_ids.append(p.paper_id)
        
        if not prompts:
            return
        
        response = self.llm.batch_chat(prompts, show_progress=True)
        
        for paper_id, content, success in zip(
            paper_ids, response.contents, response.successes
        ):
            if success and content:
                analysis_results[paper_id].method_insight = content
    
    def _batch_experiment_insight(
        self,
        parsed_papers: List[ParsedPaper],
        analysis_results: Dict[str, PaperAnalysisData],
    ) -> None:
        """批量执行实验分析"""
        prompts = []
        paper_ids = []
        
        for p in parsed_papers:
            if not p.experiment_text:
                continue
            
            # 截断过长的实验文本
            experiment_text = p.experiment_text
            if len(experiment_text) > 20000:
                experiment_text = experiment_text[:20000] + "\n\n[... 内容已截断 ...]"
            
            prompt = format_experiment_insight_prompt(p.title, experiment_text)
            prompts.append(prompt)
            paper_ids.append(p.paper_id)
        
        if not prompts:
            return
        
        response = self.llm.batch_chat(prompts, show_progress=True)
        
        for paper_id, content, success in zip(
            paper_ids, response.contents, response.successes
        ):
            if success and content:
                analysis_results[paper_id].experiment_insight = content
    
    def _batch_extract_affiliations(
        self,
        parsed_papers: List[ParsedPaper],
        analysis_results: Dict[str, PaperAnalysisData],
    ) -> None:
        """批量使用 LLM 提取作者单位信息"""
        prompts = []
        paper_ids = []
        
        for p in parsed_papers:
            if not p.structure or not p.structure.raw_content:
                continue
            
            # 提取论文开头部分（包含作者和单位信息）
            raw_content = p.structure.raw_content
            start_match = re.search(r"\\begin\{document\}", raw_content)
            end_match = re.search(r"\\(?:section|begin\{abstract\})", raw_content)
            
            if start_match and end_match and start_match.end() < end_match.start():
                snippet = raw_content[start_match.end():end_match.start()]
            else:
                snippet = raw_content[:3000]
            
            if len(snippet) > 2000:
                snippet = snippet[:2000]
            
            prompt = format_extract_affiliations_prompt(snippet)
            prompts.append(prompt)
            paper_ids.append(p.paper_id)
        
        if not prompts:
            return
        
        response = self.llm.batch_chat(prompts, max_tokens=512, show_progress=False)
        
        for paper_id, content, success in zip(
            paper_ids, response.contents, response.successes
        ):
            if success and content and "NOT_FOUND" not in content:
                affiliations = self._parse_affiliations_json(content)
                if affiliations:
                    analysis_results[paper_id].affiliations = affiliations
    
    def _parse_affiliations_json(self, content: str) -> List[str]:
        """从 LLM 响应中解析 JSON 格式的单位列表"""
        import json
        
        # 尝试提取 JSON 数组
        # 先尝试从 markdown 代码块中提取
        json_match = re.search(r"```(?:json)?\s*\n?(.+?)\n?```", content, re.DOTALL)
        if json_match:
            json_str = json_match.group(1).strip()
        else:
            # 尝试直接匹配 JSON 数组
            json_match = re.search(r"(\[.*?\])", content, re.DOTALL)
            if json_match:
                json_str = json_match.group(1).strip()
            else:
                return []
        
        try:
            result = json.loads(json_str)
            if isinstance(result, list):
                # 确保列表中每个元素都是字符串，并过滤空值
                return [str(item).strip() for item in result if item and str(item).strip()]
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning("解析单位 JSON 失败: %s, 原始内容: %s", e, content[:200])
        
        return []
    
    def _cleanup_batch(self, parsed_papers: List[ParsedPaper]) -> None:
        """清理批次的临时文件"""
        cleaned = 0
        for p in parsed_papers:
            if p.work_dir and p.work_dir.exists():
                try:
                    shutil.rmtree(p.work_dir)
                    cleaned += 1
                except Exception as e:
                    logger.warning("清理目录 %s 失败: %s", p.work_dir, e)
        
        logger.debug("已清理 %d 个临时目录", cleaned)
    
    # ─── 响应解析方法 ───
    
    def _parse_score(self, text: str) -> int:
        """从响应中解析评分"""
        patterns = [
            r"\*\*Score[:\*]*\s*(\d+)",
            r"Score[:\s]+(\d+)",
            r"评分[:\s：]+(\d+)",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                score = int(match.group(1))
                return min(max(score, 1), 10)
        
        return 5
    
    def _parse_suggestion(self, text: str) -> str:
        """从响应中解析阅读建议"""
        text_lower = text.lower()
        
        if "essential" in text_lower:
            return "Essential"
        elif "optional" in text_lower:
            return "Optional"
        elif "skip" in text_lower:
            return "Skip"
        
        return "Unknown"
    
    def _parse_analysis(self, text: str) -> str:
        """从响应中解析简要分析"""
        patterns = [
            r"\*\*Brief Analysis[:\*]*\s*(.*?)(?=\n\n|\Z)",
            r"Brief Analysis[:\s]*(.*?)(?=\n\n|\Z)",
            r"简要分析[:\s：]*(.*?)(?=\n\n|\Z)",
            r"Critical Analysis[:\s]*(.*?)(?=\n\n|\Z)",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
            if match:
                return match.group(1).strip()
        
        return text[:500] if len(text) > 500 else text
