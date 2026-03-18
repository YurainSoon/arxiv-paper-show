#!/usr/bin/env python3
"""
db_client.py — MongoDB 数据库访问客户端

提供论文数据的查询和更新接口。
"""

import logging
import socket
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any

from pymongo import MongoClient
from pymongo.database import Database
from pymongo.collection import Collection

logger = logging.getLogger("db_client")


def is_local_mongo_running(host: str = 'localhost', port: int = 27017, timeout: int = 1) -> bool:
    """检查本地 MongoDB 服务是否在运行"""
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


class PaperDBClient:
    """
    论文数据库客户端
    
    提供从 MongoDB 获取论文数据和存储分析结果的接口。
    """
    
    def __init__(
        self,
        local_uri: str = 'mongodb://localhost:27017/',
        remote_uri: str = 'mongodb://localhost:27017/',
        db_name: str = 'arxiv_papers',
        papers_collection: str = 'papers',
        auto_connect: bool = True,
    ):
        """
        初始化数据库客户端
        
        Args:
            local_uri: 本地 MongoDB URI
            remote_uri: 远程 MongoDB URI
            db_name: 数据库名称
            papers_collection: 论文集合名称
            auto_connect: 是否自动连接
        """
        self.local_uri = local_uri
        self.remote_uri = remote_uri
        self.db_name = db_name
        self.papers_collection_name = papers_collection
        
        self.client: Optional[MongoClient] = None
        self.db: Optional[Database] = None
        self.papers: Optional[Collection] = None
        
        if auto_connect:
            self.connect()
    
    def connect(self) -> None:
        """连接到数据库"""
        # 优先尝试本地连接
        if is_local_mongo_running():
            uri = self.local_uri
            logger.debug("Connecting to local MongoDB: %s", uri)
        else:
            uri = self.remote_uri
            logger.debug("Connecting to remote MongoDB: %s", uri)
        
        self.client = MongoClient(uri)
        self.db = self.client[self.db_name]
        self.papers = self.db[self.papers_collection_name]
        
        # 验证连接
        try:
            self.client.admin.command('ping')
            logger.debug("MongoDB connected successfully")
        except Exception as e:
            logger.error("MongoDB connection failed: %s", e)
            raise
    
    def close(self) -> None:
        """关闭数据库连接"""
        if self.client:
            self.client.close()
            logger.debug("MongoDB connection closed")
    
    def normalize_paper_id(self, paper_id: str) -> str:
        """将论文ID从 数字_数字 格式转换为 数字.数字 格式"""
        return paper_id.replace('_', '.')
    
    def get_papers_by_date_range(
        self,
        days: int = 7,
        end_date: Optional[str] = None,
        skip_analyzed: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        获取指定日期范围内的论文
        
        Args:
            days: 向前查询的天数 (默认7天=一周)
            end_date: 结束日期 (YYYY-MM-DD 格式，默认为今天)
            skip_analyzed: 是否跳过已分析的论文
            
        Returns:
            论文列表
        """
        if end_date is None:
            end_dt = datetime.now()
        else:
            end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        
        start_dt = end_dt - timedelta(days=days)
        
        start_str = start_dt.strftime("%Y-%m-%d")
        end_str = end_dt.strftime("%Y-%m-%d")
        
        logger.debug("Query paper date range: %s to %s", start_str, end_str)
        
        query = {
            "date": {
                "$gte": start_str,
                "$lte": end_str,
            }
        }
        
        # 如果跳过已分析的论文
        if skip_analyzed:
            query["paper_analysis"] = {"$exists": False}
        
        papers = list(self.papers.find(query))
        logger.debug("Found %d papers", len(papers))
        
        return papers
    
    def get_papers_by_ids(self, paper_ids: List[str]) -> List[Dict[str, Any]]:
        """
        根据论文ID列表获取论文
        
        Args:
            paper_ids: 论文ID列表 (number 字段)
            
        Returns:
            论文列表
        """
        # 规范化 ID
        normalized_ids = [self.normalize_paper_id(pid) for pid in paper_ids]
        
        papers = list(self.papers.find({
            "number": {"$in": normalized_ids}
        }))
        
        logger.debug("Found %d papers by ID", len(papers))
        return papers
    
    def get_unanalyzed_papers(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        获取所有未分析的论文
        
        Args:
            limit: 最大返回数量
            
        Returns:
            论文列表
        """
        query = {"paper_analysis": {"$exists": False}}
        
        cursor = self.papers.find(query)
        if limit:
            cursor = cursor.limit(limit)
        
        papers = list(cursor)
        logger.debug("Found %d unanalyzed papers", len(papers))
        return papers
    
    def store_analysis_result(
        self,
        paper_id: str,
        analysis_data: Dict[str, Any],
    ) -> bool:
        """
        存储论文分析结果
        
        Args:
            paper_id: 论文ID (number 字段)
            analysis_data: 分析结果数据，包含:
                - affiliations: 作者单位
                - value_score: 价值判断得分
                - value_suggestion: 阅读建议
                - value_analysis: 价值分析
                - intro_logic: Introduction 逻辑拆解
                - method_insight: 方法洞察
                - experiment_insight: 实验分析
                - analyzed_at: 分析时间
                
        Returns:
            是否成功
        """
        paper_id = self.normalize_paper_id(paper_id)
        
        # 添加时间戳
        analysis_data['analyzed_at'] = datetime.now().isoformat()
        
        result = self.papers.update_one(
            {"number": paper_id},
            {"$set": {"paper_analysis": analysis_data}}
        )
        
        if result.modified_count > 0 or result.matched_count > 0:
            logger.debug("Paper %s analysis result stored", paper_id)
            return True
        else:
            logger.warning("Paper %s not found or not updated", paper_id)
            return False
    
    def batch_store_analysis_results(
        self,
        results: List[Dict[str, Any]],
    ) -> int:
        """
        批量存储分析结果
        
        Args:
            results: 分析结果列表，每个元素包含:
                - paper_id: 论文ID
                - analysis: 分析数据
                
        Returns:
            成功存储的数量
        """
        success_count = 0
        
        for item in results:
            paper_id = item.get('paper_id')
            analysis = item.get('analysis')
            
            if paper_id and analysis:
                if self.store_analysis_result(paper_id, analysis):
                    success_count += 1
        
        logger.debug("Batch storage completed: Success %d/%d", success_count, len(results))
        return success_count
    
    def get_paper_count_by_date(self, date_str: str) -> int:
        """
        获取指定日期的论文数量
        
        Args:
            date_str: 日期字符串 (YYYY-MM-DD)
            
        Returns:
            论文数量
        """
        count = self.papers.count_documents({"date": date_str})
        return count
    
    def get_analysis_statistics(self, days: int = 7) -> Dict[str, int]:
        """
        获取分析统计信息
        
        Args:
            days: 统计的天数范围
            
        Returns:
            统计信息字典
        """
        end_dt = datetime.now()
        start_dt = end_dt - timedelta(days=days)
        
        start_str = start_dt.strftime("%Y-%m-%d")
        end_str = end_dt.strftime("%Y-%m-%d")
        
        # 总论文数
        total_query = {
            "date": {"$gte": start_str, "$lte": end_str}
        }
        total_count = self.papers.count_documents(total_query)
        
        # 已分析论文数
        analyzed_query = {
            "date": {"$gte": start_str, "$lte": end_str},
            "paper_analysis": {"$exists": True}
        }
        analyzed_count = self.papers.count_documents(analyzed_query)
        
        return {
            "date_range": f"{start_str} - {end_str}",
            "total_papers": total_count,
            "analyzed_papers": analyzed_count,
            "pending_papers": total_count - analyzed_count,
        }


def test_db_client():
    """测试数据库客户端"""
    logging.basicConfig(level=logging.INFO)
    
    client = PaperDBClient()
    
    # 获取统计信息
    stats = client.get_analysis_statistics(days=7)
    print("="*50)
    print("分析统计:")
    for key, value in stats.items():
        print(f"  {key}: {value}")
    print("="*50)
    
    # 获取一周内的论文
    papers = client.get_papers_by_date_range(days=7, skip_analyzed=True)
    print(f"未分析论文数: {len(papers)}")
    
    if papers:
        # 打印第一篇论文的信息
        paper = papers[0]
        print(f"\n第一篇论文:")
        print(f"  ID: {paper.get('number')}")
        print(f"  标题: {paper.get('title', 'N/A')[:60]}...")
        print(f"  日期: {paper.get('date')}")
    
    client.close()


if __name__ == "__main__":
    test_db_client()
