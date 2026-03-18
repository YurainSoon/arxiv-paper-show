#!/usr/bin/env python3
"""
render_tikz.py — 批量检测 TikZ/Standalone 图形并渲染为 SVG/PNG（多线程）。

用法:
    python tools/render_tikz.py <tex_dir> [--format png] [--dpi 300] [--workers 4]

示例:
    python tools/render_tikz.py workspace/2301.12345/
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

# ─── 日志配置 ───
logger = logging.getLogger("render_tikz")

# ─── TikZ 检测正则 ───
RE_TIKZ = re.compile(
    r"(\\begin\{tikzpicture\}.*?\\end\{tikzpicture\})",
    re.DOTALL
)
RE_PGFPLOT = re.compile(
    r"(\\begin\{axis\}.*?\\end\{axis\})",
    re.DOTALL
)
RE_TIKZCD = re.compile(
    r"(\\begin\{tikzcd\}.*?\\end\{tikzcd\})",
    re.DOTALL
)

# 检测 tikz 相关的 \usepackage
RE_TIKZ_PACKAGES = re.compile(
    r"\\usepackage(?:\[[^\]]*\])?\{(tikz|pgfplots|tikz-cd|pgf)\}",
    re.MULTILINE
)
# 检测 \usetikzlibrary
RE_TIKZ_LIBRARIES = re.compile(
    r"\\usetikzlibrary\{([^}]+)\}",
    re.MULTILINE
)

# ─── Standalone LaTeX 模板 ───
STANDALONE_TEMPLATE = Template(r"""\documentclass[border=2pt,tikz]{standalone}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{tikz}
${extra_packages}
${tikz_libraries}
\begin{document}
${tikz_content}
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


def extract_tikz_preamble(content: str) -> tuple:
    """
    从原始 LaTeX 内容中提取 TikZ 相关的包和库声明。

    Returns:
        (extra_packages_str, tikz_libraries_str)
    """
    extra_packages = set()
    tikz_libraries = set()

    for m in RE_TIKZ_PACKAGES.finditer(content):
        pkg = m.group(1)
        if pkg == "tikz":
            continue  # standalone 模板中已包含
        extra_packages.add(pkg)

    for m in RE_TIKZ_LIBRARIES.finditer(content):
        libs = m.group(1).split(",")
        for lib in libs:
            tikz_libraries.add(lib.strip())

    pkg_str = "\n".join(f"\\usepackage{{{p}}}" for p in sorted(extra_packages))
    lib_str = ""
    if tikz_libraries:
        lib_str = "\\usetikzlibrary{" + ",".join(sorted(tikz_libraries)) + "}"

    return pkg_str, lib_str


def find_tikz_blocks(content: str) -> list:
    """
    从 LaTeX 内容中提取所有 TikZ 代码块。

    Returns:
        list of (index, tikz_code, tikz_type)
    """
    blocks = []
    seen_spans = set()

    for pattern, tikz_type in [
        (RE_TIKZ, "tikzpicture"),
        (RE_PGFPLOT, "pgfplot"),
        (RE_TIKZCD, "tikzcd"),
    ]:
        for match in pattern.finditer(content):
            span = (match.start(), match.end())
            # 避免重复（pgfplot 可能嵌套在 tikzpicture 中）
            overlap = any(
                s[0] <= span[0] < s[1] or s[0] < span[1] <= s[1]
                for s in seen_spans
            )
            if not overlap:
                blocks.append((len(blocks), match.group(0), tikz_type))
                seen_spans.add(span)

    logger.info("共找到 %d 个 TikZ 代码块。", len(blocks))
    return blocks


def render_single_tikz(idx: int, tikz_code: str, tikz_type: str,
                       extra_packages: str, tikz_libraries: str,
                       output_dir: Path, image_format: str,
                       dpi: int) -> dict:
    """
    渲染单个 TikZ 代码块为图片。

    Args:
        idx: 代码块索引
        tikz_code: TikZ 代码
        tikz_type: 类型 (tikzpicture, pgfplot, tikzcd)
        extra_packages: 额外包声明
        tikz_libraries: TikZ 库声明
        output_dir: 图片输出目录
        image_format: png 或 svg
        dpi: 渲染 DPI

    Returns:
        dict: {"idx": int, "success": bool, "output": Path, "error": str}
    """
    result = {"idx": idx, "success": False, "output": None, "error": None}

    # 如果是 pgfplot 但不在 tikzpicture 中，需要包裹
    if tikz_type == "pgfplot" and "tikzpicture" not in tikz_code:
        tikz_code = f"\\begin{{tikzpicture}}\n{tikz_code}\n\\end{{tikzpicture}}"

    # 生成 standalone LaTeX
    latex_content = STANDALONE_TEMPLATE.substitute(
        extra_packages=extra_packages,
        tikz_libraries=tikz_libraries,
        tikz_content=tikz_code,
    )

    with tempfile.TemporaryDirectory(prefix="tikz_render_") as tmpdir:
        tmpdir = Path(tmpdir)
        tex_file = tmpdir / "tikz.tex"
        tex_file.write_text(latex_content, encoding="utf-8")

        # 编译 LaTeX -> PDF
        try:
            compile_result = subprocess.run(
                ["pdflatex", "-interaction=nonstopmode", "-halt-on-error",
                 str(tex_file)],
                capture_output=True, text=True, cwd=str(tmpdir),
                timeout=60
            )
        except subprocess.TimeoutExpired:
            result["error"] = f"TikZ #{idx}: pdflatex 编译超时"
            logger.error(result["error"])
            return result
        except FileNotFoundError:
            result["error"] = "pdflatex 未安装"
            logger.error(result["error"])
            return result

        pdf_file = tmpdir / "tikz.pdf"
        if not pdf_file.exists():
            # 保存日志供调试
            log_file = output_dir / f"tikz_{idx}.log"
            log_content = compile_result.stdout + "\n" + compile_result.stderr
            log_file.write_text(log_content, encoding="utf-8")
            result["error"] = f"TikZ #{idx}: PDF 编译失败，日志保存到 {log_file}"
            logger.error(result["error"])
            return result

        # PDF -> 图片
        output_file = output_dir / f"tikz_{idx}.{image_format}"

        if image_format == "svg":
            # 使用 pdf2svg
            if not shutil.which("pdf2svg"):
                result["error"] = "pdf2svg 未安装"
                logger.error(result["error"])
                return result
            try:
                subprocess.run(
                    ["pdf2svg", str(pdf_file), str(output_file)],
                    check=True, capture_output=True, timeout=30
                )
            except subprocess.CalledProcessError as e:
                result["error"] = f"TikZ #{idx}: pdf2svg 转换失败: {e.stderr}"
                logger.error(result["error"])
                return result
        else:
            # 使用 ImageMagick convert 或 magick
            convert_cmd = "magick" if shutil.which("magick") else "convert"
            if not shutil.which(convert_cmd):
                result["error"] = "ImageMagick (convert/magick) 未安装"
                logger.error(result["error"])
                return result
            try:
                subprocess.run(
                    [convert_cmd, "-density", str(dpi), "-quality", "95",
                     str(pdf_file), str(output_file)],
                    check=True, capture_output=True, timeout=30
                )
            except subprocess.CalledProcessError as e:
                result["error"] = f"TikZ #{idx}: ImageMagick 转换失败: {e.stderr}"
                logger.error(result["error"])
                return result

    if output_file.exists():
        result["success"] = True
        result["output"] = output_file
        logger.info("TikZ #%d 渲染成功: %s", idx, output_file)
    else:
        result["error"] = f"TikZ #{idx}: 渲染输出文件不存在"
        logger.error(result["error"])

    return result


def replace_tikz_in_tex(content: str, render_results: list,
                        media_rel: str = "media") -> str:
    """
    在展平 LaTeX 中将成功渲染的 TikZ 替换为图片引用。

    Args:
        content: 原始 LaTeX 内容
        render_results: 渲染结果列表
        media_rel: 媒体文件相对路径

    Returns:
        替换后的 LaTeX 内容
    """
    # 按出现顺序从后往前替换（避免偏移）
    blocks = find_tikz_blocks(content)
    success_map = {r["idx"]: r for r in render_results if r["success"]}

    # 构建 (start, end, replacement) 列表
    replacements = []
    for pattern, tikz_type in [
        (RE_TIKZ, "tikzpicture"),
        (RE_PGFPLOT, "pgfplot"),
        (RE_TIKZCD, "tikzcd"),
    ]:
        for idx, match in enumerate(pattern.finditer(content)):
            if idx in success_map:
                r = success_map[idx]
                img_name = r["output"].name
                replacement = (
                    f"\\includegraphics{{{media_rel}/{img_name}}}\n"
                    f"% [TikZ #{idx} rendered to {img_name}]"
                )
                replacements.append((match.start(), match.end(), replacement))

    # 从后往前替换
    replacements.sort(key=lambda x: x[0], reverse=True)
    for start, end, repl in replacements:
        content = content[:start] + repl + content[end:]

    return content


def render_tikz(tex_dir: str, config: dict = None,
                flat_tex: str = "flat.tex") -> list:
    """
    主入口：批量渲染 TikZ 图形。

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
    dpi = pipeline_cfg.get("tikz_dpi", 300)
    image_format = pipeline_cfg.get("image_format", "png")

    tex_dir_path = Path(tex_dir)
    flat_path = tex_dir_path / flat_tex

    if not flat_path.exists():
        logger.warning("flat.tex 不存在: %s，尝试查找其他 .tex 文件", flat_path)
        tex_files = list(tex_dir_path.glob("*.tex"))
        if tex_files:
            flat_path = tex_files[0]
        else:
            raise FileNotFoundError(f"在 {tex_dir} 中未找到 .tex 文件")

    content = flat_path.read_text(encoding="utf-8", errors="replace")

    # 提取 TikZ 相关 preamble
    extra_packages, tikz_libraries = extract_tikz_preamble(content)

    # 查找 TikZ 代码块
    blocks = find_tikz_blocks(content)
    if not blocks:
        logger.info("未找到 TikZ 代码块，跳过渲染。")
        return []

    # 创建输出目录
    media_dir = tex_dir_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    # 多线程渲染
    results = []
    logger.info("开始渲染 %d 个 TikZ 代码块 (并行度: %d) ...", len(blocks), concurrency)

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = {}
        for idx, tikz_code, tikz_type in blocks:
            future = executor.submit(
                render_single_tikz,
                idx, tikz_code, tikz_type,
                extra_packages, tikz_libraries,
                media_dir, image_format, dpi
            )
            futures[future] = idx

        for future in as_completed(futures):
            idx = futures[future]
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                logger.error("TikZ #%d 渲染异常: %s", idx, e)
                results.append({"idx": idx, "success": False, "error": str(e)})

    # 统计
    success_count = sum(1 for r in results if r["success"])
    logger.info("TikZ 渲染完成: %d/%d 成功。", success_count, len(blocks))

    # 替换 flat.tex 中的 TikZ 代码
    if success_count > 0:
        updated_content = replace_tikz_in_tex(content, results)
        flat_path.write_text(updated_content, encoding="utf-8")
        logger.info("已更新 %s：替换 %d 个 TikZ 为图片引用。",
                     flat_path, success_count)

    return results


def main():
    parser = argparse.ArgumentParser(
        description="批量渲染 TikZ/Standalone 图形为 SVG/PNG"
    )
    parser.add_argument("tex_dir",
                        help="LaTeX 项目目录")
    parser.add_argument("--flat-tex", default="flat.tex",
                        help="展平后的 tex 文件名 (默认: flat.tex)")
    parser.add_argument("--format", default=None, choices=["png", "svg"],
                        help="输出格式 (默认使用 config.yaml)")
    parser.add_argument("--dpi", type=int, default=None,
                        help="渲染 DPI (默认使用 config.yaml)")
    parser.add_argument("--workers", type=int, default=None,
                        help="并行线程数 (默认使用 config.yaml)")
    parser.add_argument("--config", default="config.yaml",
                        help="配置文件路径")
    args = parser.parse_args()

    config = load_config(args.config)
    setup_logging(config)

    # 命令行参数覆盖配置
    if args.format:
        config.setdefault("pipeline", {})["image_format"] = args.format
    if args.dpi:
        config.setdefault("pipeline", {})["tikz_dpi"] = args.dpi
    if args.workers:
        config.setdefault("pipeline", {})["concurrency"] = args.workers

    try:
        results = render_tikz(args.tex_dir, config, args.flat_tex)
        success = sum(1 for r in results if r["success"])
        total = len(results)
        print(f"✓ TikZ 渲染完成: {success}/{total} 成功")
        if total - success > 0:
            print(f"  警告: {total - success} 个块渲染失败，查看日志获取详情。")
    except Exception as e:
        logger.error("渲染失败: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
