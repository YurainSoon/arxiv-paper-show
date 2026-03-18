#!/usr/bin/env python3
"""
postprocess_md.py — Markdown 后处理：修正交叉引用、注入标签、清理格式。

功能：
- \\ref{...} → @ref(...) 交叉引用修正
- \\cite{...} → [@key] 引用修正
- 注入 figure/table 标签 ({#fig:label}, {#tab:label})
- 修正公式编号
- 清理多余空行和格式问题
- 修复图片路径

用法:
    python tools/postprocess_md.py <md_file> [--output output.md]

示例:
    python tools/postprocess_md.py workspace/2301.12345/paper_zh.md
"""

import argparse
import logging
import os
import re
import sys
from pathlib import Path

import yaml

# ─── 日志 ───
logger = logging.getLogger("postprocess_md")


def load_config(config_path: str = "config.yaml") -> dict:
    config_file = Path(config_path)
    if not config_file.exists():
        return {}
    with open(config_file, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def setup_logging(config: dict) -> None:
    log_cfg = config.get("logging", {})
    level = os.environ.get("LOG_LEVEL", log_cfg.get("level", "INFO")).upper()
    fmt = log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    logging.basicConfig(level=getattr(logging, level, logging.INFO),
                        format=fmt, handlers=[logging.StreamHandler(sys.stderr)])


# ═══════════════════════════════════════════════════════════════════
# 交叉引用处理
# ═══════════════════════════════════════════════════════════════════

def fix_ref_crossref(content: str) -> str:
    """
    将 LaTeX \\ref{label} 转换为 pandoc-crossref 格式 @ref(label)。

    处理的变体:
    - \\ref{fig:xxx} → @fig:xxx
    - \\ref{tab:xxx} → @tab:xxx
    - \\ref{sec:xxx} → @sec:xxx
    - \\ref{eq:xxx}  → @eq:xxx
    - \\eqref{xxx}   → @eq:xxx
    - \\autoref{xxx}  → @ref(xxx)
    """
    changes = 0

    # \ref{fig:xxx} → @fig:xxx
    def replace_ref(m):
        nonlocal changes
        changes += 1
        label = m.group(1)
        return f"@{label}"

    content = re.sub(r"\\ref\{([^}]+)\}", replace_ref, content)

    # \eqref{xxx} → (@eq:xxx) — 如果没有 eq: 前缀则添加
    def replace_eqref(m):
        nonlocal changes
        changes += 1
        label = m.group(1)
        if not label.startswith("eq:"):
            label = f"eq:{label}"
        return f"(@{label})"

    content = re.sub(r"\\eqref\{([^}]+)\}", replace_eqref, content)

    # \autoref{xxx} → @xxx
    def replace_autoref(m):
        nonlocal changes
        changes += 1
        label = m.group(1)
        return f"@{label}"

    content = re.sub(r"\\autoref\{([^}]+)\}", replace_autoref, content)

    # \Cref{xxx} / \cref{xxx}
    content = re.sub(r"\\[Cc]ref\{([^}]+)\}", replace_ref, content)

    logger.info("交叉引用修正: %d 处。", changes)
    return content


def fix_citations(content: str) -> str:
    """
    将残余的 \\cite{key} 转换为 Markdown 引用格式 [@key]。

    处理:
    - \\cite{key1,key2} → [@key1; @key2]
    - \\citep{key} → [@key]
    - \\citet{key} → @key
    - [Author et al.]{.nocase} → Author et al.  (清理 pandoc citeproc 的 nocase span)
    """
    changes = 0

    def replace_cite(m):
        nonlocal changes
        changes += 1
        keys = m.group(1).split(",")
        refs = "; ".join(f"@{k.strip()}" for k in keys if k.strip())
        return f"[{refs}]"

    def replace_citet(m):
        nonlocal changes
        changes += 1
        keys = m.group(1).split(",")
        return ", ".join(f"@{k.strip()}" for k in keys if k.strip())

    # \cite{...} 和 \citep{...}
    content = re.sub(r"\\cite[p]?\{([^}]+)\}", replace_cite, content)

    # \citet{...} — 文内引用
    content = re.sub(r"\\citet\{([^}]+)\}", replace_citet, content)

    # 清除 {.nocase} span: [Author et al.]{.nocase} → Author et al.
    def replace_nocase(m):
        nonlocal changes
        changes += 1
        return m.group(1)

    content = re.sub(r"\[([^\]]+)\]\{\.nocase\}", replace_nocase, content)

    logger.info("引用修正: %d 处。", changes)
    return content


# ═══════════════════════════════════════════════════════════════════
# 标签注入
# ═══════════════════════════════════════════════════════════════════

def inject_figure_labels(content: str) -> str:
    """
    为图片添加 pandoc-crossref 兼容的标签。

    将 ![caption](path) 后面出现的 \\label{fig:xxx} 合并为：
    ![caption](path){#fig:xxx}
    """
    changes = 0

    # 模式: ![...](...)后面跟 \label{...}
    def replace_fig_label(m):
        nonlocal changes
        changes += 1
        alt = m.group(1)
        path = m.group(2)
        label = m.group(3)
        return f"![{alt}]({path}){{#{label}}}"

    content = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)\s*\\label\{([^}]+)\}",
        replace_fig_label, content
    )

    # 也处理注释中的 label
    # ![...](...)  后面一行是 % \label{...}
    def replace_fig_label_comment(m):
        nonlocal changes
        changes += 1
        alt = m.group(1)
        path = m.group(2)
        label = m.group(3)
        return f"![{alt}]({path}){{#{label}}}"

    content = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)\s*\n\s*%\s*\\label\{([^}]+)\}",
        replace_fig_label_comment, content
    )

    logger.info("图片标签注入: %d 处。", changes)
    return content


def inject_table_labels(content: str) -> str:
    """
    为表格标题添加标签。

    将  : Table caption {#tab:label}  格式的 table caption 注入。
    """
    changes = 0

    # 搜索  % \label{tab:xxx}  并提取
    # 在前面的 table_N.png 引用旁添加标签
    def replace_table_ref(m):
        nonlocal changes
        changes += 1
        alt = m.group(1)
        path = m.group(2)
        label = m.group(3)
        caption = m.group(4) if m.lastindex >= 4 else alt
        return f"![{alt}]({path}){{#{label}}}"

    content = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)\s*\n\s*%\s*\\label\{([^}]+)\}"
        r"(?:\s*\n\s*%\s*\[table\s*#\d+\s*rendered:\s*([^\]]*)\])?",
        replace_table_ref, content
    )

    logger.info("表格标签注入: %d 处。", changes)
    return content


# ═══════════════════════════════════════════════════════════════════
# 公式处理
# ═══════════════════════════════════════════════════════════════════

def fix_equation_numbering(content: str) -> str:
    """
    修正公式编号和引用。

    - 将 \\begin{equation}...\\label{eq:xxx}...\\end{equation}
      转换为 $$...$$ {#eq:xxx}
    - 保留已有的 $...$ 和 $$...$$ 格式
    """
    changes = 0

    # 处理残留的 equation 环境
    def replace_equation(m):
        nonlocal changes
        changes += 1
        body = m.group(1)
        # 提取 label
        label_match = re.search(r"\\label\{([^}]+)\}", body)
        label = ""
        if label_match:
            label = f" {{#{label_match.group(1)}}}"
            body = body[:label_match.start()] + body[label_match.end():]

        body = body.strip()
        return f"$${body}$${label}"

    content = re.sub(
        r"\\begin\{equation\*?\}(.*?)\\end\{equation\*?\}",
        replace_equation, content, flags=re.DOTALL
    )

    # align 环境
    def replace_align(m):
        nonlocal changes
        changes += 1
        body = m.group(1)
        label_match = re.search(r"\\label\{([^}]+)\}", body)
        label = ""
        if label_match:
            label = f" {{#{label_match.group(1)}}}"
            body = body[:label_match.start()] + body[label_match.end():]
        body = body.strip()
        return f"$$\\begin{{aligned}}{body}\\end{{aligned}}$${label}"

    content = re.sub(
        r"\\begin\{align\*?\}(.*?)\\end\{align\*?\}",
        replace_align, content, flags=re.DOTALL
    )

    logger.info("公式编号修正: %d 处。", changes)
    return content


# ═══════════════════════════════════════════════════════════════════
# 格式清理
# ═══════════════════════════════════════════════════════════════════

def fix_image_paths(content: str) -> str:
    """修正图片路径：确保使用相对路径。"""
    changes = 0

    def fix_path(m):
        nonlocal changes
        alt = m.group(1)
        path = m.group(2)
        suffix = m.group(3) or ""

        # 移除绝对路径前缀
        if path.startswith("/"):
            # 保留 media/ 之后的部分
            media_idx = path.find("media/")
            if media_idx >= 0:
                path = path[media_idx:]
                changes += 1

        return f"![{alt}]({path}){suffix}"

    content = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)(\{[^}]*\})?",
        fix_path, content
    )

    logger.info("图片路径修正: %d 处。", changes)
    return content


def clean_latex_remnants(content: str) -> str:
    """清理残留的 LaTeX 命令。"""
    changes = 0

    # 清理 pandoc citeproc 引用区块的 div 标记
    # 移除 :::::::: {#refs .references ...} 和末尾的 ::::::::
    content = re.sub(
        r"^:{3,}\s*\{#refs\s+[^}]*\}\s*$",
        "## References\n",
        content, flags=re.MULTILINE
    )
    # 移除 ::: {#ref-xxx .csl-entry} 行
    content = re.sub(
        r"^:{3,}\s*\{#ref-[^}]*\}\s*$\n?",
        "", content, flags=re.MULTILINE
    )
    # 移除结尾的 ::: 行（单独一行只有 ::: 的）
    content = re.sub(
        r"^:{3,}\s*$\n?",
        "", content, flags=re.MULTILINE
    )

    # 移除 \maketitle
    if "\\maketitle" in content:
        content = content.replace("\\maketitle", "")
        changes += 1

    # 移除 \tableofcontents
    if "\\tableofcontents" in content:
        content = content.replace("\\tableofcontents", "")
        changes += 1

    # 移除 \newpage / \clearpage
    content = re.sub(r"\\(newpage|clearpage|pagebreak)\b", "", content)

    # 移除 \vspace{...} / \hspace{...}
    content = re.sub(r"\\[vh]space\*?\{[^}]*\}", "", content)

    # 移除 \noindent
    content = content.replace("\\noindent", "")

    # 移除没有处理到的 \textbf{} -> **...**
    def fix_textbf(m):
        nonlocal changes
        changes += 1
        return f"**{m.group(1)}**"

    content = re.sub(r"\\textbf\{([^}]+)\}", fix_textbf, content)

    # \textit{} -> *...*
    def fix_textit(m):
        nonlocal changes
        changes += 1
        return f"*{m.group(1)}*"

    content = re.sub(r"\\textit\{([^}]+)\}", fix_textit, content)

    # \emph{} -> *...*
    content = re.sub(r"\\emph\{([^}]+)\}", fix_textit, content)

    # \url{} -> [url](url)
    def fix_url(m):
        nonlocal changes
        changes += 1
        url = m.group(1)
        return f"[{url}]({url})"

    content = re.sub(r"\\url\{([^}]+)\}", fix_url, content)

    # \href{url}{text} -> [text](url)
    def fix_href(m):
        nonlocal changes
        changes += 1
        url = m.group(1)
        text = m.group(2)
        return f"[{text}]({url})"

    content = re.sub(r"\\href\{([^}]+)\}\{([^}]+)\}", fix_href, content)

    logger.info("LaTeX 残留清理: %d 处。", changes)
    return content


def clean_whitespace(content: str) -> str:
    """清理多余空行和空白。"""
    # 将连续 3+ 空行合并为 2 空行
    content = re.sub(r"\n{4,}", "\n\n\n", content)

    # 移除行尾空格
    content = re.sub(r"[ \t]+$", "", content, flags=re.MULTILINE)

    # 确保文件以单个换行结尾
    content = content.rstrip() + "\n"

    return content


# ═══════════════════════════════════════════════════════════════════
# 主处理流程
# ═══════════════════════════════════════════════════════════════════

def postprocess_markdown(md_path: str, output_path: str = None) -> Path:
    """
    后处理 Markdown 文件的主入口。

    Args:
        md_path: 输入 Markdown 文件
        output_path: 输出路径 (默认覆盖输入文件)

    Returns:
        输出文件路径
    """
    md_file = Path(md_path)
    if not md_file.exists():
        raise FileNotFoundError(f"文件不存在: {md_path}")

    content = md_file.read_text(encoding="utf-8")
    original_len = len(content)
    logger.info("读取文件: %s (%d 字符)", md_file, original_len)

    # 按顺序执行各后处理步骤
    logger.info("── 步骤 1: 交叉引用修正 ──")
    content = fix_ref_crossref(content)

    logger.info("── 步骤 2: 引用修正 ──")
    content = fix_citations(content)

    logger.info("── 步骤 3: 公式编号修正 ──")
    content = fix_equation_numbering(content)

    logger.info("── 步骤 4: 图片标签注入 ──")
    content = inject_figure_labels(content)

    logger.info("── 步骤 5: 表格标签注入 ──")
    content = inject_table_labels(content)

    logger.info("── 步骤 6: 图片路径修正 ──")
    content = fix_image_paths(content)

    logger.info("── 步骤 7: LaTeX 残留清理 ──")
    content = clean_latex_remnants(content)

    logger.info("── 步骤 8: 空白清理 ──")
    content = clean_whitespace(content)

    # 输出
    if output_path:
        out_file = Path(output_path)
    else:
        out_file = md_file  # 覆盖原文件

    out_file.write_text(content, encoding="utf-8")
    logger.info("后处理完成: %s (%d → %d 字符)",
                out_file, original_len, len(content))

    return out_file


def main():
    parser = argparse.ArgumentParser(
        description="Markdown 后处理：修正交叉引用、注入标签、清理格式"
    )
    parser.add_argument("md_file",
                        help="输入 Markdown 文件")
    parser.add_argument("--output", "-o", default=None,
                        help="输出文件路径 (默认覆盖输入)")
    parser.add_argument("--config", default="config.yaml",
                        help="配置文件路径")
    args = parser.parse_args()

    config = load_config(args.config)
    setup_logging(config)

    try:
        result = postprocess_markdown(args.md_file, output_path=args.output)
        print(f"✓ 后处理完成: {result}")
    except Exception as e:
        logger.error("后处理失败: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
