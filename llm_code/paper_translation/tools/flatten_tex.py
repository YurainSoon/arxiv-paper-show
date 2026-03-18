#!/usr/bin/env python3
"""
flatten_tex.py — 展平 LaTeX：递归处理 \\input, \\include, 宏展开，合并为 flat.tex。

用法:
    python tools/flatten_tex.py <tex_dir> [--main main.tex] [--output flat.tex]

示例:
    python tools/flatten_tex.py workspace/2301.12345/
"""

import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# 将项目根目录加入 sys.path，确保跨模块导入正常
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import yaml

# ─── 日志配置 ───
logger = logging.getLogger("flatten_tex")

# ─── 正则模式 ───
# 匹配 \input{filename} 或 \input{filename.tex}
RE_INPUT = re.compile(
    r"(?<!%)\\input\s*\{([^}]+)\}", re.MULTILINE
)
# 匹配 \include{filename}
RE_INCLUDE = re.compile(
    r"(?<!%)\\include\s*\{([^}]+)\}", re.MULTILINE
)
# 匹配 \newcommand 定义（简单版本，用于宏展开）
RE_NEWCOMMAND = re.compile(
    r"\\(?:re)?newcommand\s*\{?(\\[a-zA-Z]+)\}?"  # 命令名
    r"(?:\s*\[(\d+)\])?"                            # 可选参数计数
    r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}",              # 定义体
    re.MULTILINE
)
# 匹配 \def\cmd{...}
RE_DEF = re.compile(
    r"\\def\s*(\\[a-zA-Z@]+)\s*(?:#(\d+))?\s*\{((?:[^{}]|\{[^{}]*\})*)\}",
    re.MULTILINE
)
# 匹配行注释
RE_COMMENT_LINE = re.compile(r"(?<!\\)%.*$", re.MULTILINE)


def load_config(config_path: str = "config.yaml") -> dict:
    """加载配置文件。"""
    config_file = Path(config_path)
    if not config_file.exists():
        return {}
    with open(config_file, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def setup_logging(config: dict) -> None:
    """初始化日志。"""
    log_cfg = config.get("logging", {})
    level = os.environ.get("LOG_LEVEL", log_cfg.get("level", "INFO")).upper()
    fmt = log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    logging.basicConfig(level=getattr(logging, level, logging.INFO),
                        format=fmt, handlers=[logging.StreamHandler(sys.stderr)])


def check_latexpand() -> bool:
    """检查 latexpand 是否可用。"""
    return shutil.which("latexpand") is not None


def flatten_with_latexpand(main_tex: Path, output_path: Path) -> bool:
    """
    使用 latexpand 工具展平 LaTeX 文件。

    Args:
        main_tex: 主 tex 文件路径
        output_path: 输出 flat.tex 路径

    Returns:
        bool: 成功返回 True
    """
    logger.info("使用 latexpand 展平: %s", main_tex)
    try:
        result = subprocess.run(
            ["latexpand", "--keep-comments", str(main_tex)],
            capture_output=True, text=True, check=True,
            cwd=str(main_tex.parent),
            timeout=120
        )
        output_path.write_text(result.stdout, encoding="utf-8")
        logger.info("latexpand 展平成功: %s", output_path)
        return True
    except FileNotFoundError:
        logger.warning("latexpand 不可用，回退到 Python 展平。")
        return False
    except subprocess.CalledProcessError as e:
        logger.warning("latexpand 执行失败: %s\nstderr: %s", e, e.stderr)
        return False
    except subprocess.TimeoutExpired:
        logger.warning("latexpand 执行超时。")
        return False


def resolve_tex_path(ref_name: str, base_dir: Path) -> Path:
    """
    解析 TeX 引用的文件路径。

    如果 ref_name 没有 .tex 后缀，自动添加。
    在 base_dir 下查找文件。

    Args:
        ref_name: \\input 或 \\include 中的文件名
        base_dir: 基准目录

    Returns:
        解析后的绝对路径
    """
    ref_name = ref_name.strip()
    # 移除可能的引号
    ref_name = ref_name.strip('"').strip("'")

    # 如果没有扩展名，添加 .tex
    if not os.path.splitext(ref_name)[1]:
        ref_name += ".tex"

    resolved = base_dir / ref_name
    return resolved


def expand_inputs(content: str, base_dir: Path, depth: int = 0,
                  visited: set = None, max_depth: int = 20) -> str:
    """
    递归展开 \\input{} 和 \\include{} 指令。

    Args:
        content: LaTeX 源码
        base_dir: 当前文件的父目录
        depth: 当前递归深度
        visited: 已访问文件集合（防环）
        max_depth: 最大递归深度

    Returns:
        展开后的 LaTeX 内容
    """
    if visited is None:
        visited = set()

    if depth > max_depth:
        logger.warning("递归深度超过 %d，停止展开。", max_depth)
        return content

    def replace_input(match: re.Match) -> str:
        ref_name = match.group(1)
        ref_path = resolve_tex_path(ref_name, base_dir)
        abs_path = ref_path.resolve()

        if abs_path in visited:
            logger.warning("检测到循环引用: %s, 跳过。", abs_path)
            return f"% [circular ref skipped: {ref_name}]"

        if not ref_path.exists():
            logger.warning("引用文件不存在: %s (从 %s)", ref_path, base_dir)
            return f"% [file not found: {ref_name}]"

        logger.debug("展开: %s (depth=%d)", ref_path, depth)
        visited.add(abs_path)

        try:
            sub_content = ref_path.read_text(encoding="utf-8", errors="replace")
            sub_dir = ref_path.parent
            # 递归展开子文件中的 \input
            expanded = expand_inputs(sub_content, sub_dir, depth + 1, visited, max_depth)
            return (
                f"\n% ─── BEGIN input: {ref_name} ───\n"
                f"{expanded}\n"
                f"% ─── END input: {ref_name} ───\n"
            )
        except Exception as e:
            logger.error("读取文件失败: %s: %s", ref_path, e)
            return f"% [error reading: {ref_name}: {e}]"

    # 先替换 \input，再替换 \include
    content = RE_INPUT.sub(replace_input, content)
    content = RE_INCLUDE.sub(replace_input, content)

    return content


def extract_macros(content: str) -> dict:
    """
    从 LaTeX 内容中提取 \\newcommand 和 \\def 定义的宏。

    Returns:
        dict: {宏名称: (参数个数, 定义体)}
    """
    macros = {}

    for match in RE_NEWCOMMAND.finditer(content):
        name = match.group(1)
        nargs = int(match.group(2)) if match.group(2) else 0
        body = match.group(3)
        macros[name] = (nargs, body)
        logger.debug("提取宏: %s [%d args] -> %s", name, nargs, body[:50])

    for match in RE_DEF.finditer(content):
        name = match.group(1)
        nargs = int(match.group(2)) if match.group(2) else 0
        body = match.group(3)
        if name not in macros:
            macros[name] = (nargs, body)
            logger.debug("提取 def: %s [%d args] -> %s", name, nargs, body[:50])

    return macros


# LaTeX 内置命令/常用命令名，不应被宏展开覆盖
_BUILTIN_LATEX_COMMANDS = {
    # 基本 LaTeX 命令
    r"\alpha", r"\beta", r"\gamma", r"\delta", r"\epsilon", r"\zeta",
    r"\eta", r"\theta", r"\iota", r"\kappa", r"\lambda", r"\mu",
    r"\nu", r"\xi", r"\pi", r"\rho", r"\sigma", r"\tau", r"\upsilon",
    r"\phi", r"\chi", r"\psi", r"\omega",
    r"\Gamma", r"\Delta", r"\Theta", r"\Lambda", r"\Xi", r"\Pi",
    r"\Sigma", r"\Upsilon", r"\Phi", r"\Psi", r"\Omega",
    # 数学字体命令
    r"\mathbb", r"\mathcal", r"\mathfrak", r"\mathrm", r"\mathbf",
    r"\mathsf", r"\mathit", r"\mathtt", r"\boldsymbol",
    # 格式命令
    r"\textbf", r"\textit", r"\textrm", r"\textsf", r"\texttt",
    r"\emph", r"\em", r"\bf", r"\it", r"\rm", r"\sf", r"\tt",
    # 尺寸/间距
    r"\small", r"\large", r"\Large", r"\LARGE", r"\huge", r"\Huge",
    r"\tiny", r"\scriptsize", r"\footnotesize", r"\normalsize",
    # 结构命令
    r"\item", r"\caption", r"\label", r"\ref", r"\cite", r"\par",
    r"\hline", r"\cline", r"\tilde",
    # 特殊符号
    r"\dag", r"\ddag", r"\S", r"\P", r"\copyright",
    # 表格/数组
    r"\arraystretch", r"\tabcolsep", r"\arrayrulewidth",
    # 文档结构
    r"\arabic", r"\roman", r"\Roman", r"\alph", r"\Alph",
    r"\the", r"\value", r"\stepcounter", r"\setcounter",
}


def _protect_definitions(content: str) -> tuple:
    r"""
    在宏展开之前，将 \newcommand / \renewcommand / \def 定义行
    临时替换为占位符，避免展开破坏定义本身。

    Returns:
        (处理后的内容, 占位符到原始行的映射)
    """
    placeholders = {}
    counter = [0]

    # 匹配完整的 \newcommand / \renewcommand 定义（支持嵌套大括号）
    re_def_line = re.compile(
        r"(\\(?:re)?newcommand\s*\{?\\[a-zA-Z]+\}?"
        r"(?:\s*\[\d+\])?"
        r"\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\})",
        re.MULTILINE
    )
    # 匹配 \def 定义
    re_def_cmd = re.compile(
        r"(\\def\s*\\[a-zA-Z@]+\s*(?:#\d)*\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\})",
        re.MULTILINE
    )

    def replace_with_placeholder(m):
        tag = f"%%__MACRODEF_{counter[0]}__%%"
        placeholders[tag] = m.group(0)
        counter[0] += 1
        return tag

    content = re_def_line.sub(replace_with_placeholder, content)
    content = re_def_cmd.sub(replace_with_placeholder, content)

    return content, placeholders


def _restore_definitions(content: str, placeholders: dict) -> str:
    """恢复被保护的宏定义。"""
    for tag, original in placeholders.items():
        content = content.replace(tag, original)
    return content


def expand_simple_macros(content: str, macros: dict, max_passes: int = 5) -> str:
    r"""
    对无参宏进行简单展开（多轮直到收敛）。

    仅展开 0 参数的宏，复杂宏保留原样让 Pandoc 处理。
    安全措施:
    - 不展开 LaTeX 内置命令
    - 不在 \newcommand / \renewcommand / \def 定义内展开

    Args:
        content: LaTeX 内容
        macros: 宏字典
        max_passes: 最大展开轮数

    Returns:
        展开后的内容
    """
    zero_arg_macros = {name: body for name, (nargs, body) in macros.items()
                       if nargs == 0}

    if not zero_arg_macros:
        return content

    # 过滤掉 LaTeX 内置命令，不对它们进行展开
    safe_macros = {}
    for name, body in zero_arg_macros.items():
        if name in _BUILTIN_LATEX_COMMANDS:
            logger.debug("跳过内置命令的展开: %s", name)
            continue
        # 跳过名字太短（如 \a, \b）容易误伤的宏
        if len(name) <= 2:  # e.g. \a, \b
            logger.debug("跳过过短命令的展开: %s", name)
            continue
        safe_macros[name] = body

    if not safe_macros:
        return content

    logger.info("将展开 %d 个安全的无参宏 (已跳过 %d 个内置/危险宏)",
                len(safe_macros), len(zero_arg_macros) - len(safe_macros))

    # 保护宏定义行不被展开
    content, placeholders = _protect_definitions(content)

    for pass_num in range(max_passes):
        original = content
        for name, body in safe_macros.items():
            # 使用 word boundary 避免部分替换
            # \cmd 后面不能跟字母
            pattern = re.escape(name) + r"(?![a-zA-Z@])"
            content = re.sub(pattern, lambda m, b=body: b, content)

        if content == original:
            logger.debug("宏展开在第 %d 轮收敛。", pass_num + 1)
            break
    else:
        logger.warning("宏展开未在 %d 轮内收敛。", max_passes)

    # 恢复被保护的定义
    content = _restore_definitions(content, placeholders)

    return content


def sanitize_for_pandoc(content: str) -> str:
    r"""
    清理 Pandoc 无法解析的 LaTeX 结构。

    处理:
    - \newcommand{\cmd{nested}}{...} 等嵌套大括号定义
    - \newcommand 中命令名不是合法 \cmd 的行（如宏展开残留）
    - \renewcommand{数字}{...} 等无效命令
    - \algrenewcommand 等 algorithm 包专用命令
    - 其他已知会导致 pandoc 崩溃的模式
    """
    changes = 0

    # 1) 移除 \newcommand / \renewcommand 中命令名部分包含嵌套 {} 的行
    #    例如: \newcommand{\arabic{algorithm}}{\arabic{algorithm}}
    pattern_nested_newcmd = re.compile(
        r"^\s*\\(?:re)?newcommand\s*\{\\[a-zA-Z]+\{[^}]*\}\}.*$",
        re.MULTILINE
    )
    content, n = pattern_nested_newcmd.subn(
        lambda m: f"% [sanitized] {m.group(0)}", content
    )
    changes += n

    # 1b) 移除 \newcommand / \renewcommand 中命令名不是 \cmd 格式的行
    #     例如: \newcommand{{\em (Left)}}{{\em (Left)}}  (宏展开残留)
    #     正常格式应为: \newcommand{\cmdname}... 或 \newcommand\cmdname...
    pattern_bad_newcmd = re.compile(
        r"^\s*\\(?:re)?newcommand\s*\{(?!\s*\\[a-zA-Z]).*$",
        re.MULTILINE
    )
    content, n = pattern_bad_newcmd.subn(
        lambda m: f"% [sanitized] {m.group(0)}", content
    )
    changes += n

    # 1c) 移除 \renewcommand{数字}{...} 等无效命令 (宏展开残留)
    #     例如: \renewcommand{1.2}{1.2}
    pattern_bad_renewcmd = re.compile(
        r"^\s*\\(?:re)?newcommand\s*\{[^\\}][^}]*\}.*$",
        re.MULTILINE
    )
    content, n = pattern_bad_renewcmd.subn(
        lambda m: f"% [sanitized] {m.group(0)}", content
    )
    changes += n

    # 2) 注释掉 \algrenewcommand / \algblock 等 algorithmicx 专用命令
    pattern_alg_cmds = re.compile(
        r"^\s*\\(algrenewcommand|algblock|algcblock|algsetblock|algloop|algtext|algsetlanguage)\b.*$",
        re.MULTILINE
    )
    content, n = pattern_alg_cmds.subn(
        lambda m: f"% [sanitized] {m.group(0)}", content
    )
    changes += n

    # 3) 移除 \makeatletter...\makeatother 块中的底层 TeX 定义
    #    这些通常是包内部实现，pandoc 不理解
    pattern_atblock = re.compile(
        r"\\makeatletter\s*\n((?:.*\n)*?)\\makeatother",
        re.MULTILINE
    )
    def sanitize_at_block(m):
        nonlocal changes
        block = m.group(1)
        # 如果块中包含 \def\@ 等底层定义，注释掉整个块
        if re.search(r"\\(?:def|let|catcode)\s*\\", block):
            changes += 1
            lines = block.strip().split("\n")
            commented = "\n".join(f"% [sanitized] {l}" for l in lines)
            return f"% [sanitized] \\makeatletter\n{commented}\n% [sanitized] \\makeatother"
        return m.group(0)

    content = pattern_atblock.sub(sanitize_at_block, content)

    if changes > 0:
        logger.info("Pandoc 兼容性清理: 注释掉 %d 处不兼容的 LaTeX 结构。", changes)

    return content


def flatten_tex(tex_dir: str, main_tex_name: str = None,
                output_name: str = "flat.tex",
                use_latexpand: bool = True,
                expand_macros: bool = True) -> Path:
    """
    展平 LaTeX 项目的主入口。

    Args:
        tex_dir: LaTeX 项目目录
        main_tex_name: 主 tex 文件名 (None 则自动检测)
        output_name: 输出文件名
        use_latexpand: 是否优先尝试 latexpand
        expand_macros: 是否展开简单宏

    Returns:
        输出 flat.tex 的路径
    """
    tex_dir_path = Path(tex_dir)
    if not tex_dir_path.is_dir():
        raise FileNotFoundError(f"目录不存在: {tex_dir}")

    # 查找主文件
    if main_tex_name:
        main_tex = tex_dir_path / main_tex_name
        if not main_tex.exists():
            raise FileNotFoundError(f"指定的主文件不存在: {main_tex}")
    else:
        # 使用 downloader 中的逻辑查找
        from tools.downloader import find_main_tex
        main_tex = find_main_tex(tex_dir_path)

    output_path = tex_dir_path / output_name
    logger.info("主文件: %s", main_tex)
    logger.info("输出: %s", output_path)

    # 策略1: 尝试 latexpand
    if use_latexpand and check_latexpand():
        if flatten_with_latexpand(main_tex, output_path):
            return output_path
        logger.info("latexpand 失败，回退到 Python 展平。")

    # 策略2: Python 正则递归展开
    logger.info("使用 Python 正则展开 \\input / \\include ...")
    content = main_tex.read_text(encoding="utf-8", errors="replace")
    visited = {main_tex.resolve()}
    content = expand_inputs(content, main_tex.parent, depth=0, visited=visited)

    # 可选：宏展开
    if expand_macros:
        logger.info("提取并展开简单宏...")
        macros = extract_macros(content)
        logger.info("共提取 %d 个宏定义。", len(macros))
        content = expand_simple_macros(content, macros)

    # 清理 Pandoc 无法解析的 LaTeX 命令
    content = sanitize_for_pandoc(content)

    # 写入输出
    output_path.write_text(content, encoding="utf-8")
    logger.info("展平完成: %s (%.2f KB)", output_path,
                output_path.stat().st_size / 1024)
    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="展平 LaTeX 文件：处理 \\input, \\include, 宏展开"
    )
    parser.add_argument("tex_dir",
                        help="LaTeX 项目目录 (如 workspace/2301.12345/)")
    parser.add_argument("--main", default=None,
                        help="主 tex 文件名 (默认自动检测)")
    parser.add_argument("--output", default="flat.tex",
                        help="输出文件名 (默认: flat.tex)")
    parser.add_argument("--no-latexpand", action="store_true",
                        help="不使用 latexpand")
    parser.add_argument("--no-macro-expand", action="store_true",
                        help="不展开宏")
    parser.add_argument("--config", default="config.yaml",
                        help="配置文件路径")
    args = parser.parse_args()

    config = load_config(args.config)
    setup_logging(config)

    try:
        result = flatten_tex(
            args.tex_dir,
            main_tex_name=args.main,
            output_name=args.output,
            use_latexpand=not args.no_latexpand,
            expand_macros=not args.no_macro_expand,
        )
        print(f"✓ 展平完成: {result}")
    except Exception as e:
        logger.error("展平失败: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
