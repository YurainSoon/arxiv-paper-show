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


def scrapy_papers(conference, year):
    base_url = "https://papers.cool/venue"
    all_papers = [] 
    url = f"{base_url}/{conference}.{year}?show=15000"
    print(f"Fetching: {url}")

    try:
        response = requests.get(url)
        response.raise_for_status()
    except Exception as e:
        print(f"❌ Failed to fetch {url}: {e}")
        return all_papers

    soup = BeautifulSoup(response.text, 'html.parser')
    paper_divs = soup.find_all('div', class_='panel paper')

    for paper_div in paper_divs:
        paper_id = paper_div.get('id')
        keywords = paper_div.get('keywords', '')

        # title 和 href
        title_tag = paper_div.find('a', class_='title-link')
        title = title_tag.text.strip() if title_tag else ''
        href = title_tag.get('href') if title_tag else ''

        # pdf_url
        # pdf_tag = paper_div.find('a', class_='title-pdf')
        # pdf_url = pdf_tag.get('data') if pdf_tag else ''

        # summary
        summary_tag = paper_div.find('p', class_='summary')
        summary = summary_tag.text.strip() if summary_tag else ''

        # authors
        authors_tag = paper_div.find('p', class_='metainfo authors notranslate')
        authors = [a.text.strip() for a in authors_tag.find_all('a', class_='author')] if authors_tag else []

        # subject -> venue 和 group
        venue, group = '', ''
        subject_tag = paper_div.find('p', class_='metainfo subjects')
        if subject_tag:
            subject_link = subject_tag.find('a')
            if subject_link:
                subject_text = subject_link.text.strip()  # e.g. "ACL.2025 - Long Papers"
                if " - " in subject_text:
                    venue, group = subject_text.split(" - ", 1)
                else:
                    venue = subject_text

        paper_data = {
            'title': title,
            'href': href,
            # 'pdf_url': pdf_url,
            # 'keywords': keywords,
            'number': paper_id,
            'summary': summary,
            'authors': authors,
            'venue': venue.replace(f".", "-"),
            'group': group,
            'favorite': False,
            'rating': 0,
        }
        all_papers.append(paper_data)

    return all_papers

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

def process_extract_keywords_result(extract_keywords_result):
    extract_keywords_result = extract_keywords_result.strip("keywords:").strip()
    try:
        keywords_list = ast.literal_eval(extract_keywords_result)
        # print(keywords_list)
        return keywords_list
    except Exception as e:
        try:
            keywords_list = ast.literal_eval("["+ extract_content_square_brackets_nested(extract_keywords_result)[0] + "]")
            return keywords_list
        except (IndexError, KeyError, AttributeError, ValueError) as e:
            print(extract_keywords_result)
            print(f"extract keywords failed: {str(e)}")
            # print(extract_keywords_result)
            return []


def process_input(input_text, tokenizer):
    messages = [
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": input_text}
            ]

    text = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True,
        # enable_thinking=False # Switches between thinking and non-thinking modes. Default is True.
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
            # print(f"process article {article['number']} failed: {str(e)}")
            
            if retry_count >= max_retries:
                print(f"article {article['number']} reach max retries, skip processing")
                return {'success': False}   
                
            # 重新生成 prompt 并请求 vllm
            try:
                print(f"Oh, something went wrong. Re-request vllm... {retry_count}/{max_retries}")
                extract_keywords_prompt_text = extract_keywords_prompt.format(article['title'], article['summary'])
                translate_prompt_text = translation_prompt.format(translation_map, article['title'], article['summary'])
                
                extract_keywords_result = ray_vllm_inference([process_input(extract_keywords_prompt_text, tokenizer)], workers)[0]
                translate_result = ray_vllm_inference([process_input(translate_prompt_text, tokenizer)], workers)[0]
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
                print(f"re-request vllm failed: {str(e)}")
                continue
    
    return {'success': False}

def main():
    model_name = "/root/data1/projects/LLaMA-Factory-main/output/arxiv_papers"
    error_number_paper = 0
    device = "cuda"
    tokenizer = AutoTokenizer.from_pretrained(model_name)

    sampling_params = SamplingParams(temperature=0.7, seed=42, top_p=0.8, top_k=20, min_p=0.0, max_tokens=4096)

    @ray.remote(num_gpus=1)
    class LLMWorker:
        def __init__(self, model_name):
            self.llm = LLM(
                model=model_name,
                tensor_parallel_size=1,
                dtype="bfloat16",
                max_model_len=4096,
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
    date_list = generate_date_strings(700)
    # conferences = ['AAAI', 'ACL', 'COLM', 'EMNLP', 'ICLR', 'ICML', 'IJCAI', 'NeurIPS']
    # years = [2023, 2024, 2025]
    conferences = ['ICLR']
    years = [2026]
    for conf in conferences:
        for year in years:
            day_artical_list = scrapy_papers(conf, year)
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
                        article['trans_title'] = result['trans_title']
                        article['trans_abstract'] = result['trans_abstract']
                        try:
                            collection.insert_one(article)
                        except Exception as e:
                            print(f"insert {article['number']} to database failed: {str(e)}")
                    else:
                        print(f"article {article['number']} process failed, skip storage")
            time.sleep(15)  # 避免过于频繁的请求

    ray.shutdown()
    print("all is done!")
    # print_date_range(collection, date_field='date')


if __name__ == "__main__":
    main()
