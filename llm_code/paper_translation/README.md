# paper_translation — arXiv LaTeX → 中文学术 Markdown 自动翻译工具

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

> 一键将 arXiv 论文 LaTeX 源码转换为高质量、带公式、带图片、经过专业学术翻译的中文 Markdown 文档。

---

## 目录

1. [功能总览](#功能总览)
2. [系统依赖](#系统依赖)
3. [安装](#安装)
4. [配置](#配置)
5. [快速开始](#快速开始)
6. [流水线详解](#流水线详解)
7. [测试](#测试)
8. [调试与排查](#调试与排查)
9. [项目结构](#项目结构)
10. [许可证](#许可证)

---

## 功能总览

| 步骤 | 说明 |
|------|------|
| **下载** | 根据 arXiv ID 自动下载 `.tar.gz` 源码并解压，同时下载论文 PDF |
| **展平 LaTeX** | 递归处理 `\input`、`\include`，宏展开，合并为 `flat.tex` |
| **渲染 TikZ** | 检测 `tikzpicture`，用 standalone 编译为 SVG/PNG（多线程） |
| **渲染复杂表格** | 提取 `longtable`/`tabular` 等，渲染为图片并替换 |
| **Pandoc 转换** | 调用 Pandoc 将 LaTeX 转为 Markdown，保留公式与引用 |
| **学术翻译** | 调用 SiliconFlow LLM API 进行分块翻译，术语全文一致 |
| **后处理** | 修正交叉引用、注入标签、清理格式 |

---

## 系统依赖

请确保以下工具已安装在系统中：

| 依赖 | 最低版本 | 安装方式 (Ubuntu/Debian) |
|------|---------|------------------------|
| **pandoc** | 2.19+ | `sudo apt install pandoc` 或 [官方安装](https://pandoc.org/installing.html) |
| **pandoc-crossref** | 0.3.15+ | `sudo apt install pandoc-crossref` 或从 [GitHub Releases](https://github.com/lierdakil/pandoc-crossref/releases) 下载 |
| **texlive-full** | 2022+ | `sudo apt install texlive-full` |
| **pdf2svg** | 0.2.3+ | `sudo apt install pdf2svg` |
| **imagemagick** | 7.0+ | `sudo apt install imagemagick` |
| **latexpand** (可选) | — | 随 `texlive-extra-utils` 一起安装 |
| **Python** | 3.9+ | `sudo apt install python3 python3-pip` |

### macOS 安装

```bash
brew install pandoc pandoc-crossref pdf2svg imagemagick
brew install --cask mactex   # 或 basictex + tlmgr 安装所需包
```

---

## 安装

```bash
# 克隆项目
git clone https://github.com/your-org/paper_translation.git
cd paper_translation

# 安装 Python 依赖
pip install -r requirements.txt
```

---

## 配置

编辑 `config.yaml`，填入你的 API Key 和模型信息：

```yaml
llm:
  api_key: "sk-your-siliconflow-api-key"
  base_url: "https://api.siliconflow.cn/v1"
  model: "Qwen/Qwen3-8B"
  max_tokens: 4096
  temperature: 0.3

pipeline:
  concurrency: 1          # 翻译并行度
  chunk_size: 5000         # 每块最大字符数
  tikz_dpi: 300            # TikZ 渲染 DPI
  table_dpi: 200           # 表格渲染 DPI
  image_format: "png"      # png 或 svg
  mock_translation: false  # true: 跳过 API 调用，使用 mock 数据

download:
  user_agent: "Mozilla/5.0 (X11; Linux x86_64) paper_translation/1.0"
  max_retries: 3
  retry_delay: 5           # 秒
```

---

## 快速开始

### 方式一：一键运行（推荐）

```bash
bash tools/convert.sh 2602.01034
```

### 方式二：分步运行

```bash
# 1. 下载并解压
python tools/downloader.py 2301.12345

# 2. 展平 LaTeX
python tools/flatten_tex.py workspace/2301.12345/

# 3. 渲染 TikZ
python tools/render_tikz.py workspace/2301.12345/

# 4. 渲染复杂表格
python tools/render_tables.py workspace/2301.12345/

# 5. Pandoc 转换 (手动)
cd workspace/2301.12345 && pandoc flat.tex \
  --from=latex \
  --to=markdown+tex_math_dollars+raw_tex \
  --wrap=none --extract-media=./media \
  --filter=pandoc-crossref --citeproc \
  --bibliography=refs.bib -s -o paper.md

# 6. 翻译
python tools/translate_md.py workspace/2301.12345/paper.md

# 7. 后处理
python tools/postprocess_md.py workspace/2301.12345/paper_zh.md
```

---

## 流水线详解

### 1. 下载 (`downloader.py`)

- 从 `https://arxiv.org/src/{arxiv_id}` 下载源码包
- 从 `https://arxiv.org/pdf/{arxiv_id}` 下载论文 PDF
- User-Agent 伪装防止被封
- 自动重试（最多 3 次，间隔 5 秒）
- 支持 `.tar.gz` 与单文件源码

### 2. 展平 (`flatten_tex.py`)

- 优先使用 `latexpand`（若可用）
- 回退到 Python 正则递归展开 `\input{}`、`\include{}`
- 处理 `\newcommand` 宏展开
- 输出 `flat.tex`

### 3. TikZ 渲染 (`render_tikz.py`)

- 正则提取所有 `\begin{tikzpicture}...\end{tikzpicture}`
- 构造 standalone LaTeX 模板
- 多线程编译（线程数由 `concurrency` 配置）
- 支持输出 SVG 或 PNG

### 4. 表格渲染 (`render_tables.py`)

- 检测 `longtable`、`tabular*`、`tabulary` 等复杂表格
- 简单 `tabular` 保留为 Markdown 表格
- 复杂表格渲染为图片并替换链接

### 5. Pandoc 转换

- 保留 `$...$` 和 `$$...$$` 数学公式
- 提取内嵌图片到 `media/` 目录
- 使用 `pandoc-crossref` 处理交叉引用
- 使用 `--citeproc` 处理 BibTeX 引用

### 6. 翻译 (`translate_md.py`)

- 按章节/段落智能分块（≤5000 字符）
- 不截断句子或 LaTeX 环境
- 动态收集术语表，保证全文术语一致
- 支持 Mock 模式（无 API Key 时测试流程）

### 7. 后处理 (`postprocess_md.py`)

- `\ref{...}` → `@ref(...)` 交叉引用修正
- 清理 `{.nocase}` span（pandoc citeproc 产生）
- 清理参考文献区块的 `:::` div 标记
- 注入 figure/table 标签
- 修正公式编号
- 清理多余空行和格式问题

### 8. 整理输出

- 将 `paper.md`、`paper_zh.md`、`media/`、PDF 移动到 `outputs/{arxiv_id}/`
- 删除 `workspace/{arxiv_id}/` 中的 tex 源码文件

---

## 测试

```bash
# 运行全部测试
python -m pytest tests/ -v

# 仅测试翻译模块（Mock 模式）
python -m pytest tests/test_translate.py -v

# 使用模拟数据运行完整流水线
bash tests/test_pipeline.sh
```

---

## 调试与排查

### 常见问题

#### Q: `pandoc-crossref` 找不到

```bash
# 检查是否安装
which pandoc-crossref
# 如未安装，从 GitHub Releases 下载对应 pandoc 版本的 binary
```

#### Q: TikZ 编译失败

```bash
# 检查 texlive 是否完整
kpsewhich tikz.sty
# 查看详细编译日志
cat workspace/{arxiv_id}/media/tikz_*.log
```

#### Q: 翻译 API 超时

```yaml
# config.yaml 中增加超时设置或降低并行度
pipeline:
  concurrency: 2
```

#### Q: ImageMagick policy 阻止 PDF 转换

```bash
# 编辑 /etc/ImageMagick-6/policy.xml
# 将 <policy domain="coder" rights="none" pattern="PDF" />
# 改为 <policy domain="coder" rights="read|write" pattern="PDF" />
```

### 日志

所有模块使用 Python `logging`，默认输出到 stderr。设置环境变量调整日志级别：

```bash
export LOG_LEVEL=DEBUG
bash tools/convert.sh 2301.12345
```

---

## 项目结构

```
paper_translation/
├── README.md               # 本文档
├── requirements.txt         # Python 依赖
├── config.yaml              # 全局配置
├── tools/
│   ├── downloader.py        # arXiv 源码 + PDF 下载与解压
│   ├── flatten_tex.py       # LaTeX 展平（\input/\include 展开）
│   ├── render_tikz.py       # TikZ 图形批量渲染（多线程）
│   ├── render_tables.py     # 复杂表格渲染为图片
│   ├── translate_md.py      # LLM 学术翻译（SiliconFlow API）
│   ├── postprocess_md.py    # Markdown 后处理与交叉引用修正
│   └── convert.sh           # 主流水线脚本
├── workspace/               # 临时工作目录（处理完后自动删除）
├── outputs/                 # 最终输出目录
│   └── {arxiv_id}/
│       ├── paper.md         # 英文 Markdown
│       ├── paper_zh.md      # 中文 Markdown
│       ├── {arxiv_id}.pdf   # 论文 PDF
│       └── media/           # 图片资源
├── tests/
│   ├── test_downloader.py   # 下载模块测试
│   ├── test_flatten.py      # 展平模块测试
│   ├── test_translate.py    # 翻译模块测试
│   ├── test_postprocess.py  # 后处理模块测试
│   ├── test_pipeline.sh     # 端到端流水线测试
│   └── sample_data/         # 模拟测试数据
│       ├── main.tex
│       ├── chapter1.tex
│       ├── refs.bib
│       └── figures/
│           └── diagram.tikz
└── examples/
    ├── sample_input.tex     # 示例输入
    └── sample_output_zh.md  # 期望翻译输出
```

---

## 许可证

MIT License © 2024-2026
