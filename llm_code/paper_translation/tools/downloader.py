#!/usr/bin/env python3
"""
downloader.py — 根据 arXiv ID 下载 .tar.gz 源码并解压到工作目录。

用法:
    python tools/downloader.py <arxiv_id> [--config config.yaml] [--output-dir workspace]

示例:
    python tools/downloader.py 2301.12345
"""

import argparse
import logging
import os
import shutil
import sys
import tarfile
import time
import gzip
from pathlib import Path

import requests
import yaml

# ─── 日志配置 ───
logger = logging.getLogger("downloader")


def load_config(config_path: str = "config.yaml") -> dict:
    """加载 YAML 配置文件。"""
    config_file = Path(config_path)
    if not config_file.exists():
        logger.warning("配置文件 %s 不存在，使用默认配置。", config_path)
        return {}
    with open(config_file, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def setup_logging(config: dict) -> None:
    """根据配置初始化日志。"""
    log_cfg = config.get("logging", {})
    level = os.environ.get("LOG_LEVEL", log_cfg.get("level", "INFO")).upper()
    fmt = log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    log_file = log_cfg.get("file")

    handlers = [logging.StreamHandler(sys.stderr)]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logging.basicConfig(level=getattr(logging, level, logging.INFO),
                        format=fmt, handlers=handlers)


def build_arxiv_url(arxiv_id: str) -> str:
    """构造 arXiv 源码下载 URL。"""
    # 清理可能的前缀
    arxiv_id = arxiv_id.strip()
    if arxiv_id.lower().startswith("arxiv:"):
        arxiv_id = arxiv_id[6:]
    return f"https://arxiv.org/src/{arxiv_id}"


def download_source(arxiv_id: str, output_dir: str, config: dict) -> Path:
    """
    下载 arXiv 源码压缩包。

    Args:
        arxiv_id: arXiv 论文 ID (如 2301.12345)
        output_dir: 工作目录路径
        config: 全局配置字典

    Returns:
        下载文件的路径

    Raises:
        RuntimeError: 下载失败
    """
    dl_cfg = config.get("download", {})
    user_agent = dl_cfg.get(
        "user_agent",
        "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0 paper_translation/1.0"
    )
    max_retries = dl_cfg.get("max_retries", 3)
    retry_delay = dl_cfg.get("retry_delay", 5)
    timeout = dl_cfg.get("download_timeout", 60)

    url = build_arxiv_url(arxiv_id)
    dest_dir = Path(output_dir) / arxiv_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / f"{arxiv_id}.tar.gz"

    headers = {
        "User-Agent": user_agent,
        "Accept": "application/x-eprint-tar, application/x-eprint, */*",
    }

    logger.info("开始下载 arXiv 源码: %s", url)
    logger.info("目标路径: %s", dest_file)

    last_exception = None
    for attempt in range(1, max_retries + 1):
        try:
            logger.info("下载尝试 %d/%d ...", attempt, max_retries)
            response = requests.get(url, headers=headers, timeout=timeout, stream=True)
            response.raise_for_status()

            # 写入文件
            total_size = int(response.headers.get("content-length", 0))
            downloaded = 0
            with open(dest_file, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)

            if total_size > 0:
                logger.info("下载完成: %.2f MB", downloaded / (1024 * 1024))
            else:
                logger.info("下载完成: %d bytes", downloaded)

            return dest_file

        except requests.exceptions.HTTPError as e:
            last_exception = e
            if e.response is not None and e.response.status_code == 404:
                raise RuntimeError(
                    f"arXiv ID '{arxiv_id}' 未找到 (HTTP 404)。请检查 ID 是否正确。"
                ) from e
            logger.warning("HTTP 错误: %s", e)
        except requests.exceptions.ConnectionError as e:
            last_exception = e
            logger.warning("连接错误: %s", e)
        except requests.exceptions.Timeout as e:
            last_exception = e
            logger.warning("请求超时: %s", e)
        except requests.exceptions.RequestException as e:
            last_exception = e
            logger.warning("请求异常: %s", e)

        if attempt < max_retries:
            logger.info("等待 %d 秒后重试...", retry_delay)
            time.sleep(retry_delay)

    raise RuntimeError(
        f"下载失败：已重试 {max_retries} 次。最后错误: {last_exception}"
    )


def extract_source(archive_path: Path, dest_dir: Path) -> Path:
    """
    解压源码压缩包。

    支持 .tar.gz 格式。如果下载的是单个 .tex 文件（gzip 压缩），
    也能正确处理。

    Args:
        archive_path: 压缩包路径
        dest_dir: 解压目标目录

    Returns:
        解压后的目录路径
    """
    logger.info("正在解压: %s -> %s", archive_path, dest_dir)

    # 尝试作为 tar.gz 解压
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            # 安全检查：防止路径遍历攻击
            for member in tar.getmembers():
                member_path = os.path.join(dest_dir, member.name)
                abs_dest = os.path.abspath(dest_dir)
                abs_member = os.path.abspath(member_path)
                if not abs_member.startswith(abs_dest):
                    raise RuntimeError(
                        f"不安全的路径: {member.name} 尝试遍历到 {abs_member}"
                    )
            tar.extractall(path=dest_dir)
            logger.info("tar.gz 解压完成，共 %d 个文件。", len(tar.getmembers()))
            return dest_dir
    except tarfile.TarError:
        logger.info("非标准 tar.gz，尝试作为 gzip 单文件处理...")

    # 回退：可能是 gzip 压缩的单个 .tex 文件
    try:
        with gzip.open(archive_path, "rb") as gz_f:
            content = gz_f.read()
        # 假定为 .tex 文件
        single_tex = dest_dir / "main.tex"
        with open(single_tex, "wb") as f:
            f.write(content)
        logger.info("单文件解压完成: %s", single_tex)
        return dest_dir
    except Exception as e:
        raise RuntimeError(f"无法解压文件 {archive_path}: {e}") from e


def find_main_tex(tex_dir: Path) -> Path:
    """
    在解压目录中查找主 .tex 文件。

    查找策略:
    1. 包含 \\documentclass 的 .tex 文件
    2. 名为 main.tex 或 paper.tex 的文件
    3. 目录中唯一的 .tex 文件
    """
    tex_files = list(tex_dir.rglob("*.tex"))
    if not tex_files:
        raise FileNotFoundError(f"在 {tex_dir} 中未找到任何 .tex 文件")

    # 策略1: 查找包含 \documentclass 的文件
    candidates = []
    for tex_file in tex_files:
        try:
            content = tex_file.read_text(encoding="utf-8", errors="ignore")
            if r"\documentclass" in content:
                candidates.append(tex_file)
        except Exception:
            continue

    if len(candidates) == 1:
        logger.info("找到主文件 (documentclass): %s", candidates[0])
        return candidates[0]

    # 策略2: 优先选择常见名称
    preferred_names = ["main.tex", "paper.tex", "manuscript.tex", "article.tex"]
    for name in preferred_names:
        for c in (candidates or tex_files):
            if c.name.lower() == name:
                logger.info("找到主文件 (preferred name): %s", c)
                return c

    # 策略3: 返回第一个 candidate 或第一个 tex_file
    result = candidates[0] if candidates else tex_files[0]
    logger.info("推断主文件: %s", result)
    return result


def build_arxiv_pdf_url(arxiv_id: str) -> str:
    """构造 arXiv PDF 下载 URL。"""
    arxiv_id = arxiv_id.strip()
    if arxiv_id.lower().startswith("arxiv:"):
        arxiv_id = arxiv_id[6:]
    return f"https://arxiv.org/pdf/{arxiv_id}"


def download_pdf(arxiv_id: str, output_dir: str, config: dict) -> Path:
    """
    下载 arXiv 论文的 PDF 文件。

    Args:
        arxiv_id: arXiv 论文 ID (如 2301.12345)
        output_dir: 工作目录路径
        config: 全局配置字典

    Returns:
        下载的 PDF 文件路径

    Raises:
        RuntimeError: 下载失败
    """
    dl_cfg = config.get("download", {})
    user_agent = dl_cfg.get(
        "user_agent",
        "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0 paper_translation/1.0"
    )
    max_retries = dl_cfg.get("max_retries", 3)
    retry_delay = dl_cfg.get("retry_delay", 5)
    timeout = dl_cfg.get("download_timeout", 60)

    url = build_arxiv_pdf_url(arxiv_id)
    dest_dir = Path(output_dir) / arxiv_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / f"{arxiv_id}.pdf"

    headers = {
        "User-Agent": user_agent,
        "Accept": "application/pdf, */*",
    }

    logger.info("开始下载 arXiv PDF: %s", url)
    logger.info("目标路径: %s", dest_file)

    last_exception = None
    for attempt in range(1, max_retries + 1):
        try:
            logger.info("PDF 下载尝试 %d/%d ...", attempt, max_retries)
            response = requests.get(url, headers=headers, timeout=timeout, stream=True)
            response.raise_for_status()

            total_size = int(response.headers.get("content-length", 0))
            downloaded = 0
            with open(dest_file, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)

            if total_size > 0:
                logger.info("PDF 下载完成: %.2f MB", downloaded / (1024 * 1024))
            else:
                logger.info("PDF 下载完成: %d bytes", downloaded)

            return dest_file

        except requests.exceptions.HTTPError as e:
            last_exception = e
            if e.response is not None and e.response.status_code == 404:
                logger.warning("PDF 未找到 (HTTP 404)，跳过 PDF 下载。")
                return None
            logger.warning("PDF 下载 HTTP 错误: %s", e)
        except requests.exceptions.RequestException as e:
            last_exception = e
            logger.warning("PDF 下载请求异常: %s", e)

        if attempt < max_retries:
            logger.info("等待 %d 秒后重试...", retry_delay)
            time.sleep(retry_delay)

    logger.warning("PDF 下载失败：已重试 %d 次。最后错误: %s", max_retries, last_exception)
    return None


def download_and_extract(arxiv_id: str, config: dict) -> dict:
    """
    完整的下载与解压流程。

    Args:
        arxiv_id: arXiv 论文 ID
        config: 全局配置

    Returns:
        dict: {
            "arxiv_id": str,
            "work_dir": Path,      # 工作目录
            "main_tex": Path,      # 主 tex 文件
            "archive": Path,       # 压缩包路径
            "pdf_path": Path,      # PDF 文件路径 (可能为 None)
        }
    """
    workspace = config.get("pipeline", {}).get("workspace_dir", "workspace")
    archive_path = download_source(arxiv_id, workspace, config)
    dest_dir = archive_path.parent
    extract_source(archive_path, dest_dir)
    main_tex = find_main_tex(dest_dir)

    # 下载 PDF
    pdf_path = download_pdf(arxiv_id, workspace, config)

    result = {
        "arxiv_id": arxiv_id,
        "work_dir": dest_dir,
        "main_tex": main_tex,
        "archive": archive_path,
        "pdf_path": pdf_path,
    }
    logger.info("下载与解压完成: %s", result)
    return result


def main():
    parser = argparse.ArgumentParser(
        description="下载 arXiv LaTeX 源码并解压"
    )
    parser.add_argument("arxiv_id", help="arXiv 论文 ID (如 2301.12345)")
    parser.add_argument("--config", default="config.yaml",
                        help="配置文件路径 (默认: config.yaml)")
    parser.add_argument("--output-dir", default=None,
                        help="覆盖工作目录 (默认使用 config.yaml 中的 workspace_dir)")
    args = parser.parse_args()

    config = load_config(args.config)
    setup_logging(config)

    if args.output_dir:
        config.setdefault("pipeline", {})["workspace_dir"] = args.output_dir

    try:
        result = download_and_extract(args.arxiv_id, config)
        print(f"✓ 下载完成: {result['work_dir']}")
        print(f"  主文件: {result['main_tex']}")
    except Exception as e:
        logger.error("下载失败: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
