from pymongo import MongoClient
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

client = MongoClient("mongodb://localhost:27017/")
db = client["arxiv_papers"]
users_collection = db["users"]
papers_collection = db["papers"]

class UserManager:
    @staticmethod
    def create_user(username, password, email=None):
        """创建新用户"""
        if users_collection.find_one({"username": username}):
            return False, "用户名已存在"
        
        user = {
            "username": username,
            "password_hash": generate_password_hash(password),
            "email": email,
            "created_at": datetime.now(),
            "favorites": {}  # {paper_id: rating}
        }
        
        users_collection.insert_one(user)
        return True, "用户创建成功"
    
    @staticmethod
    def verify_user(username, password):
        """验证用户登录"""
        user = users_collection.find_one({"username": username})
        if user and check_password_hash(user["password_hash"], password):
            return True, user
        return False, None
    
    @staticmethod
    def get_user_favorites(username):
        """获取用户收藏列表"""
        user = users_collection.find_one({"username": username})
        return user.get("favorites", {}) if user else {}
    
    @staticmethod
    def toggle_favorite(username, paper_id, rating=1):
        """切换收藏状态"""
        user = users_collection.find_one({"username": username})
        if not user:
            return False, False, 0
        
        favorites = user.get("favorites", {})
        paper_id = str(paper_id)
        
        # 如果已收藏则取消，否则添加
        if paper_id in favorites:
            # 取消收藏 - 从用户的 favorites 中移除
            users_collection.update_one(
                {"username": username},
                {"$unset": {f"favorites.{paper_id}": ""}}
            )
            # 从论文的 favorited_by 中移除
            papers_collection.update_one(
                {"number": paper_id},
                {"$unset": {f"favorited_by.{username}": ""}}
            )
            new_favorite = False
            new_rating = 0
        else:
            # 添加收藏 - 添加到用户的 favorites
            users_collection.update_one(
                {"username": username},
                {"$set": {f"favorites.{paper_id}": rating}}
            )
            # 添加到论文的 favorited_by
            papers_collection.update_one(
                {"number": paper_id},
                {"$set": {f"favorited_by.{username}": rating}},
                upsert=True  # 如果 favorited_by 字段不存在则创建
            )
            new_favorite = True
            new_rating = rating
        
        return True, new_favorite, new_rating
    
    @staticmethod
    def set_rating(username, paper_id, rating):
        """设置论文评分（必须已收藏）"""
        if rating < 1 or rating > 4:
            return False
        
        paper_id = str(paper_id)
        
        # 更新用户收藏列表中的评分
        result = users_collection.update_one(
            {"username": username, f"favorites.{paper_id}": {"$exists": True}},
            {"$set": {f"favorites.{paper_id}": rating}}
        )
        
        # 如果用户还未收藏，先添加收藏
        if result.matched_count == 0:
            users_collection.update_one(
                {"username": username},
                {"$set": {f"favorites.{paper_id}": rating}}
            )
        
        # 更新论文的收藏者列表中的评分
        papers_collection.update_one(
            {"number": paper_id},
            {"$set": {f"favorited_by.{username}": rating}},
            upsert=True
        )
        
        return True
    
    @staticmethod
    def get_paper_favorite_count(paper_id):
        """获取论文被收藏的次数"""
        paper = papers_collection.find_one({"number": str(paper_id)})
        if paper and "favorited_by" in paper:
            return len(paper["favorited_by"])
        return 0
    
    @staticmethod
    def get_user_rating_for_paper(username, paper_id):
        """获取用户对某篇论文的评分"""
        user = users_collection.find_one({"username": username})
        if user and "favorites" in user:
            return user["favorites"].get(str(paper_id), 0)
        return 0