#!/usr/bin/env python3
"""
main.py — 论文分析主入口

完整流程：
1. 根据 arXiv ID 下载论文源码
2. 解压并解析 LaTeX 结构
3. 执行三步分析：价值判断 → Introduction 逻辑 → 方法洞察
4. 输出分析报告

用法:
    python main.py <arxiv_id> [--config config.yaml] [--output report.md]

示例:
    python main.py 2301.12345
    python main.py 2301.12345 --output workspace/2301.12345/report.md
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from datetime import datetime

import yaml

from downloader import download_and_extract, load_config, setup_logging, normalize_arxiv_id
from tex_parser import TexParser
from llm_client import LLMClient
from analyzer import PaperAnalyzer, format_analysis_report

logger = logging.getLogger("main")


def analyze_paper(arxiv_id: str, config: dict, debug: bool = True) -> dict:
    """
    分析单篇论文的完整流程
    
    Args:
        arxiv_id: arXiv 论文 ID
        config: 配置字典
        debug: 是否输出调试信息
        
    Returns:
        dict: 包含分析结果和元信息
    """
    arxiv_id = normalize_arxiv_id(arxiv_id)
    
    print("="*60)
    print(f"Start analyzing paper: {arxiv_id}")
    print(f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("="*60)
    
    # ─── Step 1: 下载论文 ───
    print("\n[1/4] Downloading paper source...")
    
    try:
        download_result = download_and_extract(arxiv_id, config)
        work_dir = download_result["work_dir"]
        main_tex = download_result["main_tex"]
        print(f"  ✓ Downloaded: {work_dir}")
        print(f"  ✓ Main file: {main_tex}")
    except Exception as e:
        logger.error("Download failed: %s", e)
        return {"error": f"Download failed: {e}", "arxiv_id": arxiv_id}
    
    # ─── Step 2: 解析 LaTeX ───
    print("\n[2/4] Parsing LaTeX structure...")
    
    try:
        parser = TexParser()
        structure = parser.parse(main_tex, flatten=True)
        print(f"  ✓ Title: {structure.title[:60]}..." if len(structure.title) > 60 else f"  ✓ Title: {structure.title}")
        print(f"  ✓ Authors count: {len(structure.authors)}")
        print(f"  ✓ Sections count: {len(structure.sections)}")
        
        # 保存展平后的 tex
        flat_path = work_dir / "flat.tex"
        flat_path.write_text(structure.raw_content, encoding="utf-8")
        print(f"  ✓ Flattened file: {flat_path}")
        
    except Exception as e:
        logger.error("Parse failed: %s", e)
        return {"error": f"Parse failed: {e}", "arxiv_id": arxiv_id, "work_dir": work_dir}
    
    # 显示章节结构
    print("\n  Section Structure:")
    for title in structure.get_section_titles()[:10]:
        print(f"    {title}")
    if len(structure.sections) > 10:
        print(f"    ... (Total {len(structure.sections)} top-level sections)")
    
    # ─── Step 3: 初始化 LLM 客户端 ───
    print("\n[3/4] Initializing LLM Client...")
    
    try:
        llm_client = LLMClient.from_config(config)
        print(f"  ✓ Model: {llm_client.model}")
        print(f"  ✓ API: {llm_client.base_url}")
    except Exception as e:
        logger.error("LLM Init failed: %s", e)
        return {"error": f"LLM Init failed: {e}", "arxiv_id": arxiv_id, "work_dir": work_dir}
    
    # ─── Step 4: 执行三步分析 ───
    print("\n[4/4] Executing Paper Analysis...")
    
    try:
        analyzer = PaperAnalyzer(llm_client, debug=debug)
        analysis_result = analyzer.analyze(structure, arxiv_id=arxiv_id)
    except Exception as e:
        logger.error("Analysis failed: %s", e)
        return {"error": f"Analysis failed: {e}", "arxiv_id": arxiv_id, "work_dir": work_dir}
    
    # 生成报告
    report = format_analysis_report(analysis_result)
    
    return {
        "arxiv_id": arxiv_id,
        "work_dir": work_dir,
        "main_tex": main_tex,
        "structure": structure,
        "analysis": analysis_result,
        "report": report,
    }


def main():
    parser = argparse.ArgumentParser(
        description="论文分析工具：价值判断 + Introduction 逻辑 + 方法洞察"
    )
    parser.add_argument(
        "arxiv_id",
        help="arXiv 论文 ID (如 2301.12345 或 https://arxiv.org/abs/2301.12345)"
    )
    parser.add_argument(
        "--config", 
        default="config.yaml",
        help="配置文件路径 (默认: config.yaml)"
    )
    parser.add_argument(
        "--output", "-o",
        default=None,
        help="输出报告路径 (默认: workspace/<arxiv_id>/report.md)"
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="工作目录 (覆盖配置文件中的设置)"
    )
    parser.add_argument(
        "--quiet", "-q",
        action="store_true",
        help="静默模式，减少输出"
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别 (默认: INFO)"
    )
    
    args = parser.parse_args()
    
    # 加载配置
    config = load_config(args.config)
    
    # 设置日志级别
    os.environ["LOG_LEVEL"] = args.log_level
    setup_logging(config)
    
    # 覆盖工作目录
    if args.workspace:
        config.setdefault("pipeline", {})["workspace_dir"] = args.workspace
    
    # 执行分析
    result = analyze_paper(
        args.arxiv_id,
        config,
        debug=not args.quiet
    )
    
    # 处理错误
    if "error" in result:
        print(f"\n❌ Analysis Failed: {result['error']}")
        sys.exit(1)
    
    # 保存报告
    output_path = args.output
    if output_path is None:
        output_path = result["work_dir"] / "report.md"
    else:
        output_path = Path(output_path)
    
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(result["report"], encoding="utf-8")
    
    print("\n" + "="*60)
    print("✅ Analysis Completed!")
    print(f"📄 Report saved: {output_path}")
    print("="*60)
    
    # 显示摘要
    if result["analysis"].value_judgment:
        vj = result["analysis"].value_judgment
        print(f"\n📊 Quick Summary:")
        print(f"   Score: {vj.score}/10")
        print(f"   Suggestion: {vj.suggestion.value}")


if __name__ == "__main__":
    main()
