from yurain_utils import *
import csv
from datetime import datetime, timedelta
import time
import random
from tqdm import tqdm
import os
import re
import json
import requests
from bs4 import BeautifulSoup
import pymongo
from pymongo import MongoClient
from pymongo.collection import Collection
from collections import Counter
import pandas as pd
from vllm import LLM, SamplingParams
import ray
from transformers import AutoModelForCausalLM, AutoTokenizer
import torch
import ast

import socket

def is_local_mongo_running(host='localhost', port=27017, timeout=1):
    """检查本地 MongoDB 服务是否在运行"""
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False

def print_date_range(collection: Collection, date_field='date'):
    """打印 MongoDB 中 date 字段的最早和最晚日期，以及它们之间的天数差"""
    # 找到最早的 date
    earliest_doc = collection.find_one(
        {date_field: {"$exists": True}},
        sort=[(date_field, 1)]
    )

    # 找到最晚的 date
    latest_doc = collection.find_one(
        {date_field: {"$exists": True}},
        sort=[(date_field, -1)]
    )

    if not earliest_doc or not latest_doc:
        print("集合中找不到有效的日期字段。")
        return

    # 提取日期
    earliest_date = earliest_doc[date_field]
    latest_date = latest_doc[date_field]

    # 如果字段是字符串，转为 datetime 类型
    if isinstance(earliest_date, str):
        earliest_date = datetime.fromisoformat(earliest_date)
    if isinstance(latest_date, str):
        latest_date = datetime.fromisoformat(latest_date)

    # 计算时间差
    delta_days = (latest_date - earliest_date).days

    print(f"数据库中包含从 {earliest_date.date()} 到 {latest_date.date()} 的数据，共 {delta_days} 天。")

translation_map = {
    "Token": "Token",
    "LLM": "大语言模型",
    "Embedding": "嵌入",
    "Pre-training": "预训练",
    "Fine-tuning": "微调",
    "Transformer": "Transformer",
    "Attention Mechanism": "注意力机制",
    "Decoder": "解码器",
    "Encoder": "编码器",
    "Zero-shot": "零样本",
    "Transformer-based": "基于Transformer的",
    "Tokenization": "分词",
    "Masking": "掩蔽",
    "Overfitting": "过拟合",
    "Transfer Learning": "迁移学习"
}

translation_prompt = '''A reference table for some special vocabulary: {}
Please translate the following paper's title and abstract into Chinese:
'title: {}\nabstract: {}',
Only output the translated result. The translated title and abstract need to be placed within <title></title> and <summary></summary> tags, i.e., <title>translated title</title><summary>translated abstract</summary>'''


def get_gpu_count():
    """获取当前可用的 GPU 数量"""
    try:
        import torch
        if torch.cuda.is_available():
            return torch.cuda.device_count()
        return 0
    except ImportError:
        return 0

def split_list_by_gpu(data_list):
    """根据 GPU 数量对列表进行切分
    
    Args:
        data_list: 需要切分的列表
        
    Returns:
        list: 切分后的列表的列表，每个子列表对应一个 GPU 的数据
    """
    gpu_count = get_gpu_count()
    if gpu_count == 0:
        return [data_list]  # 如果没有 GPU，返回原始列表
        
    # 计算每个 GPU 应该处理的数据量
    chunk_size = (len(data_list) + gpu_count - 1) // gpu_count  # 向上取整
    
    # 切分列表
    split_data = []
    for i in range(0, len(data_list), chunk_size):
        split_data.append(data_list[i:i + chunk_size])
    
    return split_data


def extract_content_square_brackets_nested(content):
    """
    从字符串中提取嵌套的 [] 内容。
    返回一个 Python 列表，包含所有提取到的内容。
    """
    stack = []
    results = []
    start_indices = []
    
    for i, char in enumerate(content):
        if char == '[':
            stack.append(char)
            start_indices.append(i)
        elif char == ']':
            if stack and stack[-1] == '[':
                stack.pop()
                start_index = start_indices.pop()
                if not stack:
                    # 外层 [] 闭合，提取内容
                    results.append(content[start_index + 1: i])
    return results


def scrapy_cool_paper(date=None):
    if date:
        url = f'https://papers.cool/arxiv/cs.CL?date={date}&show=1000'
    else:
        url = 'https://papers.cool/arxiv/cs.CL?show=1000'
    
    try:
        response = requests.get(url)
        response.raise_for_status()  # 如果请求失败，抛出异常
        
        soup = BeautifulSoup(response.text, 'html.parser')
        paper_divs = soup.find_all('div', class_='panel paper')

        all_papers = []
        for paper_div in paper_divs:
            paper_id = paper_div.get('id')
            # keywords = paper_div.get('keywords', '').split(",")

            # title 和 href
            title_tag = paper_div.find('a', class_='title-link')
            title = title_tag.text.strip() if title_tag else ''
            # href = title_tag.get('href') if title_tag else ''

            # pdf_url
            # pdf_tag = paper_div.find('a', class_='title-pdf')
            # pdf_url = pdf_tag.get('data') if pdf_tag else ''

            # summary
            summary_tag = paper_div.find('p', class_='summary')
            summary = summary_tag.text.strip() if summary_tag else ''

            # authors
            authors_tag = paper_div.find('p', class_='metainfo authors notranslate')
            authors = [a.text.strip() for a in authors_tag.find_all('a', class_='author')] if authors_tag else []

            paper_data = {
                'title': title,
                # 'keywords': keywords,
                'number': paper_id,
                'summary': summary,
                'authors': authors,
                'favorite': False,
                'rating': 0,
                "date": date
            }
            all_papers.append(paper_data)
        return {
            "results": True if all_papers else False,
            "all_papers": all_papers
        }
    except Exception as e:
        return {
            "results": False,
            "all_papers": []
        }


def generate_date_strings(num_days, before_days=0):
    date_list = []
    today = datetime.now()-timedelta(days=before_days)
    for i in range(num_days):
        date = today - timedelta(days=i)
        date_str = date.strftime('%Y%m%d')
        date_gang = datetime.strptime(date_str, '%Y%m%d').strftime('%Y-%m-%d')
        date_list.append(date_gang)
    return date_list


def process_translate_result(translation):
    try:
        # 尝试第一种标准解析方式
        trans_title = translation.split("<summary>")[0].split('<title>')[1].split('</title>')[0]
        trans_abstract = translation.split('<summary>')[1].split('</summary>')[0]
    except (IndexError, AttributeError):
        # 如果第一种方式失败，尝试第二种可能的格式
        parts = translation.split('<title>')[1].split('<summary>')
        if len(parts) >= 2:
            trans_title = parts[0]
            trans_abstract = parts[1].split('</summary>')[0]
        else:
            raise ValueError("cannot parse translate result")
    return trans_title, trans_abstract


def process_input(input_text, tokenizer):
    messages = [
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": input_text}
            ]

    text = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True,
    )
    return text


def ray_vllm_inference(prompt_list, workers):
    outputs = []
    for i, prompt in enumerate(prompt_list):
        worker = workers[i % len(workers)]
        outputs.append((i, worker.generate.remote(prompt)))
    raw_results = [ (i, ray.get(output)) for i, output in outputs ]
    raw_results.sort(key=lambda x: x[0])
    return [item.outputs[0].text for _, sublist in raw_results for item in sublist]


def process_article_with_retry_wo_keywords(article, translate_result, max_retries=5, tokenizer=None, workers=None):
    retry_count = 0
    while retry_count < max_retries:
        try:
            trans_title, trans_abstract = process_translate_result(translate_result)
            # print(trans_title, trans_abstract, keywords_list)
            if not trans_title or not trans_abstract:
                raise ValueError("处理结果不完整")
                
            return {
                'success': True,
                'trans_title': trans_title,
                'trans_abstract': trans_abstract,
            }
            
        except Exception as e:
            retry_count += 1
            
            if retry_count >= max_retries:
                print(f"article {article['number']} reach max retries, skip processing")
                return {'success': False}   
                
            # 重新生成 prompt 并请求 vllm
            try:
                print(f"Oh, something went wrong. Re-request vllm... {retry_count}/{max_retries}")
                translate_prompt_text = translation_prompt.format(translation_map, article['title'], article['summary'])
                translate_result = ray_vllm_inference([process_input(translate_prompt_text, tokenizer)], workers)[0]
                trans_title, trans_abstract = process_translate_result(translate_result)
                if not trans_title or not trans_abstract:
                    raise ValueError("处理结果不完整")
                return {
                    'success': True,
                    'trans_title': trans_title,
                    'trans_abstract': trans_abstract,
                }
            except Exception as e:
                print(f"re-request vllm failed: {str(e)}")
                continue
    
    return {'success': False}

def main():
    model_name = "/root/data1/projects/LLaMA-Factory-main/output/arxiv_papers"
    total_number_paper = 0
    error_number_paper = 0
    device = "cuda"
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    error_date_list = []
    sampling_params = SamplingParams(temperature=0.7, seed=42, top_p=0.8, top_k=20, min_p=0.0, max_tokens=2048)

    @ray.remote(num_gpus=1)
    class LLMWorker:
        def __init__(self, model_name):
            self.llm = LLM(
                model=model_name,
                tensor_parallel_size=1,
                dtype="bfloat16",
                max_model_len=2048,
                gpu_memory_utilization=0.70,
            )

        def generate(self, prompt):
            return self.llm.generate(prompt, sampling_params)

    ray.init()
    workers = [LLMWorker.remote(model_name) for _ in range(get_gpu_count())]

    print("model is ready!")

    # 连接到MongoDB
    # 根据本地 MongoDB 是否在运行来选择连接地址
    if is_local_mongo_running():
        mongo_uri = 'mongodb://localhost:27017/'
        print("连接到本地 MongoDB")
    else:
        mongo_uri = 'mongodb://localhost:27017/'
        print("连接到远程 MongoDB")
    client = MongoClient(mongo_uri)
    db = client['arxiv_papers']  # 数据库名称
    collection = db['papers']  # 集合名称
    # 创建索引以确保论文编号的唯一性
    collection.create_index('number', unique=True)

    print("mongodb is ready!")
    date_list = generate_date_strings(7, before_days=0)

    for date in date_list:
        # 获取到当天的论文
        scrapy_results = scrapy_cool_paper(date)
        if scrapy_results["results"]:
            day_artical_list = scrapy_results["all_papers"]
        else:
            print(f"date {date} has no paper, skip")
            error_date_list.append(date)
            continue
        # 从mongodb 中获取当天的数据，判断这两个 list 的长度是否相同，如果相同说明今天爬过了，直接跳过
        day_artical_list_mongodb = collection.find({"date": date})
        if len(day_artical_list) == len(list(day_artical_list_mongodb)):
            print(f"Today is done!")
            continue
        total_number_paper += len(day_artical_list)
        print(f"the number of papers to be processed: {len(day_artical_list)}")
        if day_artical_list:
            # 分割论文，构造翻译和提取关键词的 prompt
            translate_prompt_list = [process_input(translation_prompt.format(translation_map, article['title'], article['summary']), tokenizer) for article in day_artical_list]
            # 将分割后的论文列表发送给GPU进行处理
            translate_prompt_list_split = split_list_by_gpu(translate_prompt_list)
            translate_results = ray_vllm_inference(translate_prompt_list_split, workers)
            for article, translate_result in zip(day_artical_list, translate_results):
                # 先检查文章是否已存在
                existing_article = collection.find_one({'number': article['number']})
                if existing_article:
                    continue
                # 处理文章数据
                result = process_article_with_retry_wo_keywords(article, translate_result, max_retries=10, tokenizer=tokenizer, workers=workers)
                if result['success']:
                    # article['keywords'] = result['keywords_list']
                    article['trans_title'] = result['trans_title']
                    article['trans_abstract'] = result['trans_abstract']
                    article['href'] = f"https://arxiv.org/abs/{article['number']}"
                    try:
                        collection.insert_one(article)
                    except Exception as e:
                        print(f"insert {article['number']} to database failed: {str(e)}")
                else:
                    print(f"article {article['number']} process failed, skip storage")
        time.sleep(30)

    ray.shutdown()
    print("all is done!")
    print_date_range(collection, date_field='date')
    # save_json("/root/data1/projects/article/results/scrapy_error_date_list.json", error_date_list)


if __name__ == "__main__":
    main()
