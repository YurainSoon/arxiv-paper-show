# arXiv Paper Show

一个 arXiv 论文发现与浏览系统，集成了 LLM 驱动的论文摘要分析和全文翻译功能。

## 功能特性

- **论文浏览与搜索**：按日期、会议、关键词浏览 arXiv 论文
- **个性化推荐**：基于 TF-IDF 和关键词权重的论文推荐系统
- **收藏与评分**：支持论文收藏、评分和导出
- **LLM 论文摘要**：使用大语言模型自动分析论文，生成结构化摘要（支持 vLLM 本地部署或 OpenAI 兼容 API）
- **LLM 论文翻译**：基于 LaTeX 源码的学术论文全文翻译管道
- **会议论文抓取**：从 [papers.cool](https://papers.cool) 抓取顶会论文数据

## 支持的会议

AAAI, ACL, COLM, EMNLP, ICLR, ICML, IJCAI, NeurIPS

## 系统架构

```
┌─────────────────────────────────────────┐
│           Flask Web 应用 (app.py)        │
│  论文浏览 · 搜索 · 收藏 · 推荐 · 导出    │
└────────────────┬────────────────────────┘
                 │
         ┌───────┴───────┐
         │   MongoDB     │
         │ (arxiv_papers)│
         └───────┬───────┘
                 │
    ┌────────────┼────────────┐
    │            │            │
┌───┴───┐  ┌────┴────┐  ┌───┴────┐
│ 论文   │  │ LLM     │  │ LLM    │
│ 抓取   │  │ 摘要分析 │  │ 翻译   │
└───────┘  └─────────┘  └────────┘
```

## 环境要求

- Python 3.9+
- MongoDB
- （可选）vLLM + GPU，用于本地 LLM 推理
- （可选）Pandoc，用于论文翻译管道

## 安装

```bash
git clone https://github.com/<your-username>/arxiv-paper-show.git
cd arxiv-paper-show
pip install -r requirements.txt
```

## 配置

### Web 应用

Web 应用默认连接本地 MongoDB (`localhost:27017`)，数据库名 `arxiv_papers`。

可通过环境变量设置 Flask 密钥：

```bash
export FLASK_SECRET_KEY="your-secret-key"
```

### LLM 论文摘要

```bash
cd llm_code/paper_summary
cp config.yaml.example config.yaml
# 编辑 config.yaml，配置 LLM API 地址和 MongoDB 连接
```

### LLM 论文翻译

```bash
cd llm_code/paper_translation
cp config.yaml.example config.yaml
# 编辑 config.yaml，填入你的 API Key
```

## 使用方法

### 启动 Web 应用

```bash
python app.py
```

访问 `http://localhost:5000`。

### 抓取 arXiv 每日论文

```bash
python llm_code/cool_paper.py
```

### 抓取顶会论文

```bash
python llm_code/cool_paper_venue.py
```

### 提取论文关键词

```bash
python llm_code/extract_keywords.py
```

### 批量论文摘要分析

```bash
cd llm_code/paper_summary
python batch_main.py
```

详见 [llm_code/paper_summary/README.md](llm_code/paper_summary/README.md)。

### 论文翻译

```bash
cd llm_code/paper_translation
python -m tools.translate <arxiv_id>
```

详见 [llm_code/paper_translation/README.md](llm_code/paper_translation/README.md)。

## 项目结构

```
arxiv-paper-show/
├── app.py                    # Flask Web 应用主程序
├── recommender.py            # 论文推荐系统
├── user_manager.py           # 用户管理
├── logger_config.py          # 日志配置
├── requirements.txt          # Python 依赖
├── favicon.ico
├── static/                   # 前端静态资源
│   ├── style.css
│   ├── script.js
│   └── ...
├── templates/                # Jinja2 模板
│   ├── index.html            # 论文列表主页
│   ├── paper_detail.html     # 论文详情页
│   ├── favorites.html        # 收藏页面
│   ├── recommendations.html  # 推荐页面
│   └── ...
└── llm_code/                 # LLM 管道
    ├── cool_paper.py         # arXiv 每日论文抓取
    ├── cool_paper_venue.py   # 顶会论文抓取
    ├── extract_keywords.py   # 关键词提取
    ├── paper_summary/        # LLM 论文摘要分析
    │   ├── batch_main.py     # 批量分析入口
    │   ├── analyzer.py       # 论文分析器
    │   ├── llm_client.py     # LLM 调用客户端
    │   ├── db_client.py      # 数据库客户端
    │   └── ...
    └── paper_translation/    # LLM 论文翻译管道
        ├── tools/            # 翻译工具
        ├── examples/         # 示例
        └── ...
```

## License

MIT
