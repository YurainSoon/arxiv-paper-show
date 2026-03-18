from yurain_utils import *
from tqdm import tqdm
import os
import re
import json
import requests
import pymongo
from pymongo import MongoClient
from vllm import LLM, SamplingParams
from transformers import AutoModelForCausalLM, AutoTokenizer
import ast

import socket
def is_local_mongo_running(host='localhost', port=27017, timeout=1):
    """检查本地 MongoDB 服务是否在运行"""
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False

if is_local_mongo_running():
    mongo_uri = 'mongodb://localhost:27017/'
    print("连接到本地 MongoDB")
else:
    mongo_uri = 'mongodb://localhost:27017/'
    print("连接到远程 MongoDB")

# 连接到MongoDB
client = MongoClient(mongo_uri)
db = client['arxiv_papers']  # 数据库名称
collection = db['papers']  # 集合名称
# 创建索引以确保论文编号的唯一性
collection.create_index('number', unique=True)

from datetime import datetime, timedelta
# sixty_days_ago = (datetime.now() - timedelta(days=60)).strftime("%Y-%m-%d")
# all_papers_list = list(
#     collection.find({
#         "date": {"$gte": sixty_days_ago}
#     })
# )
# all_papers_list = list(collection.find())
all_papers_list = list(collection.find({"keywords": {"$exists": False}}))
# all_papers_list = list(collection.find({"venue": {"$in": ["EMNLP-2025", "NeurIPS-2025"]}}))
print(len(all_papers_list))

model_name = '/root/data4/Qwen.Qwen3-30B-A3B-Instruct-2507'

tokenizer = AutoTokenizer.from_pretrained(model_name,trust_remote_code=True)
llm = LLM(
            model=model_name,
            tensor_parallel_size=4,
            dtype="bfloat16",
            max_model_len=8192,
            gpu_memory_utilization=0.7
        )
def process_input(input_text, tokenizer):
    messages = [
                {"role": "user", "content": input_text}
            ]
    text = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True,
    )
    return text
sampling_params = SamplingParams(temperature=0.7, seed=42, top_p=0.8, top_k=20, min_p=0.0, max_tokens=1024)

article_category = [
    # Core ML paradigms
    "adversarial-robustness",
    "active-learning",
    "bayesian-deep-learning",
    "causal-inference",
    "contrastive-learning",
    "deep-reinforcement-learning",
    "federated-learning",
    "generative-models",
    "probabilistic-programming",
    "quantum-machine-learning",
    "transfer-learning",
    "weak-supervision",

    # Representation & learning
    "representation-learning",
    "embedding-methods",
    "metric-learning",
    "ensemble-methods",
    "evolutionary-algorithms",
    "optimization-methods",
    "online-learning",

    # Graph / geometric
    "graph-neural-networks",
    "geometric-deep-learning",

    # Vision
    "computer-vision-security",
    "object-detection",
    "semantic-segmentation",
    "facial-recognition",
    "video-understanding",
    "visual-qa",
    "visual-reasoning",
    "vision-language-models",

    # Speech & audio
    "speech-recognition",
    "speech-synthesis",
    "voice-conversion",

    # NLP / IE
    "conversational-ai",
    "information-extraction",

    # Multi-modal / agents
    "multi-modal-learning",
    "multi-agent-learning",
    "agent-based-systems",
    "agents",
    "agentic-frameworks",
    "tool-use",

    # Robotics
    "robotic-control",
    "robotics-perception",
    "imitation-learning",

    # Systems & efficiency (仍然 abstract 可见)
    "distributed-learning",
    "edge-computing",
    "energy-efficient-ml",
    "hardware-aware-algorithms",
    "lightweight-models",

    # Privacy & security (主题非常明确)
    "differential-privacy",
    "privacy-preserving-ml",
    "malware-analysis",
    "network-security",
    "cybersecurity",
    "ai-for-cybersecurity",

    # Application domains
    "ai-for-health",
    "ai-for-genomics",
    "industrial-automation",
    "recommender-systems",
    "time-series-analysis"
]
extract_keywords_prompt = """You are an expert AI researcher specializing in machine learning, deep learning, and artificial intelligence taxonomy.  
Your task is to categorize a research paper into the most relevant AI research topics from the provided list of categories.

---

### Categories
{article_category}

---

### Paper Information
Title: {title}  
Abstract: {abstract}

---

### Instructions
1. Select **2 to 8** categories from the list that best describe the main research themes of this paper.  
2. Focus on the *technical contributions* rather than the application domain when choosing categories.  
3. Return your answer **only** as a PYTHON list of category names.  
4. Do not include any explanations or extra text.

---

### Output Example

```Python
["self-supervised-learning", "privacy-preserving-ml", "visual-reasoning"]
```
"""
# 批次大小，可以根据你的 LLM 负载调整
BATCH_SIZE = 3000

error_list = []

# 把列表切分成批次的小函数
def chunk_list(data, size):
    for i in range(0, len(data), size):
        yield data[i:i + size]
# 分批处理
for batch_idx, batch in enumerate(chunk_list(all_papers_list, BATCH_SIZE)):
    print(f"正在处理第 {batch_idx + 1} 批，共 {len(batch)} 篇论文...")
    input_text_list = []
    for paper in batch:
        input_text = process_input(extract_keywords_prompt.format(
            article_category=",\n".join(article_category),
            title=paper['title'],
            abstract=paper['summary']
        ), tokenizer)
        input_text_list.append(input_text)
    # print(input_text_list[0])
    # 批量生成
    try:
        response_list = llm.generate(input_text_list, sampling_params)
    except Exception as e:
        print(f"❌ 第 {batch_idx + 1} 批生成失败：{e}")
        for paper in batch:
            error_list.append(paper["_id"])
        continue

    # 更新数据库
    for response, paper in zip(response_list, batch):
        try:
            keywords = ast.literal_eval(response.outputs[0].text.strip("```Python").strip())
            collection.update_one(
                {"_id": paper["_id"]},
                {"$set": {"keywords": keywords}}
            )
        except Exception as e:
            print(f"⚠️ 解析或更新失败（_id={paper['_id']}）：{e}")
            collection.update_one(
                {"_id": paper["_id"]},
                {"$set": {"keywords": []}}
            )
            error_list.append(paper["_id"])

print("✅ 全部处理完成！")
print(f"❌ 出错的文档数量：{len(error_list)}")
