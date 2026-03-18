#!/usr/bin/env python3
"""
render_tables.py — 提取复杂表格（longtable, tabular* 等），
渲染为图片并在 Markdown 中替换为图片链接。

用法:
    python tools/render_tables.py <tex_dir> [--flat-tex flat.tex]

示例:
    python tools/render_tables.py workspace/2301.12345/
"""

import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from string import Template

import yaml

# ─── 日志 ───
logger = logging.getLogger("render_tables")

# ─── 复杂表格环境 ───
COMPLEX_TABLE_ENVS = [
    "longtable",
    "longtabu",
    "supertabular",
    "tabulary",
    "tabularx",
    "tabu",
    "threeparttable",
    "sidewaystable",
]

# 简单 tabular 保留给 Pandoc 转换，只渲染复杂表格
# 检测 table 环境（可能包含多种内容）
RE_TABLE_FLOAT = re.compile(
    r"(\\begin\{table\*?\}.*?\\end\{table\*?\})",
    re.DOTALL
)

# 检测具体的复杂表格环境
RE_COMPLEX_TABLE_ENVS = {}
for env in COMPLEX_TABLE_ENVS:
    RE_COMPLEX_TABLE_ENVS[env] = re.compile(
        rf"(\\begin\{{{re.escape(env)}\}}.*?\\end\{{{re.escape(env)}\}})",
        re.DOTALL
    )

# 检测 \multirow, \multicolumn, \cline 等复杂结构
RE_COMPLEX_INDICATORS = re.compile(
    r"\\(multirow|multicolumn|cline|hhline|arrayrulecolor|rowcolor|cellcolor|"
    r"specialrule|toprule|midrule|bottomrule|resizebox)",
    re.MULTILINE
)

# ─── Standalone 表格模板 ───
TABLE_TEMPLATE = Template(r"""\documentclass[border=5pt,varwidth=\maxdimen]{standalone}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{multirow}
\usepackage{longtable}
\usepackage{tabularx}
\usepackage{array}
\usepackage{graphicx}
\usepackage{xcolor}
\usepackage{colortbl}
\usepackage{caption}
\usepackage{makecell}
${extra_packages}
\begin{document}
\captionsetup{type=table}
${table_content}
\end{document}
""")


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


def is_complex_table(table_code: str) -> bool:
    """
    判断一个表格是否为"复杂表格"，需要渲染为图片。

    返 True 则渲染为图片，False 保留给 Pandoc 处理。
    """
    # 包含复杂表格环境
    for env in COMPLEX_TABLE_ENVS:
        if f"\\begin{{{env}}}" in table_code:
            return True

    # 包含复杂命令（multirow, multicolumn 等）
    indicators = RE_COMPLEX_INDICATORS.findall(table_code)
    if len(indicators) >= 2:
        return True

    # 包含 resizebox
    if "\\resizebox" in table_code:
        return True

    return False


def extract_table_caption(table_code: str) -> str:
    """从 table 环境中提取 caption 文本。"""
    caption_match = re.search(
        r"\\caption(?:\[[^\]]*\])?\{((?:[^{}]|\{[^{}]*\})*)\}",
        table_code
    )
    if caption_match:
        caption = caption_match.group(1)
        # 简化 caption（去除 LaTeX 命令）
        caption = re.sub(r"\\[a-zA-Z]+\{([^}]*)\}", r"\1", caption)
        caption = re.sub(r"[{}]", "", caption)
        return caption.strip()
    return ""


def extract_table_label(table_code: str) -> str:
    """从 table 环境中提取 label。"""
    label_match = re.search(r"\\label\{([^}]+)\}", table_code)
    if label_match:
        return label_match.group(1)
    return ""


def find_complex_tables(content: str) -> list:
    """
    从 LaTeX 内容中查找所有需要渲染为图片的复杂表格。

    Returns:
        list of dict: [{"idx", "code", "start", "end", "caption", "label", "env_type"}]
    """
    tables = []
    seen_spans = set()
    idx = 0

    # 先搜索 table float 环境
    for match in RE_TABLE_FLOAT.finditer(content):
        code = match.group(0)
        if is_complex_table(code):
            span = (match.start(), match.end())
            tables.append({
                "idx": idx,
                "code": code,
                "start": span[0],
                "end": span[1],
                "caption": extract_table_caption(code),
                "label": extract_table_label(code),
                "env_type": "table",
            })
            seen_spans.add(span)
            idx += 1

    # 再搜索不在 table 中的独立复杂表格环境
    for env_name, pattern in RE_COMPLEX_TABLE_ENVS.items():
        for match in pattern.finditer(content):
            span = (match.start(), match.end())
            # 检查是否已被 table float 覆盖
            overlaps = any(
                s[0] <= span[0] and span[1] <= s[1]
                for s in seen_spans
            )
            if not overlaps:
                code = match.group(0)
                tables.append({
                    "idx": idx,
                    "code": code,
                    "start": span[0],
                    "end": span[1],
                    "caption": extract_table_caption(code),
                    "label": extract_table_label(code),
                    "env_type": env_name,
                })
                seen_spans.add(span)
                idx += 1

    logger.info("共找到 %d 个复杂表格需要渲染。", len(tables))
    return tables


def extract_extra_packages(content: str) -> str:
    """从preamble中提取表格相关的额外usepackage。"""
    packages = set()
    pkg_pattern = re.compile(
        r"\\usepackage(?:\[[^\]]*\])?\{([^}]+)\}", re.MULTILINE
    )
    for m in pkg_pattern.finditer(content):
        pkgs = m.group(1).split(",")
        for p in pkgs:
            p = p.strip()
            if p in {"tabulary", "tabularx", "longtable", "supertabular", "tabu",
                      "threeparttable", "rotating", "adjustbox", "makecell",
                      "caption", "subcaption", "siunitx", "arydshln",
                      "enumitem", "soul", "ulem", "hyperref", "url",
                      "tikz", "pgfplots"}:
                packages.add(p)

    return "\n".join(f"\\usepackage{{{p}}}" for p in sorted(packages))


def extract_preamble_extras(content: str) -> str:
    r"""
    从 LaTeX 文档中提取表格渲染可能需要的额外 preamble 内容，包括：
    - \definecolor 定义
    - \colorlet 定义
    - 简单的 \newcommand 定义（无参数和简单参数）
    - \DeclareMathOperator
    """
    extras = []

    # 提取 \definecolor{name}{model}{spec}
    re_definecolor = re.compile(
        r"^\s*(\\definecolor\s*\{[^}]+\}\s*\{[^}]+\}\s*\{[^}]+\})\s*(%.*)?$",
        re.MULTILINE
    )
    for m in re_definecolor.finditer(content):
        extras.append(m.group(1))

    # 提取 \colorlet{name}{spec}
    re_colorlet = re.compile(
        r"^\s*(\\colorlet\s*\{[^}]+\}\s*\{[^}]+\})\s*$",
        re.MULTILINE
    )
    for m in re_colorlet.finditer(content):
        extras.append(m.group(1))

    # 提取简单的 \newcommand 定义（包含在 preamble 中，为表格提供命令）
    # 只提取比较安全的：\newcommand{\cmd}... 和 \renewcommand{\cmd}...
    re_newcmd = re.compile(
        r"^\s*(\\(?:re)?newcommand\s*\{\\[a-zA-Z]+\}"
        r"(?:\s*\[\d+\])?"
        r"\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\})\s*$",
        re.MULTILINE
    )
    # 仅从 preamble 中提取（\begin{document} 之前）
    doc_start = content.find(r"\begin{document}")
    preamble = content[:doc_start] if doc_start > 0 else content[:5000]
    for m in re_newcmd.finditer(preamble):
        cmd_text = m.group(1)
        # 跳过太复杂的定义（超过 200 字符）
        if len(cmd_text) < 200:
            extras.append(cmd_text)

    if extras:
        logger.info("从源文档提取了 %d 个额外的 preamble 定义（颜色/宏）。", len(extras))

    return "\n".join(extras)


def render_single_table(table_info: dict, extra_packages: str,
                        output_dir: Path, image_format: str,
                        dpi: int) -> dict:
    """
    渲染单个复杂表格为图片。

    Returns:
        dict: {"idx", "success", "output", "error", "caption", "label"}
    """
    idx = table_info["idx"]
    result = {
        "idx": idx,
        "success": False,
        "output": None,
        "error": None,
        "caption": table_info["caption"],
        "label": table_info["label"],
    }

    table_code = table_info["code"]

    # 如果是 table 浮动环境，去除外层 table 但保留内容
    # standalone 不支持浮动环境
    cleaned_code = table_code
    cleaned_code = re.sub(r"\\begin\{table\*?\}(?:\[[^\]]*\])?", "", cleaned_code)
    cleaned_code = re.sub(r"\\end\{table\*?\}", "", cleaned_code)
    # 移除 \caption （支持多层嵌套大括号）
    cleaned_code = re.sub(
        r"\\caption(?:\[[^\]]*\])?\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}",
        "", cleaned_code
    )
    cleaned_code = re.sub(r"\\label\{[^}]+\}", "", cleaned_code)
    cleaned_code = re.sub(r"\\centering", "", cleaned_code)
    # 移除 \resizebox 包裹但保留内容
    cleaned_code = re.sub(
        r"\\resizebox\{[^}]*\}\{[^}]*\}",
        "", cleaned_code
    )
    # 移除浮动相关的 \small, \footnotesize, \scriptsize
    cleaned_code = re.sub(
        r"\\(small|footnotesize|scriptsize|tiny|normalsize|large)\b",
        "", cleaned_code
    )
    # 修复宏展开残留: \renewcommand{数字}{数字} -> \renewcommand{\arraystretch}{数字}
    cleaned_code = re.sub(
        r"\\renewcommand\{([\d.]+)\}\{([\d.]+)\}",
        r"\\renewcommand{\\arraystretch}{\2}",
        cleaned_code
    )
    # standalone 类没有 \textwidth，将 tabularx{\textwidth} 替换为具体宽度
    # 也处理 \linewidth
    cleaned_code = re.sub(
        r"\\begin\{tabularx\}\{\\(?:textwidth|linewidth)\}",
        r"\\begin{tabularx}{18cm}",
        cleaned_code
    )

    latex_content = TABLE_TEMPLATE.substitute(
        extra_packages=extra_packages,
        table_content=cleaned_code.strip(),
    )

    with tempfile.TemporaryDirectory(prefix="table_render_") as tmpdir:
        tmpdir = Path(tmpdir)
        tex_file = tmpdir / "table.tex"
        tex_file.write_text(latex_content, encoding="utf-8")

        # pdflatex 编译（可能需要两次 pass）
        compile_ok = False
        last_stderr = ""
        for compile_pass in range(2):
            try:
                comp_result = subprocess.run(
                    ["pdflatex", "-interaction=nonstopmode", "-halt-on-error",
                     str(tex_file)],
                    capture_output=True, text=True, cwd=str(tmpdir),
                    timeout=60
                )
                last_stderr = comp_result.stderr
                if comp_result.returncode == 0:
                    compile_ok = True
            except subprocess.TimeoutExpired:
                result["error"] = f"表格 #{idx}: pdflatex 编译超时"
                logger.error(result["error"])
                return result
            except FileNotFoundError:
                result["error"] = "pdflatex 未安装"
                logger.error(result["error"])
                return result

        pdf_file = tmpdir / "table.pdf"
        if not pdf_file.exists():
            log_content = (tmpdir / "table.log").read_text(
                encoding="utf-8", errors="replace"
            ) if (tmpdir / "table.log").exists() else "无日志"

            # 检查是否是 "Dimension too large" 错误，尝试用 resizebox 包裹
            if "Dimension too large" in log_content:
                logger.info("表格 #%d: 尝试用 resizebox 缩小后重新编译...", idx)
                resized_content = TABLE_TEMPLATE.substitute(
                    extra_packages=extra_packages,
                    table_content=r"\resizebox{\textwidth}{!}{" + "\n"
                                  + cleaned_code.strip() + "\n}",
                )
                tex_file.write_text(resized_content, encoding="utf-8")
                # 清理之前的编译产物
                for f in tmpdir.glob("table.*"):
                    if f.suffix != ".tex":
                        f.unlink()
                for compile_pass in range(2):
                    try:
                        comp_result = subprocess.run(
                            ["pdflatex", "-interaction=nonstopmode",
                             "-halt-on-error", str(tex_file)],
                            capture_output=True, text=True, cwd=str(tmpdir),
                            timeout=60
                        )
                        if comp_result.returncode == 0:
                            compile_ok = True
                    except (subprocess.TimeoutExpired, FileNotFoundError):
                        pass
                pdf_file = tmpdir / "table.pdf"

            if not pdf_file.exists():
                log_save = output_dir / f"table_{idx}.log"
                log_save.write_text(log_content, encoding="utf-8")
                error_lines = [l for l in log_content.split("\n")
                               if l.startswith("!") or "Error" in l or "Fatal" in l]
                error_summary = "; ".join(error_lines[:3]) if error_lines else "见日志"
                result["error"] = f"表格 #{idx}: pdflatex 编译失败 ({error_summary})，日志: {log_save}"
                logger.error(result["error"])
                return result

        if not compile_ok:
            logger.warning("表格 #%d: pdflatex 返回非零但仍生成了 PDF，继续转换...", idx)

        # PDF -> 图片
        # 优先级: pdftoppm > pdf2svg (svg) > ImageMagick
        output_file = output_dir / f"table_{idx}.{image_format}"
        converted = False

        # 方法 1: pdftoppm (最可靠，poppler-utils)
        if not converted and shutil.which("pdftoppm"):
            logger.debug("表格 #%d: 使用 pdftoppm 转换", idx)
            try:
                prefix = str(tmpdir / "table_out")
                fmt_flag = "-png" if image_format == "png" else "-jpeg"
                subprocess.run(
                    ["pdftoppm", fmt_flag, "-r", str(dpi), "-singlefile",
                     str(pdf_file), prefix],
                    check=True, capture_output=True, text=True, timeout=30
                )
                pdftoppm_out = Path(f"{prefix}.{image_format}")
                if pdftoppm_out.exists():
                    shutil.copy2(str(pdftoppm_out), str(output_file))
                    converted = True
                else:
                    logger.warning("表格 #%d: pdftoppm 完成但输出文件不存在，尝试其他方法", idx)
            except subprocess.CalledProcessError as e:
                logger.warning("表格 #%d: pdftoppm 失败: %s，尝试其他方法", idx, e.stderr.strip())

        # 方法 2: pdf2svg (仅 svg 格式)
        if not converted and image_format == "svg" and shutil.which("pdf2svg"):
            logger.debug("表格 #%d: 使用 pdf2svg 转换", idx)
            try:
                subprocess.run(
                    ["pdf2svg", str(pdf_file), str(output_file)],
                    check=True, capture_output=True, text=True, timeout=30
                )
                converted = True
            except subprocess.CalledProcessError as e:
                logger.warning("表格 #%d: pdf2svg 失败: %s，尝试其他方法", idx, e.stderr.strip())

        # 方法 3: ImageMagick (需要 PDF policy 允许)
        if not converted:
            convert_cmd = "magick" if shutil.which("magick") else "convert"
            if shutil.which(convert_cmd):
                logger.debug("表格 #%d: 使用 ImageMagick (%s) 转换", idx, convert_cmd)
                try:
                    subprocess.run(
                        [convert_cmd, "-density", str(dpi), "-quality", "95",
                         "-trim", "+repage", str(pdf_file), str(output_file)],
                        check=True, capture_output=True, text=True, timeout=30
                    )
                    converted = True
                except subprocess.CalledProcessError as e:
                    stderr_msg = e.stderr.strip() if e.stderr else "无详细信息"
                    if "PDF" in stderr_msg or "not authorized" in stderr_msg or "security policy" in stderr_msg.lower():
                        logger.warning("表格 #%d: ImageMagick PDF 安全策略阻止转换。"
                                       "请安装 poppler-utils (apt install poppler-utils) "
                                       "或修改 /etc/ImageMagick-*/policy.xml 中的 PDF 策略。", idx)
                    result["error"] = f"表格 #{idx}: ImageMagick 转换失败: {stderr_msg}"
                    logger.error(result["error"])

        if not converted:
            if not result["error"]:
                result["error"] = f"表格 #{idx}: 所有转换方法均失败 (pdftoppm/pdf2svg/ImageMagick)"
                logger.error(result["error"])
            return result

    if output_file.exists():
        result["success"] = True
        result["output"] = output_file
        logger.info("表格 #%d 渲染成功: %s", idx, output_file)
    else:
        result["error"] = f"表格 #{idx}: 输出文件不存在"
        logger.error(result["error"])

    return result


def replace_tables_in_tex(content: str, tables: list,
                          render_results: list,
                          media_rel: str = "media") -> str:
    """
    在 LaTeX 中将成功渲染的复杂表格替换为 includegraphics 引用。
    """
    success_map = {r["idx"]: r for r in render_results if r["success"]}

    # 从后往前替换
    replacements = []
    for table in tables:
        idx = table["idx"]
        if idx in success_map:
            r = success_map[idx]
            img_name = r["output"].name
            caption = r["caption"] or f"Table {idx + 1}"
            label = r["label"]

            replacement = f"\\includegraphics{{{media_rel}/{img_name}}}\n"
            if label:
                replacement += f"% \\label{{{label}}}\n"
            replacement += f"% [table #{idx} rendered: {caption}]"

            replacements.append((table["start"], table["end"], replacement))

    replacements.sort(key=lambda x: x[0], reverse=True)
    for start, end, repl in replacements:
        content = content[:start] + repl + content[end:]

    return content


def render_tables(tex_dir: str, config: dict = None,
                  flat_tex: str = "flat.tex") -> list:
    """
    主入口：批量渲染复杂表格。

    Args:
        tex_dir: LaTeX 项目目录
        config: 全局配置
        flat_tex: 展平后的 tex 文件名

    Returns:
        渲染结果列表
    """
    if config is None:
        config = {}

    pipeline_cfg = config.get("pipeline", {})
    concurrency = pipeline_cfg.get("concurrency", 4)
    dpi = pipeline_cfg.get("table_dpi", 200)
    image_format = pipeline_cfg.get("image_format", "png")

    # 检查可用的转换工具
    tools_available = []
    for tool_name in ["pdftoppm", "pdf2svg", "magick", "convert"]:
        if shutil.which(tool_name):
            tools_available.append(tool_name)
    logger.info("可用的 PDF 转换工具: %s", ", ".join(tools_available) if tools_available else "无")
    if not tools_available:
        logger.error("未找到任何 PDF 转图片工具。请安装 poppler-utils (推荐) 或 ImageMagick。")
        return []

    tex_dir_path = Path(tex_dir)
    flat_path = tex_dir_path / flat_tex

    if not flat_path.exists():
        logger.warning("flat.tex 不存在: %s", flat_path)
        tex_files = list(tex_dir_path.glob("*.tex"))
        if tex_files:
            flat_path = tex_files[0]
        else:
            raise FileNotFoundError(f"在 {tex_dir} 中未找到 .tex 文件")

    content = flat_path.read_text(encoding="utf-8", errors="replace")
    extra_packages = extract_extra_packages(content)
    preamble_extras = extract_preamble_extras(content)
    # 将颜色定义和宏定义追加到 extra_packages 后
    if preamble_extras:
        extra_packages = extra_packages + "\n" + preamble_extras if extra_packages else preamble_extras

    # 查找复杂表格
    tables = find_complex_tables(content)
    if not tables:
        logger.info("未找到需要渲染的复杂表格。")
        return []

    # 创建媒体目录
    media_dir = tex_dir_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    # 多线程渲染
    results = []
    logger.info("开始渲染 %d 个复杂表格 (并行度: %d) ...",
                len(tables), concurrency)

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = {}
        for table in tables:
            future = executor.submit(
                render_single_table,
                table, extra_packages, media_dir, image_format, dpi
            )
            futures[future] = table["idx"]

        for future in as_completed(futures):
            idx = futures[future]
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                logger.error("表格 #%d 渲染异常: %s", idx, e)
                results.append({"idx": idx, "success": False, "error": str(e)})

    # 统计
    success_count = sum(1 for r in results if r["success"])
    logger.info("表格渲染完成: %d/%d 成功。", success_count, len(tables))

    # 替换 flat.tex 中的表格
    if success_count > 0:
        updated = replace_tables_in_tex(content, tables, results)
        flat_path.write_text(updated, encoding="utf-8")
        logger.info("已更新 %s: 替换 %d 个表格为图片引用。",
                     flat_path, success_count)

    return results


def main():
    parser = argparse.ArgumentParser(
        description="提取复杂表格并渲染为图片"
    )
    parser.add_argument("tex_dir",
                        help="LaTeX 项目目录")
    parser.add_argument("--flat-tex", default="flat.tex",
                        help="展平后的 tex 文件名 (默认: flat.tex)")
    parser.add_argument("--format", default=None, choices=["png", "svg"],
                        help="输出格式")
    parser.add_argument("--dpi", type=int, default=None,
                        help="渲染 DPI")
    parser.add_argument("--workers", type=int, default=None,
                        help="并行线程数")
    parser.add_argument("--config", default="config.yaml",
                        help="配置文件路径")
    args = parser.parse_args()

    config = load_config(args.config)
    setup_logging(config)

    if args.format:
        config.setdefault("pipeline", {})["image_format"] = args.format
    if args.dpi:
        config.setdefault("pipeline", {})["table_dpi"] = args.dpi
    if args.workers:
        config.setdefault("pipeline", {})["concurrency"] = args.workers

    try:
        results = render_tables(args.tex_dir, config, args.flat_tex)
        success = sum(1 for r in results if r["success"])
        total = len(results)
        print(f"✓ 表格渲染完成: {success}/{total} 成功")
    except Exception as e:
        logger.error("表格渲染失败: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
