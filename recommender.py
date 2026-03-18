from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np
import pymongo
from pymongo import MongoClient
from pymongo.collection import Collection

import socket

def is_local_mongo_running(host='localhost', port=27017, timeout=1):
    """检查本地 MongoDB 服务是否在运行"""
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False

class PaperRecommender:
    def __init__(self, db):
        self.papers_collection = db["papers"]
        self.users_collection = db["users"]
        
    def normalize_paper_id(self, paper_id):
        """将论文ID从 数字_数字 格式转换为 数字.数字 格式"""
        return paper_id.replace('_', '.')
    
    def get_user_favorites(self, username):
        """获取用户收藏的论文"""
        user = self.users_collection.find_one({"username": username})
        if not user or 'favorites' not in user:
            return []
        
        # 获取收藏的论文ID并转换格式
        favorite_ids = [self.normalize_paper_id(paper_id) 
                       for paper_id in user['favorites'].keys()]
        
        # 从数据库获取论文详情
        favorite_papers = list(self.papers_collection.find(
            {"number": {"$in": favorite_ids}}
        ))
        
        return favorite_papers
    
    def get_user_favorites_with_ratings(self, username):
        """获取用户收藏的论文及其评分"""
        user = self.users_collection.find_one({"username": username})
        if not user or 'favorites' not in user:
            return {}
        
        # 构建论文ID到评分的映射（数字.数字格式）
        favorites_with_ratings = {}
        for paper_id, rating in user['favorites'].items():
            normalized_id = self.normalize_paper_id(paper_id)
            favorites_with_ratings[normalized_id] = rating
        
        return favorites_with_ratings
    
    def build_keyword_weights(self, username):
        """
        构建用户偏好的关键词权重字典
        返回归一化后的关键词权重
        """
        # 获取用户收藏及评分
        favorites_with_ratings = self.get_user_favorites_with_ratings(username)
        
        if not favorites_with_ratings:
            return {}
        
        # 获取所有收藏论文的详情
        favorite_ids = list(favorites_with_ratings.keys())
        favorite_papers = list(self.papers_collection.find(
            {"number": {"$in": favorite_ids}}
        ))
        
        # 统计关键词权重
        keyword_scores = {}
        
        for paper in favorite_papers:
            paper_id = paper['number']
            rating = favorites_with_ratings.get(paper_id, 1)
            keywords = paper.get('keywords', [])
            
            # 为每个关键词累加权重(根据评分)
            for keyword in keywords:
                if keyword not in keyword_scores:
                    keyword_scores[keyword] = 0
                keyword_scores[keyword] += rating
        
        # 对每个关键词的得分应用 sigmoid 函数
        keyword_scores_sigmoid = {}
        for keyword, score in keyword_scores.items():
            # sigmoid(x) = 1 / (1 + e^(-x))
            # 可以调整 scale 参数来控制 sigmoid 的陡峭程度
            keyword_scores_sigmoid[keyword] = 1 / (1 + np.exp(-score))
        
        # 归一化权重
        if keyword_scores_sigmoid:
            total_score = sum(keyword_scores_sigmoid.values())
            keyword_weights = {k: v / total_score for k, v in keyword_scores_sigmoid.items()}
        else:
            keyword_weights = {}
        
        return keyword_weights
    
    def calculate_keyword_score(self, paper, keyword_weights):
        """
        根据关键词权重计算论文得分
        """
        if not keyword_weights:
            return 0.0
        
        keywords = paper.get('keywords', [])
        score = 0.0
        
        for keyword in keywords:
            if keyword in keyword_weights:
                score += keyword_weights[keyword]
        
        return score
    
    def extract_features(self, paper):
        """提取论文特征：标题 + 摘要 + 作者"""
        title = paper.get('title', '')
        summary = paper.get('summary', '')
        authors = ' '.join(paper.get('authors', []))
        
        # 组合特征，可以给不同部分不同的权重
        features = f"{title} {summary} {authors}"  # 标题重复两次增加权重
        return features
    
    def recommend_papers(self, username, top_n=10, keyword_weight=0.3, tfidf_weight=0.7, date_filter=None):
        """
        为用户推荐论文（结合TF-IDF和关键词）
        
        参数:
            username: 用户名
            top_n: 推荐论文数量
            keyword_weight: 关键词得分权重
            tfidf_weight: TF-IDF相似度权重
            date_filter: 日期过滤，只推荐此日期之后的论文 (YYYY-MM-DD格式)
        """
        # 1. 获取用户收藏的论文
        favorite_papers = self.get_user_favorites(username)
        if not favorite_papers:
            print("用户没有收藏任何论文")
            return []
        
        favorite_ids = set(paper['number'] for paper in favorite_papers)
        
        # 2. 构建关键词权重
        print("构建关键词权重...")
        keyword_weights = self.build_keyword_weights(username)
        print(f"用户偏好关键词数量: {len(keyword_weights)}")
        if keyword_weights:
            top_keywords = sorted(keyword_weights.items(), key=lambda x: x[1], reverse=True)[:10]
            print(f"Top 5 关键词: {top_keywords}")
        
        # 3. 获取所有论文（添加时间过滤）
        query = {}
        if date_filter:
            query['date'] = {'$gte': date_filter}
        all_papers = list(self.papers_collection.find(query))
        
        # 4. 过滤掉已收藏的论文
        candidate_papers = [p for p in all_papers 
                           if p['number'] not in favorite_ids]
        
        if not candidate_papers:
            print("没有可推荐的论文")
            return []
        
        # 5. 提取特征并计算TF-IDF相似度
        print(f"处理 {len(favorite_papers)} 篇收藏论文和 {len(candidate_papers)} 篇候选论文...")
        favorite_features = [self.extract_features(p) for p in favorite_papers]
        candidate_features = [self.extract_features(p) for p in candidate_papers]
        
        # 使用 TF-IDF 计算相似度
        vectorizer = TfidfVectorizer(max_features=5000, stop_words='english')
        
        # 合并所有文本进行训练
        all_features = favorite_features + candidate_features
        tfidf_matrix = vectorizer.fit_transform(all_features)
        
        # 分离收藏论文和候选论文的向量
        favorite_vectors = tfidf_matrix[:len(favorite_papers)]
        candidate_vectors = tfidf_matrix[len(favorite_papers):]
        
        # 计算候选论文与收藏论文的相似度
        similarities = cosine_similarity(candidate_vectors, favorite_vectors)
        max_similarities = np.max(similarities, axis=1)
        
        # 6. 计算每篇候选论文的关键词得分
        print("计算关键词得分...")
        keyword_scores = np.array([
            self.calculate_keyword_score(paper, keyword_weights)
            for paper in candidate_papers
        ])
        
        # 归一化关键词得分到[0, 1]区间
        if keyword_scores.max() > 0:
            keyword_scores = keyword_scores / keyword_scores.max()
        
        # 7. 加权求和得到最终得分
        final_scores = (tfidf_weight * max_similarities + 
                       keyword_weight * keyword_scores)
        
        # 8. 排序并返回top_n
        top_indices = np.argsort(final_scores)[::-1][:top_n]
        
        recommendations = []
        for idx in top_indices:
            paper = candidate_papers[idx]
            recommendations.append({
                'paper': paper,
                'final_score': float(final_scores[idx]),
                'tfidf_score': float(max_similarities[idx]),
                'keyword_score': float(keyword_scores[idx])
            })
        
        return recommendations
    
    # def calculate_and_store_scores(self, username, keyword_weight=0.3, tfidf_weight=0.7, date_filter=None):
    #     """
    #     为用户计算所有论文的推荐分数并存储到数据库
        
    #     参数:
    #         username: 用户名
    #         keyword_weight: 关键词得分权重
    #         tfidf_weight: TF-IDF相似度权重
    #         date_filter: 日期过滤，只计算此日期之后的论文 (YYYY-MM-DD格式)
        
    #     返回:
    #         更新的论文数量
    #     """
    #     # 1. 获取用户收藏的论文
    #     favorite_papers = self.get_user_favorites(username)
    #     if not favorite_papers:
    #         print("用户没有收藏任何论文，无法计算推荐分数")
    #         return 0
        
    #     favorite_ids = set(paper['number'] for paper in favorite_papers)
        
    #     # 2. 构建关键词权重
    #     print("构建关键词权重...")
    #     keyword_weights = self.build_keyword_weights(username)
    #     print(f"用户偏好关键词数量: {len(keyword_weights)}")
        
    #     # 3. 获取所有论文（包括已收藏的论文）
    #     query = {}
    #     if date_filter:
    #         query['date'] = {'$gte': date_filter}
    #     all_papers = list(self.papers_collection.find(query))
        
    #     if not all_papers:
    #         print("没有可处理的论文")
    #         return 0
        
    #     # 4. 提取特征并计算TF-IDF相似度
    #     print(f"处理 {len(favorite_papers)} 篇收藏论文和 {len(all_papers)} 篇论文...")
    #     favorite_features = [self.extract_features(p) for p in favorite_papers]
    #     all_features = [self.extract_features(p) for p in all_papers]
        
    #     # 使用 TF-IDF 计算相似度
    #     vectorizer = TfidfVectorizer(max_features=5000, stop_words='english')
        
    #     # 合并所有文本进行训练
    #     combined_features = favorite_features + all_features
    #     tfidf_matrix = vectorizer.fit_transform(combined_features)
        
    #     # 分离收藏论文和所有论文的向量
    #     favorite_vectors = tfidf_matrix[:len(favorite_papers)]
    #     all_vectors = tfidf_matrix[len(favorite_papers):]
        
    #     # 计算所有论文与收藏论文的相似度
    #     similarities = cosine_similarity(all_vectors, favorite_vectors)
    #     max_similarities = np.max(similarities, axis=1)
        
    #     # 5. 计算每篇论文的关键词得分
    #     print("计算关键词得分...")
    #     keyword_scores = np.array([
    #         self.calculate_keyword_score(paper, keyword_weights)
    #         for paper in all_papers
    #     ])
        
    #     # 归一化关键词得分到[0, 1]区间
    #     if keyword_scores.max() > 0:
    #         keyword_scores = keyword_scores / keyword_scores.max()
        
    #     # 6. 加权求和得到最终得分
    #     final_scores = (tfidf_weight * max_similarities + 
    #                    keyword_weight * keyword_scores)
        
    #     # 7. 将分数存入数据库
    #     print(f"更新 {len(all_papers)} 篇论文的推荐分数...")
    #     updated_count = 0
        
    #     for i, paper in enumerate(all_papers):
    #         paper_id = paper['number']
    #         score = float(final_scores[i])
            
    #         # 使用 $set 更新或创建 recommendation_scores 字段
    #         result = self.papers_collection.update_one(
    #             {'number': paper_id},
    #             {'$set': {f'recommendation_scores.{username}': score}}
    #         )
            
    #         if result.modified_count > 0 or result.matched_count > 0:
    #             updated_count += 1
        
    #     print(f"成功更新 {updated_count} 篇论文的推荐分数")
    #     return updated_count

    def calculate_and_store_scores(self, username, keyword_weight=0.3, tfidf_weight=0.7, date_filter=None):
        """
        为用户计算所有论文的推荐分数并存储到数据库（只计算未计算过的论文）
        
        参数:
            username: 用户名
            keyword_weight: 关键词得分权重
            tfidf_weight: TF-IDF相似度权重
            date_filter: 日期过滤，只计算此日期之后的论文 (YYYY-MM-DD格式)
        
        返回:
            更新的论文数量
        """
        # 1. 获取用户收藏的论文
        favorite_papers = self.get_user_favorites(username)
        if not favorite_papers:
            print("用户没有收藏任何论文，无法计算推荐分数")
            return 0
        
        favorite_ids = set(paper['number'] for paper in favorite_papers)
        
        # 2. 构建关键词权重
        print("构建关键词权重...")
        keyword_weights = self.build_keyword_weights(username)
        print(f"用户偏好关键词数量: {len(keyword_weights)}")
        
        # 3. 获取未计算过推荐分数的论文
        query = {f'recommendation_scores.{username}': {'$exists': False}}
        if date_filter:
            query['date'] = {'$gte': date_filter}
        
        papers_to_process = list(self.papers_collection.find(query))
        
        if not papers_to_process:
            print("没有需要计算分数的新论文")
            return 0
        
        print(f"找到 {len(papers_to_process)} 篇未计算分数的论文")
        
        # 4. 提取特征并计算TF-IDF相似度
        print(f"处理 {len(favorite_papers)} 篇收藏论文和 {len(papers_to_process)} 篇待处理论文...")
        favorite_features = [self.extract_features(p) for p in favorite_papers]
        process_features = [self.extract_features(p) for p in papers_to_process]
        
        # 使用 TF-IDF 计算相似度
        vectorizer = TfidfVectorizer(max_features=5000, stop_words='english')
        
        # 合并所有文本进行训练
        combined_features = favorite_features + process_features
        tfidf_matrix = vectorizer.fit_transform(combined_features)
        
        # 分离收藏论文和待处理论文的向量
        favorite_vectors = tfidf_matrix[:len(favorite_papers)]
        process_vectors = tfidf_matrix[len(favorite_papers):]
        
        # 计算待处理论文与收藏论文的相似度
        similarities = cosine_similarity(process_vectors, favorite_vectors)
        max_similarities = np.max(similarities, axis=1)
        
        # 5. 计算每篇论文的关键词得分
        print("计算关键词得分...")
        keyword_scores = np.array([
            self.calculate_keyword_score(paper, keyword_weights)
            for paper in papers_to_process
        ])
        
        # 归一化关键词得分到[0, 1]区间
        if keyword_scores.max() > 0:
            keyword_scores = keyword_scores / keyword_scores.max()
        
        # 6. 加权求和得到最终得分
        final_scores = (tfidf_weight * max_similarities + 
                       keyword_weight * keyword_scores)
        
        # 7. 将分数存入数据库
        print(f"更新 {len(papers_to_process)} 篇论文的推荐分数...")
        updated_count = 0
        
        for i, paper in enumerate(papers_to_process):
            paper_id = paper['number']
            score = float(final_scores[i])
            
            # 使用 $set 更新或创建 recommendation_scores 字段
            result = self.papers_collection.update_one(
                {'number': paper_id},
                {'$set': {f'recommendation_scores.{username}': score}}
            )
            
            if result.modified_count > 0 or result.matched_count > 0:
                updated_count += 1
        
        print(f"成功更新 {updated_count} 篇论文的推荐分数")
        return updated_count
    
    def get_recommendations_from_stored_scores(self, username, top_n=10, exclude_favorites=True, date_filter=None):
        """
        从存储的分数中获取推荐论文
        
        参数:
            username: 用户名
            top_n: 推荐论文数量
            exclude_favorites: 是否排除已收藏的论文
            date_filter: 日期过滤，只推荐此日期之后的论文 (YYYY-MM-DD格式)
        
        返回:
            推荐论文列表
        """
        # 构建查询条件
        query = {f'recommendation_scores.{username}': {'$exists': True}}
        if date_filter:
            query['date'] = {'$gte': date_filter}
        
        # 如果需要排除已收藏的论文
        if exclude_favorites:
            favorite_papers = self.get_user_favorites(username)
            favorite_ids = [paper['number'] for paper in favorite_papers]
            if favorite_ids:
                query['number'] = {'$nin': favorite_ids}
        
        # 查询并按分数排序
        papers = list(self.papers_collection.find(query).sort(
            f'recommendation_scores.{username}', -1
        ).limit(top_n))
        
        # 构建返回格式
        recommendations = []
        for paper in papers:
            score = paper.get('recommendation_scores', {}).get(username, 0)
            recommendations.append({
                'paper': paper,
                'final_score': score,
                'tfidf_score': 0,  # 这里无法分离，如需要可以单独存储
                'keyword_score': 0
            })
        
        return recommendations

    def print_recommendations(self, recommendations):
        """打印推荐结果"""
        print("\n" + "="*80)
        print("推荐论文列表")
        print("="*80)
        
        for i, rec in enumerate(recommendations, 1):
            paper = rec['paper']
            final_score = rec['final_score']
            tfidf_score = rec.get('tfidf_score', 0)
            keyword_score = rec.get('keyword_score', 0)
            
            print(f"\n{i}. [总分:{final_score:.4f} | TF-IDF:{tfidf_score:.4f} | 关键词:{keyword_score:.4f}]")
            print(f"   {paper.get('title', 'N/A')}")
            print(f"   编号: {paper.get('number', 'N/A')}")
            print(f"   链接: {paper.get('href', paper.get('web', 'N/A'))}")
            
            # 打印关键词（如果有）
            if 'keywords' in paper and paper['keywords']:
                keywords = paper['keywords'][:5]  # 只显示前5个关键词
                print(f"   关键词: {', '.join(keywords)}")
            
            # 打印摘要前100个字符
            summary = paper.get('summary', '')
            if summary:
                print(f"   摘要: {summary[:50]}...")

# 使用示例
if __name__ == "__main__":
    # 连接数据库
    # client = MongoClient('mongodb://localhost:27017/')
    # 连接到MongoDB
    # 根据本地 MongoDB 是否在运行来选择连接地址
    if is_local_mongo_running():
        mongo_uri = 'mongodb://localhost:27017/'
        print("连接到本地 MongoDB")
    else:
        mongo_uri = 'mongodb://localhost:27017/'
        print("连接到远程 MongoDB")
    client = MongoClient(mongo_uri)
    db = client['arxiv_papers']
    
    # 创建推荐器
    recommender = PaperRecommender(db)
    
    # 为用户推荐论文（可以调整权重）
    username = "admin"

    # 方式1: 计算并存储所有论文的推荐分数
    print("=" * 80)
    print("计算并存储推荐分数...")
    print("=" * 80)
    recommender.calculate_and_store_scores(
        username,
        keyword_weight=0.3,
        tfidf_weight=0.7
    )
    
    # # 方式2: 从存储的分数中获取推荐
    # print("\n" + "=" * 80)
    # print("从存储的分数中获取推荐...")
    # print("=" * 80)
    # recommendations = recommender.get_recommendations_from_stored_scores(
    #     username,
    #     top_n=10,
    #     exclude_favorites=True  # 设为False可以包含已收藏的论文
    # )
    
    # # 打印推荐结果
    # recommender.print_recommendations(recommendations)

    # recommendations = recommender.recommend_papers(
    #     username, 
    #     top_n=10,
    #     keyword_weight=0.5,  # 关键词权重
    #     tfidf_weight=0.5     # TF-IDF权重
    # )
    
    # # 打印推荐结果
    # recommender.print_recommendations(recommendations)
