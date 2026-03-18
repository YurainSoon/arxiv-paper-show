#!/usr/bin/env python3
"""
test_downloader.py — downloader 模块测试。
"""

import os
import sys
import tempfile
import tarfile
from pathlib import Path
from unittest import mock

import pytest

# 将 tools 加入 path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.downloader import (
    build_arxiv_url,
    download_source,
    extract_source,
    find_main_tex,
    load_config,
)


class TestBuildArxivUrl:
    def test_simple_id(self):
        url = build_arxiv_url("2301.12345")
        assert url == "https://arxiv.org/src/2301.12345"

    def test_with_prefix(self):
        url = build_arxiv_url("arxiv:2301.12345")
        assert url == "https://arxiv.org/src/2301.12345"

    def test_with_whitespace(self):
        url = build_arxiv_url("  2301.12345  ")
        assert url == "https://arxiv.org/src/2301.12345"

    def test_old_format(self):
        url = build_arxiv_url("hep-ph/0601234")
        assert url == "https://arxiv.org/src/hep-ph/0601234"


class TestExtractSource:
    def test_extract_tar_gz(self, tmp_path):
        # 创建模拟 tar.gz
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "main.tex").write_text(r"\documentclass{article}")
        (src_dir / "chapter1.tex").write_text(r"\section{Intro}")

        archive = tmp_path / "test.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(src_dir / "main.tex", arcname="main.tex")
            tar.add(src_dir / "chapter1.tex", arcname="chapter1.tex")

        dest = tmp_path / "dest"
        dest.mkdir()
        extract_source(archive, dest)

        assert (dest / "main.tex").exists()
        assert (dest / "chapter1.tex").exists()

    def test_extract_gzip_single(self, tmp_path):
        import gzip

        content = rb"\documentclass{article}\begin{document}Hello\end{document}"
        archive = tmp_path / "test.tar.gz"
        with gzip.open(archive, "wb") as f:
            f.write(content)

        dest = tmp_path / "dest"
        dest.mkdir()
        extract_source(archive, dest)

        assert (dest / "main.tex").exists()
        assert (dest / "main.tex").read_bytes() == content


class TestFindMainTex:
    def test_single_documentclass(self, tmp_path):
        (tmp_path / "paper.tex").write_text(
            r"\documentclass{article}\begin{document}\end{document}"
        )
        result = find_main_tex(tmp_path)
        assert result.name == "paper.tex"

    def test_prefer_main_tex(self, tmp_path):
        (tmp_path / "main.tex").write_text(
            r"\documentclass{article}\begin{document}\end{document}"
        )
        (tmp_path / "section1.tex").write_text(
            r"\documentclass{article}\begin{document}\end{document}"
        )
        result = find_main_tex(tmp_path)
        assert result.name == "main.tex"

    def test_no_tex_files(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            find_main_tex(tmp_path)

    def test_no_documentclass(self, tmp_path):
        (tmp_path / "notes.tex").write_text(r"\section{Notes}")
        result = find_main_tex(tmp_path)
        assert result.name == "notes.tex"


class TestLoadConfig:
    def test_missing_config(self, tmp_path):
        result = load_config(str(tmp_path / "nonexistent.yaml"))
        assert result == {}

    def test_valid_config(self, tmp_path):
        cfg_path = tmp_path / "test_config.yaml"
        cfg_path.write_text("llm:\n  api_key: test123\n")
        result = load_config(str(cfg_path))
        assert result["llm"]["api_key"] == "test123"


class TestDownloadSource:
    @mock.patch("tools.downloader.requests.get")
    def test_successful_download(self, mock_get, tmp_path):
        # 创建模拟响应
        mock_response = mock.Mock()
        mock_response.status_code = 200
        mock_response.headers = {"content-length": "100"}
        mock_response.iter_content = mock.Mock(return_value=[b"fake data"])
        mock_response.raise_for_status = mock.Mock()
        mock_get.return_value = mock_response

        config = {"download": {"max_retries": 1, "retry_delay": 0}}
        result = download_source("2301.12345", str(tmp_path), config)

        assert result.exists()
        assert result.name == "2301.12345.tar.gz"

    @mock.patch("tools.downloader.requests.get")
    def test_404_error(self, mock_get, tmp_path):
        mock_response = mock.Mock()
        mock_response.status_code = 404
        mock_response.raise_for_status.side_effect = __import__(
            "requests"
        ).exceptions.HTTPError(response=mock_response)
        mock_get.return_value = mock_response

        config = {"download": {"max_retries": 1, "retry_delay": 0}}
        with pytest.raises(RuntimeError, match="未找到"):
            download_source("0000.00000", str(tmp_path), config)

    @mock.patch("tools.downloader.requests.get")
    def test_retry_on_connection_error(self, mock_get, tmp_path):
        from requests.exceptions import ConnectionError as ReqConnectionError

        # 第一次失败，第二次成功
        mock_response_ok = mock.Mock()
        mock_response_ok.status_code = 200
        mock_response_ok.headers = {"content-length": "50"}
        mock_response_ok.iter_content = mock.Mock(return_value=[b"data"])
        mock_response_ok.raise_for_status = mock.Mock()

        mock_get.side_effect = [
            ReqConnectionError("conn error"),
            mock_response_ok,
        ]

        config = {"download": {"max_retries": 2, "retry_delay": 0}}
        result = download_source("2301.12345", str(tmp_path), config)
        assert result.exists()
        assert mock_get.call_count == 2
