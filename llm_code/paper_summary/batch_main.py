#!/usr/bin/env python3
"""
batch_main.py — 论文批量分析主入口

完整流程：
1. 从 MongoDB 获取指定日期范围内的论文
2. 分批下载论文源码并解析
3. 批量调用 LLM 进行多步分析
4. 将分析结果存储回 MongoDB

用法:
    # 处理最近一周的论文
    python batch_main.py
    
    # 处理最近 N 天的论文
    python batch_main.py --days 14
    
    # 指定结束日期
    python batch_main.py --days 7 --end-date 2026-02-10
    
    # 强制重新分析已分析的论文
    python batch_main.py --force
    
    # 干运行模式（不实际执行）
    python batch_main.py --dry-run
"""

import argparse
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import yaml

from db_client import PaperDBClient
from llm_batch_client import BatchLLMClient
from batch_analyzer import BatchPaperAnalyzer
from downloader import load_config, setup_logging

logger = logging.getLogger("batch_main")


def main():
    parser = argparse.ArgumentParser(
        description="论文批量分析工具：从 MongoDB 获取论文并进行多步分析"
    )
    parser.add_argument(
        "--days", "-d",
        type=int,
        default=7,
        help="向前查询的天数 (默认: 7, 即一周)"
    )
    parser.add_argument(
        "--end-date",
        default=None,
        help="结束日期 (YYYY-MM-DD 格式，默认为今天)"
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="配置文件路径 (默认: config.yaml)"
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=200,
        help="每批处理的论文数量 (默认: 200)"
    )
    parser.add_argument(
        "--force", "-f",
        action="store_true",
        help="强制重新分析已分析的论文"
    )
    parser.add_argument(
        "--skip-low-value",
        action="store_true",
        default=True,
        help="跳过低价值论文的深度分析 (默认: True)"
    )
    parser.add_argument(
        "--no-skip-low-value",
        action="store_true",
        help="不跳过低价值论文，对所有论文进行深度分析"
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=5,
        help="深度分析的最低价值分数阈值 (默认: 5)"
    )
    parser.add_argument(
        "--no-cleanup",
        action="store_true",
        help="不清理临时文件 (调试用)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="干运行模式：只显示将要处理的论文数量，不实际执行"
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="工作目录 (覆盖配置文件中的设置)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="限制处理的论文数量 (调试用)"
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别 (默认: INFO)"
    )
    parser.add_argument(
        "--download-delay",
        type=float,
        default=0.5,
        help="每次下载的延时秒数，避免触发反爬 (默认: 0.5)"
    )
    
    args = parser.parse_args()
    
    # 加载配置
    config = load_config(args.config)
    
    # 设置日志
    os.environ["LOG_LEVEL"] = args.log_level
    setup_logging(config)
    
    # 覆盖工作目录
    if args.workspace:
        config.setdefault("pipeline", {})["workspace_dir"] = args.workspace
    
    workspace_dir = config.get("pipeline", {}).get("workspace_dir", "workspace")
    
    # 处理 skip_low_value 参数
    skip_low_value = args.skip_low_value and not args.no_skip_low_value
    
    print("="*60)
    print(f"Batch Paper Analysis | {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("="*60)
    print(f"Query Range: {args.days} days | Batch: {args.batch_size} papers | Delay: {args.download_delay}s")
    print(f"Filter: score >= {args.min_score} | Force Re-analysis: {args.force}")
    
    # 连接数据库
    print("\n[Init] Connecting to MongoDB...")
    db_client = PaperDBClient()
    
    # 获取统计信息
    stats = db_client.get_analysis_statistics(days=args.days)
    print(f"  {stats['date_range']}: Total {stats['total_papers']}, Analyzed {stats['analyzed_papers']}, Pending {stats['pending_papers']}")
    
    # 获取待分析论文
    papers = db_client.get_papers_by_date_range(
        days=args.days,
        end_date=args.end_date,
        skip_analyzed=not args.force,
    )
    
    if args.limit:
        papers = papers[:args.limit]
    
    print(f"  Processing: {len(papers)} papers")
    
    if not papers:
        print("\nNo papers to analyze, exiting.")
        db_client.close()
        return
    
    # 干运行模式
    if args.dry_run:
        print("\n[Dry Run] Papers to be analyzed:")
        for i, paper in enumerate(papers[:10]):
            print(f"  {i+1}. [{paper.get('number')}] {paper.get('title', 'N/A')[:50]}...")
        if len(papers) > 10:
            print(f"  ... Total {len(papers)} papers")
        db_client.close()
        return
    
    # 初始化 LLM 客户端
    llm_client = BatchLLMClient.from_config(config)
    print(f"  LLM: {llm_client.model} @ {llm_client.base_url}")
    
    # 初始化批量分析器
    analyzer = BatchPaperAnalyzer(
        llm_client=llm_client,
        config=config,
        workspace_dir=workspace_dir,
        batch_size=args.batch_size,
        cleanup_after_batch=not args.no_cleanup,
        download_delay=args.download_delay,
    )
    
    # 执行批量分析
    print("\n[Start Analysis]")
    start_time = datetime.now()
    
    try:
        results = analyzer.analyze_papers(
            papers=papers,
            skip_low_value=skip_low_value,
            min_score=args.min_score,
        )
    except KeyboardInterrupt:
        print("\n\nUser interrupted, saving completed results...")
        results = []
    except Exception as e:
        logger.error("Analysis process error: %s", e)
        results = []
    
    elapsed = datetime.now() - start_time
    
    # 存储结果
    if results:
        success_count = db_client.batch_store_analysis_results(results)
        print(f"  Saved to MongoDB: {success_count} papers")
    
    # 统计结果
    print("\n" + "="*60)
    print(f"✓ Analysis Completed | Time: {elapsed}")
    print("="*60)
    
    if results:
        scores = [r['analysis'].get('value_score', 0) for r in results if 'analysis' in r]
        if scores:
            avg_score = sum(scores) / len(scores)
            high_value = sum(1 for s in scores if s >= 7)
            medium_value = sum(1 for s in scores if 5 <= s < 7)
            low_value = sum(1 for s in scores if s < 5)
            print(f"Processed: {len(papers)} | Success: {len(results)} | Avg Score: {avg_score:.1f}")
            print(f"Distribution: High({high_value}) / Medium({medium_value}) / Low({low_value})")
    
    # 更新统计
    stats = db_client.get_analysis_statistics(days=args.days)
    print(f"Database: Analyzed {stats['analyzed_papers']}/{stats['total_papers']}, Pending {stats['pending_papers']}")
    
    db_client.close()


if __name__ == "__main__":
    main()
