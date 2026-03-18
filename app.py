from flask import Flask, render_template, request, jsonify, session, redirect, url_for, send_file
import json
import os
import functools
from cachelib import SimpleCache
from user_manager import UserManager
import re

from recommender import PaperRecommender
import pandas as pd
from io import BytesIO

from datetime import datetime, timedelta
import uuid

from logger_config import logger

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'dev-secret-key-change-in-production')
cache = SimpleCache()

# 记录应用启动
logger.info("=" * 50)
logger.info("应用启动")
logger.info("=" * 50)

# 最大并发用户数
MAX_CONCURRENT_USERS = 5
# 用户会话超时时间（秒）
SESSION_TIMEOUT = 300  # 5分钟

app.jinja_env.globals.update(max=max, min=min)

from pymongo import MongoClient
from bson import ObjectId

client = MongoClient("mongodb://localhost:27017/")
db = client["arxiv_papers"]
papers_collection = db["papers"]
users_collection = db["users"]

SUPPORTED_VENUES = ['AAAI', 'ACL', 'COLM', 'EMNLP', 'ICLR', 'ICML', 'IJCAI', 'NeurIPS']

# 登录验证装饰器
def login_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        logger.info(f"用户登录尝试: {username}, IP: {request.remote_addr}")
        password = request.form.get('password')
        
        success, user = UserManager.verify_user(username, password)
        if success:
            session['username'] = username
            logger.info(f"用户登录成功: {username}")
            return redirect(url_for('index'))
        else:
            logger.warning(f"用户登录失败: {username}, 原因: 用户名或密码错误")
            return render_template('login.html', error='用户名或密码错误')
    
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        logger.info(f"新用户注册尝试: {username}, 邮箱: {email}")
        
        password = request.form.get('password')
        
        success, message = UserManager.create_user(username, password, email)
        if success:
            logger.info(f"用户注册成功: {username}")
            return redirect(url_for('login'))
        else:
            logger.warning(f"用户注册失败: {username}, 原因: {message}")
            return render_template('register.html', error=message)
    
    return render_template('register.html')

@app.route('/logout')
def logout():
    username = session.get('username')
    session.pop('username', None)
    logger.info(f"用户登出: {username}")
    return redirect(url_for('login'))

def get_available_dates(limit=None):
    """从MongoDB获取所有可用日期，可选限制返回数量"""
    pipeline = [
        {"$match": {"date": {"$exists": True, "$ne": None}}},
        {"$group": {"_id": "$date"}},
        {"$sort": {"_id": -1}}
    ]
    if limit:
        pipeline.append({"$limit": limit})
    dates = papers_collection.aggregate(pipeline)
    return [d["_id"] for d in dates]

def get_available_venues():
    """获取所有可用的会议信息"""
    venues = papers_collection.distinct("venue")
    # 按会议名称分组
    venue_dict = {}
    for venue in venues:
        if venue and '-' in venue:
            conf_name, year = venue.split('-', 1)
            if conf_name in SUPPORTED_VENUES:
                if conf_name not in venue_dict:
                    venue_dict[conf_name] = []
                venue_dict[conf_name].append(year)
    
    # 对每个会议的年份进行排序
    for conf in venue_dict:
        venue_dict[conf] = sorted(venue_dict[conf], reverse=True)
    
    return venue_dict

# 添加一个缓存装饰器
def cached(timeout=3600):
    def decorator(f):
        @functools.wraps(f)
        def decorated_function(*args, **kwargs):
            cache_key = f.__name__ + str(args) + str(kwargs)
            rv = cache.get(cache_key)
            if rv is None:
                rv = f(*args, **kwargs)
                cache.set(cache_key, rv, timeout=timeout)
            return rv
        return decorated_function
    return decorator

# 新增：分页获取日期的函数
@cached(timeout=3600)  # 缓存1小时
def get_dates_paginated(page=1, limit=50):
    """分页获取日期，并缓存结果"""
    all_dates = get_available_dates()
    total = len(all_dates)
    start = (page - 1) * limit
    end = min(start + limit, total)
    return {
        'dates': all_dates,
        'total': total,
        'has_more': end < total
    }

@cached(timeout=3600)  # 缓存1小时
def get_venues_cached():
    """缓存会议信息"""
    return get_available_venues()

def sanitize_paper_id(paper_id):
    """将论文ID转换为MongoDB安全的键名"""
    return str(paper_id).replace('.', '_')

def unsanitize_paper_id(sanitized_id):
    """将MongoDB键名还原为论文ID"""
    return str(sanitized_id).replace('_', '.')

def get_user_paper_info(username, paper_id):
    """获取用户对特定论文的收藏信息"""
    if not username:
        return {'favorite': False, 'rating': 0}
    
    user = users_collection.find_one({'username': username})
    if not user:
        return {'favorite': False, 'rating': 0}
    
    favorites = user.get('favorites', {})
    # 使用转换后的ID查找
    safe_id = sanitize_paper_id(paper_id)
    rating = favorites.get(safe_id, 0)
    
    return {
        'favorite': rating > 0,
        'rating': rating
    }

def get_paper_favorite_count(paper_id):
    """获取论文的总收藏数"""
    paper = papers_collection.find_one({'number': str(paper_id)})
    if not paper:
        return 0
    
    favorited_by = paper.get('favorited_by', {})
    return len(favorited_by)

def load_papers(date_str=None, venue=None, username=None):
    """从MongoDB加载论文，并添加用户收藏信息"""
    logger.info(f"加载论文 - 用户: {username}, 日期: {date_str}, 会议: {venue}")
    query = {}
    if date_str:
        query["date"] = date_str
    if venue:
        query["venue"] = venue
    

    try:
        documents = list(papers_collection.find(query))
    
        # 获取用户收藏信息
        user_favorites = {}
        if username:
            user = users_collection.find_one({'username': username})
            if user:
                # 将数据库中的 sanitized ID 还原为原始格式
                raw_favorites = user.get('favorites', {})
                user_favorites = {unsanitize_paper_id(k): v for k, v in raw_favorites.items()}
        
        for doc in documents:
            # 处理作者信息
            if "authors" in doc and doc["authors"]:
                if len(doc["authors"]) > 5:
                    doc["authors"] = ", ".join(doc["authors"][:5]) + " 等"
                else:
                    doc["authors"] = ", ".join(doc["authors"])
            
            # 添加用户收藏信息
            paper_id = str(doc.get("number", ""))
            rating = user_favorites.get(paper_id, 0)
            doc["favorite"] = rating > 0
            doc["rating"] = rating
            
            # 添加总收藏数
            favorited_by = doc.get("favorited_by", {})
            doc["favorite_count"] = len(favorited_by)
        
        documents.sort(key=lambda d: len(d.get("title", "")))
        
        return documents
    except Exception as e:
        logger.error(f"加载论文失败: {str(e)}", exc_info=True)
        return []

@app.route('/favorites')
@login_required
def favorites_web():
    """显示用户收藏的论文"""
    username = session.get('username')
    logger.info(f"用户访问收藏页: {username}")
    
    # 获取用户收藏信息
    user = users_collection.find_one({'username': username})
    if not user or not user.get('favorites'):
        return render_template('favorites.html',
                             papers=[],
                             username=username,
                             total_papers=0)
    
    # 获取收藏的论文ID列表
    favorites = user.get('favorites', {})
    # 将 sanitized ID 还原为原始格式
    paper_ids = [unsanitize_paper_id(k) for k in favorites.keys()]
    
    # 从数据库获取这些论文
    papers = list(papers_collection.find({'number': {'$in': paper_ids}}))
    
    # 添加用户的评分信息
    for paper in papers:
        paper_id = str(paper.get('number', ''))
        rating = favorites.get(sanitize_paper_id(paper_id), 0)
        paper['favorite'] = True
        paper['rating'] = rating
        paper['favorite_count'] = len(paper.get('favorited_by', {}))
        
        # 处理作者信息
        if "authors" in paper and paper["authors"]:
            if len(paper["authors"]) > 5:
                paper["authors"] = ", ".join(paper["authors"][:5]) + " 等"
            else:
                paper["authors"] = ", ".join(paper["authors"])
    
    # 按评分排序（高到低）
    papers.sort(key=lambda x: x.get('rating', 0), reverse=True)
    
    # 分页
    page = request.args.get('page', 1, type=int)
    per_page = 120
    total = len(papers)
    start = (page - 1) * per_page
    end = start + per_page
    paginated_papers = papers[start:end]
    
    return render_template('favorites.html',
                         papers=paginated_papers,
                         username=username,
                         page=page,
                         total_pages=(total + per_page - 1) // per_page,
                         total_papers=total)

def get_available_keywords(date_str=None, venue=None):
    """获取指定日期或会议的所有关键词（按出现次数排序）"""
    query = {}
    if date_str:
        query["date"] = date_str
    if venue:
        query["venue"] = venue
    
    pipeline = [
        {"$match": query},
        {"$unwind": "$keywords"},
        {"$group": {
            "_id": "$keywords",
            "count": {"$sum": 1}
        }},
        {"$sort": {"count": -1}}  # 按出现次数降序排列
    ]
    
    keywords = papers_collection.aggregate(pipeline)
    return [k["_id"] for k in keywords if k["_id"]]

def filter_papers(papers, selected_keywords=None, search_terms=None):
    """根据关键词和搜索词过滤论文
    search_terms: 列表的列表，每个子列表代表一行的搜索词（交集），不同行之间取并集
    """
    if not selected_keywords and not search_terms:
        return papers
    
    filtered_papers = []
    
    for paper in papers:
        include_paper = True
        
        # 关键词过滤
        if selected_keywords:
            paper_keywords = paper.get('keywords', [])
            if not any(keyword in paper_keywords for keyword in selected_keywords):
                include_paper = False
        
        # 搜索词过滤（新逻辑）
        if search_terms and include_paper:
            title = paper.get('title', '').lower()
            summary = paper.get('summary', '').lower()
            trans_title = paper.get('trans_title', '').lower()
            trans_abstract = paper.get('trans_abstract', '').lower()
            
            # 组合所有可搜索的文本
            searchable_text = f"{title} {summary} {trans_title} {trans_abstract}".lower()
            
            # 行之间取并集：只要满足任意一行的条件即可
            line_matched = False
            for line_terms in search_terms:
                # 行内取交集：必须包含该行的所有词
                if line_terms:  # 跳过空行
                    all_terms_matched = all(
                        re.search(r'\b' + re.escape(term.strip().lower()) + r'\b', searchable_text)
                        for term in line_terms if term.strip()
                    )
                    if all_terms_matched:
                        line_matched = True
                        break
            
            if not line_matched:
                include_paper = False
        
        if include_paper:
            filtered_papers.append(paper)
    
    return filtered_papers

# @app.route('/motivations_vis')
# @login_required
# def motivations_vis():
#     """Visualization of paper motivations"""
#     try:
#         analyzer = MotivationAnalysis(db)
#         data = analyzer.analyze_motivations()
#     except Exception as e:
#         logger.error(f"Error in motivation analysis: {e}")
#         # Fallback to empty list or basic mock if instantiation fails
#         data = []
        
#     return render_template('motivations_vis.html', data=data, username=session.get('username'))

@app.route('/')
@login_required
def index():
    username = session.get('username')
    logger.info(f"用户访问首页: {username}, 参数: {dict(request.args)}")
    
    # 获取查询参数
    selected_date = request.args.get('date')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    selected_venue = request.args.get('venue')
    view_type = request.args.get('type', 'date')
    
    # 新增过滤和排序参数
    selected_keywords = request.args.getlist('keywords')
    search_query = request.args.get('search', '').strip()
    sort_by = request.args.get('sort_by', 'recommendation')  # 默认按分数排序
    
    # 解析搜索词
    search_terms = None
    if search_query:
        lines = [line.strip() for line in search_query.split('\n') if line.strip()]
        search_terms = [[term.strip() for term in line.split(',') if term.strip()] 
                       for line in lines]
    
    # 获取会议信息用于导航
    venues_data = get_venues_cached()
    
    if view_type == 'venue' and selected_venue:
        # 按会议查看
        papers = load_papers(venue=selected_venue, username=username)
        available_keywords = get_available_keywords(venue=selected_venue)
        page_title = f"{selected_venue} 论文"
        selected_date = None
        dates_data = {'dates': [], 'total': 0}
    else:
        # 按日期查看（默认模式）
        dates_data = get_dates_paginated(page=1, limit=120)
        recent_dates = dates_data['dates']
        
        if not recent_dates:
            return "No data available"
        
        # 处理日期范围查询
        if start_date and end_date:
            papers = load_papers_by_date_range(start_date, end_date, username)
            available_keywords = get_available_keywords_by_range(start_date, end_date)
            page_title = f"{start_date} 至 {end_date} 论文"
            selected_date = None
        else:
            # 单日期查询
            if not selected_date:
                selected_date = recent_dates[0] if recent_dates else ""
            
            # 日期格式验证
            try:
                if selected_date:
                    datetime.strptime(selected_date, "%Y-%m-%d")
            except ValueError:
                selected_date = recent_dates[0] if recent_dates else ""
            
            papers = load_papers(date_str=selected_date, username=username)
            available_keywords = get_available_keywords(date_str=selected_date)
            page_title = f"{selected_date} 论文"
        
        selected_venue = None
    
    # 应用过滤
    if selected_keywords or search_terms:
        papers = filter_papers(papers, selected_keywords, search_terms)
    
    # 新增:应用排序,传入用户名
    papers = sort_papers(papers, sort_by, username)
    
    # 分页参数
    page = request.args.get('page', 1, type=int)
    per_page = 210
    
    total = len(papers)
    start = (page - 1) * per_page
    end = start + per_page
    paginated_papers = papers[start:end]
    
    return render_template('index.html',
                         papers=paginated_papers,
                         username=username,
                         recent_dates=dates_data.get('dates', []), 
                         total_dates=dates_data.get('total', 0),
                         selected_date=selected_date,
                         start_date=start_date,
                         end_date=end_date,
                         selected_venue=selected_venue,
                         view_type=view_type,
                         page_title=page_title,
                         venues_data=venues_data,
                         page=page,
                         total_pages=(total + per_page - 1) // per_page,
                         available_keywords=available_keywords,
                         selected_keywords=selected_keywords,
                         search_query=search_query,
                         sort_by=sort_by,  # 新增：传递排序参数到模板
                         total_papers=total)

# 在 filter_papers 函数后添加新的排序函数
def sort_papers(papers, sort_by='default', username=None):
    """
    根据指定方式排序论文
    
    Args:
        papers: 论文列表
        sort_by: 排序方式 ('default', 'favorites', 'recommendation')
        username: 当前用户名(用于推荐分数排序)
    
    Returns:
        排序后的论文列表
    """
    if sort_by == 'favorites':
        # 按收藏数量降序排序
        return sorted(papers, key=lambda p: p.get('favorite_count', 0), reverse=True)
    elif sort_by == 'recommendation':
        # 按 paper_analysis.value_score 排序
        # 首先将没有分数的论文排在前面，然后将其余分数按从高到低排序
        def get_value_score_key(paper):
            paper_analysis = paper.get('paper_analysis', {})
            value_score = paper_analysis.get('value_score') if paper_analysis else None
            if value_score is None:
                # 没有分数的排在前面，使用元组 (1, 0)
                return (1, 0)
            else:
                # 有分数的按分数从高到低排序
                return (0, value_score)
        return sorted(papers, key=get_value_score_key, reverse=True)
    else:
        # 默认排序(按标题长度)
        return sorted(papers, key=lambda p: len(p.get('title', '')))

# 新增：按日期范围加载论文
def load_papers_by_date_range(start_date, end_date, username=None):
    """从MongoDB加载日期范围内的论文"""
    logger.info(f"加载日期范围论文 - 用户: {username}, 范围: {start_date} 至 {end_date}")
    
    query = {
        "date": {
            "$gte": start_date,
            "$lte": end_date
        }
    }
    
    try:
        documents = list(papers_collection.find(query))
        
        # 获取用户收藏信息
        user_favorites = {}
        if username:
            user = users_collection.find_one({'username': username})
            if user:
                raw_favorites = user.get('favorites', {})
                user_favorites = {unsanitize_paper_id(k): v for k, v in raw_favorites.items()}
        
        for doc in documents:
            # 处理作者信息
            if "authors" in doc and doc["authors"]:
                if len(doc["authors"]) > 5:
                    doc["authors"] = ", ".join(doc["authors"][:5]) + " 等"
                else:
                    doc["authors"] = ", ".join(doc["authors"])
            
            # 添加用户收藏信息
            paper_id = str(doc.get("number", ""))
            rating = user_favorites.get(paper_id, 0)
            doc["favorite"] = rating > 0
            doc["rating"] = rating
            
            # 添加总收藏数
            favorited_by = doc.get("favorited_by", {})
            doc["favorite_count"] = len(favorited_by)
        
        documents.sort(key=lambda d: (d.get("date", ""), len(d.get("title", ""))))
        
        return documents
    except Exception as e:
        logger.error(f"加载日期范围论文失败: {str(e)}", exc_info=True)
        return []

# 新增：获取日期范围内的关键词
def get_available_keywords_by_range(start_date, end_date):
    """获取日期范围内的所有关键词"""
    query = {
        "date": {
            "$gte": start_date,
            "$lte": end_date
        }
    }
    
    pipeline = [
        {"$match": query},
        {"$unwind": "$keywords"},
        {"$group": {
            "_id": "$keywords",
            "count": {"$sum": 1}
        }},
        {"$sort": {"count": -1}}
    ]
    
    keywords = papers_collection.aggregate(pipeline)
    return [k["_id"] for k in keywords if k["_id"]]

# 新增API接口用于AJAX获取关键词
@app.route('/api/keywords')
def get_keywords_api():
    date_str = request.args.get('date')
    venue = request.args.get('venue')
    keywords = get_available_keywords(date_str=date_str, venue=venue)
    return jsonify({'keywords': keywords})

# 论文详情页面
@app.route('/paper/<paper_id>')
@login_required
def paper_detail(paper_id):
    """显示论文详情页面"""
    username = session.get('username')
    logger.info(f"用户访问论文详情: {username}, 论文ID: {paper_id}")
    
    # 查找论文
    paper = papers_collection.find_one({'number': str(paper_id)})
    
    if not paper:
        return "论文不存在", 404
    
    # 处理作者信息
    if "authors" in paper and paper["authors"]:
        if isinstance(paper["authors"], list):
            if len(paper["authors"]) > 5:
                paper["authors"] = ", ".join(paper["authors"][:5]) + " 等"
            else:
                paper["authors"] = ", ".join(paper["authors"])
    
    # 获取用户收藏信息
    user_favorites = {}
    if username:
        user = users_collection.find_one({'username': username})
        if user:
            raw_favorites = user.get('favorites', {})
            user_favorites = {unsanitize_paper_id(k): v for k, v in raw_favorites.items()}
    
    # 添加用户收藏信息
    paper_id_str = str(paper.get("number", ""))
    rating = user_favorites.get(paper_id_str, 0)
    paper["favorite"] = rating > 0
    paper["rating"] = rating
    
    # 添加总收藏数
    favorited_by = paper.get("favorited_by", {})
    paper["favorite_count"] = len(favorited_by)
    
    return render_template('paper_detail.html',
                         paper=paper,
                         username=username)

@app.route('/toggle_favorite', methods=['POST'])
@login_required
def toggle_favorite():
    username = session.get('username')
    data = request.json
    paper_id = str(data["number"])
    safe_id = sanitize_paper_id(paper_id)  # 转换ID
    
    # 获取当前用户收藏
    user = users_collection.find_one({'username': username})
    if not user:
        return jsonify(success=False, message='用户不存在')
    
    favorites = user.get('favorites', {})
    current_rating = favorites.get(safe_id, 0)  # 使用转换后的ID
    
    # 切换收藏状态
    if current_rating > 0:
        # 取消收藏
        new_rating = 0
        is_favorite = False
        # 从用户收藏中移除
        users_collection.update_one(
            {'username': username},
            {'$unset': {f'favorites.{safe_id}': ''}}  # 使用转换后的ID
        )
        # 从论文的收藏列表中移除
        papers_collection.update_one(
            {'number': paper_id},
            {'$unset': {f'favorited_by.{username}': ''}}
        )
    else:
        # 添加收藏（默认评分1）
        new_rating = 1
        is_favorite = True
        # 添加到用户收藏
        users_collection.update_one(
            {'username': username},
            {'$set': {f'favorites.{safe_id}': new_rating}}  # 使用转换后的ID
        )
        # 添加到论文的收藏列表
        papers_collection.update_one(
            {'number': paper_id},
            {'$set': {f'favorited_by.{username}': new_rating}}
        )
    
    # 获取论文的总收藏数
    favorite_count = get_paper_favorite_count(paper_id)
    
    return jsonify(
        success=True,
        favorite=is_favorite,
        rating=new_rating,
        favorite_count=favorite_count
    )

@app.route('/toggle_not_interested', methods=['POST'])
def toggle_not_interested():
    data = request.json
    paper_id = str(data["number"])
    update_query = {"number": paper_id}
    # 使用原子操作切换状态
    doc = papers_collection.find_one(update_query)
    if doc:
        new_not_interested = not doc.get("not_interested", False)
        result = papers_collection.update_one(update_query, {"$set": {"not_interested": new_not_interested}})
    else:
        return jsonify(success=False)

    if result.modified_count == 0:
        return jsonify(success=False)

    # 获取更新后的状态
    paper = papers_collection.find_one({"number": paper_id})
    return jsonify(
        success=True,
        not_interested=paper["not_interested"]
    )

@app.route('/set_rating', methods=['POST'])
@login_required
def set_rating():
    username = session.get('username')
    data = request.json
    paper_id = str(data["number"])
    safe_id = sanitize_paper_id(paper_id)  # 转换ID
    rating = int(data["rating"])
    
    if rating < 0 or rating > 4:
        return jsonify(success=False, message='评分必须在0-4之间')
    
    # 更新用户收藏
    if rating == 0:
        # 评分为0表示取消收藏
        users_collection.update_one(
            {'username': username},
            {'$unset': {f'favorites.{safe_id}': ''}}  # 使用转换后的ID
        )
        papers_collection.update_one(
            {'number': paper_id},
            {'$unset': {f'favorited_by.{username}': ''}}
        )
        is_favorite = False
    else:
        # 设置评分并收藏
        users_collection.update_one(
            {'username': username},
            {'$set': {f'favorites.{safe_id}': rating}}  # 使用转换后的ID
        )
        papers_collection.update_one(
            {'number': paper_id},
            {'$set': {f'favorited_by.{username}': rating}}
        )
        is_favorite = True
    
    # 获取论文的总收藏数
    favorite_count = get_paper_favorite_count(paper_id)
    
    return jsonify(
        success=True,
        favorite=is_favorite,
        rating=rating,
        favorite_count=favorite_count
    )

# 修改日期API，支持分页
@app.route('/api/available_dates')
def get_available_dates_api():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 120, type=int)
    dates_data = get_dates_paginated(page=page, limit=limit)
    return jsonify(dates_data)

# 添加API获取最近的日期，用于初始加载
@app.route('/api/recent_dates')
def get_recent_dates_api():
    dates_data = get_dates_paginated(page=1, limit=30)
    return jsonify(dates_data)

# 新增：获取会议信息的API
@app.route('/api/venues')
def get_venues_api():
    venues_data = get_venues_cached()
    return jsonify(venues_data)

def fetch_paper_by_id(paper_id):
    """
    根据论文ID从数据库获取论文信息
    
    Args:
        paper_id (str): 论文ID
        
    Returns:
        dict: 论文数据，如果不存在则返回None
    """
    try:
        # 确保ID是字符串格式
        paper_id = str(paper_id)
        
        # 从论文集合中查询
        paper = papers_collection.find_one({"number": paper_id})
        
        if paper:
            # 处理MongoDB的ObjectId，转换为字符串以便JSON序列化
            if "_id" in paper:
                paper["_id"] = str(paper["_id"])
            if "authors" in paper and paper["authors"]:
                if len(paper["authors"]) > 5:
                    paper["authors"] = ", ".join(paper["authors"][:5]) + " 等"
                else:
                    paper["authors"] = ", ".join(paper["authors"])
            return paper
        
        return None
    except Exception as e:
        print(f"获取论文时出错: {e}")
        return None

# 修改获取论文详情API
@app.route('/api/paper/<number>')
@login_required
def get_paper(number):
    username = session.get('username')
    paper = fetch_paper_by_id(number)
    
    if paper:
        # 添加用户收藏信息
        user_info = get_user_paper_info(username, number)
        paper['favorite'] = user_info['favorite']
        paper['rating'] = user_info['rating']
        paper['favorite_count'] = get_paper_favorite_count(number)
        
        return jsonify({
            'success': True,
            'paper': paper
        })
    
    return jsonify({
        'success': False,
        'message': '论文不存在'
    })

@app.route('/api/recommend_papers', methods=['POST'])
@login_required
def recommend_papers_api():
    """推荐论文API"""
    username = session.get('username')
    data = request.json
    
    top_n = int(data.get('top_n', 10))
    days_range = int(data.get('days_range', 30))
    keyword_weight = float(data.get('keyword_weight', 0.5))
    tfidf_weight = float(data.get('tfidf_weight', 0.5))
    
    logger.info(f"推荐论文请求 - 用户: {username}, 数量: {top_n}, 天数: {days_range}, "
                f"关键词权重: {keyword_weight}, 相似度权重: {tfidf_weight}")
    
    if top_n < 1 or top_n > 100:
        logger.warning(f"推荐数量超出范围 - 用户: {username}, 数量: {top_n}")
        return jsonify({'success': False, 'message': '推荐数量必须在1-100之间'})
    if days_range < 1 or days_range > 1024:
        logger.warning(f"时间范围超出限制 - 用户: {username}, 天数: {days_range}")
        return jsonify({'success': False, 'message': '时间范围必须在1-1024天之间'})
    
    try:
        recommender = PaperRecommender(db)
        start_date = (datetime.now() - timedelta(days=days_range)).strftime('%Y-%m-%d')
        
        recommendations = recommender.recommend_papers(
            username,
            top_n=top_n,
            keyword_weight=keyword_weight,
            tfidf_weight=tfidf_weight,
            date_filter=start_date
        )
        
        if not recommendations:
            logger.warning(f"推荐结果为空 - 用户: {username}")
            return jsonify({
                'success': False,
                'message': '没有找到推荐的论文，请先收藏一些论文'
            })
        
        logger.info(f"推荐成功 - 用户: {username}, 返回 {len(recommendations)} 篇论文")
        
        # 获取用户收藏信息
        user = users_collection.find_one({'username': username})
        user_favorites = {}
        if user:
            raw_favorites = user.get('favorites', {})
            user_favorites = {unsanitize_paper_id(k): v for k, v in raw_favorites.items()}
        
        # 准备返回数据
        results = []
        for rec in recommendations:
            paper = rec['paper']
            paper_id = paper.get('number', '')
            rating = user_favorites.get(paper_id, 0)
            
            results.append({
                'title': paper.get('title', ''),
                'trans_title': paper.get('trans_title', ''),
                'number': paper_id,
                'href': paper.get('href', paper.get('web', '')),
                'date': paper.get('date', ''),
                'score': rec['final_score'],
                'authors': paper.get('authors', ''),
                'keywords': ', '.join(paper.get('keywords', [])[:3]),
                'favorite': rating > 0,
                'rating': rating
            })
        
        return jsonify({
            'success': True,
            'recommendations': results,
            'count': len(results)
        })
    
    except Exception as e:
        logger.error(f"推荐论文失败 - 用户: {username}, 错误: {str(e)}", exc_info=True)
        return jsonify({
            'success': False,
            'message': f'推荐失败: {str(e)}'
        })

@app.route('/recommendations')
@login_required
def recommendations():
    """推荐论文页面"""
    username = session.get('username')
    logger.info(f"用户访问推荐页面: {username}, 参数: {dict(request.args)}")
    
    # 获取推荐参数
    top_n = request.args.get('top_n', 10, type=int)
    days_range = request.args.get('days_range', 30, type=int)
    keyword_weight = request.args.get('keyword_weight', 0.5, type=float)
    tfidf_weight = request.args.get('tfidf_weight', 0.5, type=float)
    
    papers = []
    total_papers = 0
    
    # 如果有参数，执行推荐
    if request.args:
        try:
            recommender = PaperRecommender(db)
            start_date = (datetime.now() - timedelta(days=days_range)).strftime('%Y-%m-%d')
            
            recommendations = recommender.recommend_papers(
                username,
                top_n=top_n,
                keyword_weight=keyword_weight,
                tfidf_weight=tfidf_weight,
                date_filter=start_date
            )
            
            if recommendations:
                # 获取用户收藏信息
                user = users_collection.find_one({'username': username})
                user_favorites = {}
                if user:
                    raw_favorites = user.get('favorites', {})
                    user_favorites = {unsanitize_paper_id(k): v for k, v in raw_favorites.items()}
                
                # 处理推荐结果
                for rec in recommendations:
                    paper = rec['paper']
                    paper_id = str(paper.get('number', ''))
                    rating = user_favorites.get(paper_id, 0)
                    
                    # 处理作者信息
                    if "authors" in paper and paper["authors"]:
                        if len(paper["authors"]) > 5:
                            paper["authors"] = ", ".join(paper["authors"][:5]) + " 等"
                        else:
                            paper["authors"] = ", ".join(paper["authors"])
                    
                    paper['favorite'] = rating > 0
                    paper['rating'] = rating
                    paper['score'] = rec['final_score']
                    papers.append(paper)
                
                total_papers = len(papers)
                logger.info(f"推荐成功 - 用户: {username}, 返回 {total_papers} 篇论文")
        
        except Exception as e:
            logger.error(f"推荐失败 - 用户: {username}, 错误: {str(e)}", exc_info=True)
    
    return render_template('recommendations.html',
                         papers=papers,
                         username=username,
                         total_papers=total_papers,
                         top_n=top_n,
                         days_range=days_range,
                         keyword_weight=keyword_weight,
                         tfidf_weight=tfidf_weight)

@app.route('/api/download_recommendations', methods=['POST'])
@login_required
def download_recommendations():
    """下载推荐论文Excel文件"""
    username = session.get('username')
    logger.info(f"下载推荐Excel - 用户: {username}")
    data = request.json
    
    top_n = int(data.get('top_n', 10))
    days_range = int(data.get('days_range', 30))
    keyword_weight = float(data.get('keyword_weight', 0.5))
    tfidf_weight = float(data.get('tfidf_weight', 0.5))
    
    try:
        # 创建推荐器
        recommender = PaperRecommender(db)
        
        # 获取推荐
        start_date = (datetime.now() - timedelta(days=days_range)).strftime('%Y-%m-%d')
        recommendations = recommender.recommend_papers(
            username,
            top_n=top_n,
            keyword_weight=keyword_weight,
            tfidf_weight=tfidf_weight,
            date_filter=start_date
        )
        
        if not recommendations:
            return jsonify({
                'success': False,
                'message': '没有找到推荐的论文'
            })
        
        # 创建Excel数据
        excel_data = []
        for i, rec in enumerate(recommendations, 1):
            paper = rec['paper']
            excel_data.append({
                'idx': i,
                'title': paper.get('title', ''),
                'URL': paper.get('href', paper.get('web', '')),
                "URL_trans": "https://hjfy.top/arxiv/{}".format(paper.get('number', '')) if paper.get('number', '') else '',
                'score': f"{rec['final_score']:.4f}",
                'similarity_score': f"{rec.get('tfidf_score', 0):.4f}",
                'keywords_score': f"{rec.get('keyword_score', 0):.4f}"
            })
        
        # 创建DataFrame
        df = pd.DataFrame(excel_data)
        
        # 创建Excel文件
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name='推荐论文')
            
            # 调整列宽
            worksheet = writer.sheets['推荐论文']
            for column in worksheet.columns:
                max_length = 0
                column_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
        
        output.seek(0)
        
        # 生成文件名
        filename = f"推荐论文_{username}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        logger.info(f"Excel生成成功 - 用户: {username}, 论文数: {len(recommendations)}")
        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename
        )
    
    except Exception as e:
        logger.error(f"生成Excel失败 - 用户: {username}, 错误: {str(e)}", exc_info=True)
        return jsonify({
            'success': False,
            'message': f'生成失败: {str(e)}'
        })

@app.route('/api/export_favorites', methods=['POST'])
@login_required
def export_favorites():
    """导出用户收藏的论文为Excel文件"""
    username = session.get('username')
    logger.info(f"导出收藏 - 用户: {username}")
    data = request.json
    
    selected_ratings = data.get('ratings', [])
    days_range = int(data.get('days_range', 30))
    
    # 验证参数
    if not selected_ratings:
        return jsonify({
            'success': False,
            'message': '请至少选择一个评分'
        }), 400
    
    if days_range < 1 or days_range > 365:
        return jsonify({
            'success': False,
            'message': '时间范围必须在1-365天之间'
        }), 400
    
    try:
        # 获取用户收藏信息
        user = users_collection.find_one({'username': username})
        if not user or not user.get('favorites'):
            return jsonify({
                'success': False,
                'message': '没有找到收藏的论文'
            }), 404
        
        # 计算日期范围
        end_date = datetime.now()
        start_date = end_date - timedelta(days=days_range)
        start_date_str = start_date.strftime('%Y-%m-%d')
        
        favorites = user.get('favorites', {})
        
        # 筛选符合条件的论文ID
        filtered_paper_ids = []
        for safe_id, rating in favorites.items():
            if rating in selected_ratings:
                paper_id = unsanitize_paper_id(safe_id)
                filtered_paper_ids.append(paper_id)
        
        if not filtered_paper_ids:
            return jsonify({
                'success': False,
                'message': '没有符合条件的论文'
            }), 404
        
        # 从数据库获取论文，并筛选日期
        papers = list(papers_collection.find({
            'number': {'$in': filtered_paper_ids},
            'date': {'$gte': start_date_str}
        }))
        
        if not papers:
            return jsonify({
                'success': False,
                'message': f'在最近{days_range}天内没有找到符合条件的论文'
            }), 404
        
        # 创建Excel数据
        excel_data = []
        for i, paper in enumerate(papers, 1):
            paper_id = paper.get('number', '')
            rating = favorites.get(sanitize_paper_id(paper_id), 0)
            
            # 处理作者信息
            authors = paper.get('authors', [])
            if isinstance(authors, list):
                authors_str = ', '.join(authors)
            else:
                authors_str = str(authors)
            
            excel_data.append({
                'idx': i,
                'title': paper.get('title', ''),
                'URL': paper.get('href', paper.get('web', '')),
                'date': paper.get('date', ''),
                'rating': rating,
                'arXiv ID': paper_id,
                
            })
        
        # 按评分降序排序
        excel_data.sort(key=lambda x: x['rating'], reverse=True)
        
        # 创建DataFrame
        df = pd.DataFrame(excel_data)
        
        # 创建Excel文件
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name='我的收藏')
            
            # 调整列宽
            worksheet = writer.sheets['我的收藏']
            for column in worksheet.columns:
                max_length = 0
                column_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
        
        output.seek(0)
        
        # 生成文件名
        filename = f"我的收藏_{username}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        logger.info(f"导出成功 - 用户: {username}, 论文数: {len(excel_data)}, 评分: {selected_ratings}, 天数: {days_range}")
        
        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename
        )
    
    except Exception as e:
        logger.error(f"导出收藏失败 - 用户: {username}, 错误: {str(e)}", exc_info=True)
        return jsonify({
            'success': False,
            'message': f'导出失败: {str(e)}'
        }), 500

# 添加请求日志中间件
@app.before_request
def log_request_info():
    """记录每个请求的基本信息"""
    if request.endpoint not in ['static']:  # 排除静态文件请求
        logger.debug(f"请求: {request.method} {request.path} - IP: {request.remote_addr}")

# 添加错误处理
@app.errorhandler(404)
def not_found_error(error):
    logger.warning(f"404错误 - 路径: {request.path}, IP: {request.remote_addr}")
    return render_template('404.html'), 404

@app.errorhandler(500)
def internal_error(error):
    logger.error(f"500错误 - 路径: {request.path}, 错误: {str(error)}", exc_info=True)
    return render_template('500.html'), 500

ADMIN_USERS = ['admin']

def check_user_limit():
    """检查并管理用户访问限制"""
    # 管理员账号直接放行
    username = session.get('username')
    if username in ADMIN_USERS:
        return True
    
    # 生成或获取用户唯一标识
    user_token = session.get('user_token')
    if not user_token:
        user_token = str(uuid.uuid4())
        session['user_token'] = user_token
    
    # 清理过期的用户
    current_time = datetime.now().timestamp()
    active_users = cache.get('active_users') or {}
    active_users = {k: v for k, v in active_users.items() 
                    if current_time - v < SESSION_TIMEOUT}
    
    # 检查当前用户是否已经在活跃列表中
    is_existing_user = user_token in active_users
    
    # 如果是新用户且已达上限，拒绝访问
    if not is_existing_user and len(active_users) >= MAX_CONCURRENT_USERS:
        logger.warning(f"用户访问被拒绝 - 已达到最大并发数: {MAX_CONCURRENT_USERS}")
        return False
    
    # 更新当前用户的活跃时间
    active_users[user_token] = current_time
    
    # 更新缓存
    cache.set('active_users', active_users, timeout=SESSION_TIMEOUT)
    return True

# 修改登录验证装饰器
def login_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            return redirect(url_for('login'))
        
        # 检查用户数量限制
        if not check_user_limit():
            return render_template('too_many_users.html'), 503
        
        return f(*args, **kwargs)
    return decorated_function

@app.route('/api/current_user')
def get_current_user():
    if 'username' in session:
        return jsonify({
            'success': True,
            'username': session['username']
        })
    return jsonify({'success': False}), 401

if __name__ == '__main__':
    logger.info("Flask应用启动 - 调试模式: False, 主机: 0.0.0.0, 端口: 5500")
    app.run(debug=False, host="0.0.0.0", port=5500)