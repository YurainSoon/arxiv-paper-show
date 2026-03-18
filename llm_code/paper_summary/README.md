# Paper Summary - 论文智能分析工具

基于 LLM 的论文四步深度分析系统。支持单篇分析和从 MongoDB 批量处理。

## 功能概述

1. **自动下载** - 根据 arXiv ID 下载论文 LaTeX 源码包
2. **结构解析** - 展平 LaTeX 宏，提取标题、作者、单位、摘要、章节结构
3. **四步分析** - 使用 LLM 进行价值判断、逻辑拆解、方法洞察、实验分析
4. **报告生成** - 输出分析报告（单篇输出 Markdown，批量存储到 MongoDB）
5. **批量处理** - 从 MongoDB 获取论文，利用 vLLM 批处理能力高效分析

## 项目结构

```
paper_summary/
├── config.yaml          # 配置文件（LLM、MongoDB、批量处理等）
├── main.py              # 单篇分析入口
├── batch_main.py        # 批量分析入口 ⭐
├── downloader.py        # arXiv 论文下载器
├── tex_parser.py        # LaTeX 解析器（展平、结构提取）
├── llm_client.py        # LLM API 客户端（支持 Thinking 模型）
├── llm_batch_client.py  # 批量 LLM 客户端（利用 vLLM 批处理）⭐
├── db_client.py         # MongoDB 数据库客户端 ⭐
├── batch_analyzer.py    # 批量分析核心流程 ⭐
├── prompts.py           # 四步分析的 Prompt 模板
├── analyzer.py          # 单篇分析核心流程
├── requirements.txt     # 依赖列表
└── workspace/           # 工作目录（下载和分析结果）
```

## 安装

```bash
cd /root/data1/projects/articles/paper_summary
pip install -r requirements.txt
```

依赖：`requests`, `openai`, `pyyaml`, `pymongo`

## 使用方法

### 单篇分析

```bash
# 分析单篇论文
python main.py 2602.04391

# 指定配置文件
python main.py 2602.04391 --config custom_config.yaml

# 关闭调试输出
python main.py 2602.04391 --no-debug
```

分析完成后，报告保存在 `workspace/{arxiv_id}/report.md`

### 批量分析（从 MongoDB）

```bash
# 处理最近一周的论文（默认）
python batch_main.py

# 处理最近 N 天的论文
python batch_main.py --days 14

# 指定结束日期
python batch_main.py --days 7 --end-date 2026-02-10

# 强制重新分析已分析的论文
python batch_main.py --force

# 不跳过低价值论文（对所有论文进行深度分析）
python batch_main.py --no-skip-low-value

# 设置最低价值分数阈值（默认 5）
python batch_main.py --min-score 6

# 干运行模式（只显示将要处理的论文，不实际执行）
python batch_main.py --dry-run

# 限制处理数量（调试用）
python batch_main.py --limit 50

# 不清理临时文件（调试用）
python batch_main.py --no-cleanup
```

### 批量处理流程

1. **连接 MongoDB** - 自动检测本地/远程数据库
2. **获取论文** - 按日期范围获取待分析论文
3. **分批处理** - 每批 200 篇（可配置）
   - 并发下载论文源码
   - 解析 LaTeX 结构
   - 批量价值判断（Step 1）
   - 筛选高价值论文
   - 批量深度分析（Step 2/3/4）
   - 清理临时文件
4. **存储结果** - 将分析结果写入 MongoDB 的 `paper_analysis` 字段

### 存储到 MongoDB 的字段

```python
paper_analysis: {
    "affiliations": ["University A", "Company B"],  # 作者单位
    "value_score": 8,                               # 价值判断得分 (1-10)
    "value_suggestion": "Essential",                # 阅读建议
    "value_analysis": "...",                        # 价值分析文本
    "intro_logic": "...",                           # Introduction 逻辑拆解
    "method_insight": "...",                        # 方法洞察
    "experiment_insight": "...",                    # 实验分析
    "analyzed_at": "2026-02-10T10:30:00"           # 分析时间
}
```

## 配置说明

编辑 `config.yaml`：

```yaml
# LLM 配置
llm:
  base_url: "http://localhost:8000/v1/"
  model: "Qwen.Qwen3-30B-A3B-Thinking-2507"
  api_key: "internal-dev-key"
  max_tokens: 10240
  temperature: 0.7
  max_concurrent: 32  # 批量处理时的最大并发数（HTTP 模式）
  
  # 运行模式选择
  # - "http": 使用 OpenAI 兼容 API（通过并发请求实现批处理）
  # - "native": 使用 vLLM Python API 直接批量推理（更高效）
  mode: "http"
  
  # Native 模式配置（仅当 mode="native" 时生效）
  model_path: null         # 模型路径（null 时使用 model 字段）
  tensor_parallel_size: 1  # 张量并行数（使用多少张 GPU）
  gpu_memory_utilization: 0.9  # GPU 内存利用率

# 下载配置
download:
  max_retries: 3
  download_timeout: 120

# 工作目录
pipeline:
  workspace_dir: "workspace"

# MongoDB 配置
mongodb:
  local_uri: "mongodb://localhost:27017/"
  remote_uri: "mongodb://localhost:27017/"
  db_name: "arxiv_papers"
  papers_collection: "papers"

# 批量处理配置
batch:
  batch_size: 200          # 每批处理的论文数量
  download_workers: 8      # 下载并发数
  skip_low_value: true     # 是否跳过低价值论文的深度分析
  min_score: 5             # 深度分析的最低价值分数阈值
  cleanup_after_batch: true  # 是否在每批处理后清理临时文件
  default_days: 7          # 默认查询的天数
```

### LLM 模式说明

#### HTTP 模式（默认）
- 使用 OpenAI 兼容 API 与远程 vLLM 服务通信
- 通过线程池并发发送请求实现批处理
- 适合场景：vLLM 服务部署在远程服务器

#### Native 模式
- 直接使用 vLLM Python API 进行本地推理
- 一次性输入 `List[str]` 批量推理，更高效利用 GPU
- 适合场景：本地有 GPU 和模型权重，需要最大化吞吐量
- 依赖：需要安装 `vllm` 包 (`pip install vllm`)

```yaml
# Native 模式配置示例
llm:
  mode: "native"
  model_path: "/path/to/Qwen2.5-7B-Instruct"
  tensor_parallel_size: 2  # 使用 2 张 GPU
  gpu_memory_utilization: 0.9
```

## 四步分析流程

### Step 1: 价值判断

基于 Title + Introduction，判断论文是否值得精读。

- **输出**: 1-10 评分 + 阅读建议 (Essential / Optional / Skip)
- **逻辑**: 阅读建议为 Skip 时，跳过后续分析

### Step 2: Introduction 逻辑拆解

解构论文 Introduction 的论证逻辑。

- **输出**: 多层次逻辑结构（论证阶段 → 具体动作 → 隐藏意图）
- **关注**: 现有技术局限性 vs 本文创新点的矛盾

### Step 3: 方法洞察

挖掘论文的核心技术增量。

- **章节识别**: 规则匹配 + LLM fallback（识别 Method/Approach/Model 等）
- **输出**: 核心方法、可学习技术点、避坑指南、阅读性价比

### Step 4: 实验分析

提取实验部分的深度洞察。

- **章节识别**: 规则匹配 + LLM fallback（识别 Experiments/Evaluation/Results 等）
- **输出**: 关键洞察、可复刻实验设计、逻辑一致性审查

## 核心模块说明

### tex_parser.py

LaTeX 文档解析器，功能包括：

- `_flatten_tex()`: 递归展开 `\input`, `\include`
- `_extract_title()`, `_extract_authors()`: 取最后一次匹配，避免模板干扰
- `_extract_affiliations()`: 规则提取单位（支持 `\affiliation`, `\institute` 等）
- `_clean_latex()`, `_clean_affiliation()`: 清理 LaTeX 命令、上标、邮箱等

### llm_client.py

LLM API 客户端，特性：

- 支持 OpenAI 兼容接口
- **Thinking 模型支持**: 自动剥离 `</think>` 标记前的思考内容
- 请求重试和超时处理

关键函数：
```python
def strip_thinking_content(text: str) -> Tuple[str, Optional[str]]:
    """剥离 thinking 模型的思考内容，返回 (实际回复, 思考内容)"""
```

### llm_batch_client.py

批量 LLM 客户端，支持两种运行模式：

- **HTTP 模式**: 通过线程池并发发送 OpenAI API 请求
- **Native 模式**: 使用 vLLM Python API，一次性输入 `List[str]` 批量推理

关键类：
```python
class BatchLLMClient:
    def batch_chat(self, prompts: List[str], ...) -> BatchLLMResponse:
        """批量发送聊天请求，根据 mode 自动选择实现"""
```

Native 模式效率更高，因为 vLLM 可以在一次前向传播中处理所有请求，充分利用 GPU 批处理能力。

### analyzer.py

分析核心流程，关键类：

- `PaperAnalyzer`: 主分析器
- `AnalysisResult`: 完整分析结果
- `ValueJudgmentResult`, `IntroLogicResult`, `MethodInsightResult`, `ExperimentInsightResult`: 各步骤结果

章节识别策略：
```python
METHOD_KEYWORDS = ["method", "approach", "model", "framework", ...]
EXPERIMENT_KEYWORDS = ["experiment", "evaluation", "result", "ablation", ...]
```

### prompts.py

Prompt 模板管理，导出函数：

- `format_value_judgment_prompt(title, introduction)`
- `format_intro_logic_prompt(title, introduction)`
- `format_method_insight_prompt(title, intro_summary, methodology)`
- `format_experiment_insight_prompt(title, experiments)`
- `format_identify_method_sections_prompt(section_list)`
- `format_identify_experiment_sections_prompt(section_list)`
- `format_extract_affiliations_prompt(snippet)`

## 扩展指南

### 添加新的分析步骤

1. 在 `prompts.py` 添加新的 prompt 模板函数
2. 在 `analyzer.py` 添加对应的 Result dataclass
3. 在 `AnalysisResult` 中添加新字段
4. 在 `PaperAnalyzer.analyze()` 中添加步骤逻辑
5. 在 `format_analysis_report()` 中添加报告输出

### 修改章节识别规则

编辑 `analyzer.py` 中的关键词列表：

```python
METHOD_KEYWORDS = [...]          # 方法部分关键词
EXPERIMENT_KEYWORDS = [...]      # 实验部分关键词
EXCLUDE_KEYWORDS = [...]         # 方法部分排除词
EXPERIMENT_EXCLUDE_KEYWORDS = [...] # 实验部分排除词
```

### 更换 LLM 模型

1. 修改 `config.yaml` 中的 `llm.model` 和 `llm.base_url`
2. 如果新模型不是 Thinking 模型，在 `llm_client.py` 中设置：
   ```python
   THINKING_TOKEN_SEPARATOR = None  # 禁用思考内容剥离
   ```

### 优化作者/单位提取

编辑 `tex_parser.py`：

- `RE_AFFILIATION_PATTERNS`: 添加新的单位匹配模式
- `_clean_affiliation()`: 添加新的清理规则

## 输出示例

```markdown
# 论文分析报告

**arXiv ID:** 2602.04391
**Title:** Example Paper Title
**Authors:** Author1, Author2, Author3
**Affiliations:** University A; Company B

## 一、论文价值判断
**评分:** 8/10
**阅读建议:** Essential

## 二、Introduction 逻辑拆解
- [Establish Territory] ...
  - [具体动作] ...
    - [隐藏意图] ...

## 三、方法洞察
*分析章节: Method, Our Approach*
**核心方法:** ...

## 四、实验分析
*分析章节: Experiments, Ablation Study*
**关键洞察:** ...

---
### 分析统计
- 总 Token 消耗: 12345
- 总耗时: 45.67s
```

## 注意事项

1. **网络要求**: 需要能访问 arXiv 下载源码包
2. **模型限制**: Thinking 模型的 `</think>` 分隔符为 `\n</think>\n\n`
3. **内容截断**: 方法部分最大 15K 字符，实验部分最大 20K 字符
4. **单位提取**: 规则提取失败时会调用 LLM fallback

## License

Internal use only.
