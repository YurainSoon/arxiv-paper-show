#!/usr/bin/env python3
"""
test_postprocess.py — postprocess_md 模块测试。
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.postprocess_md import (
    clean_latex_remnants,
    clean_whitespace,
    fix_citations,
    fix_equation_numbering,
    fix_image_paths,
    fix_ref_crossref,
    inject_figure_labels,
    postprocess_markdown,
)


class TestFixRefCrossref:
    def test_simple_ref(self):
        text = r"See Figure \ref{fig:arch} for details."
        result = fix_ref_crossref(text)
        assert "@fig:arch" in result
        assert r"\ref" not in result

    def test_eqref(self):
        text = r"As shown in Equation \eqref{loss}."
        result = fix_ref_crossref(text)
        assert "@eq:loss" in result

    def test_eqref_with_prefix(self):
        text = r"See \eqref{eq:main}."
        result = fix_ref_crossref(text)
        assert "(@eq:main)" in result

    def test_autoref(self):
        text = r"\autoref{sec:methods}"
        result = fix_ref_crossref(text)
        assert "@sec:methods" in result

    def test_cref(self):
        text = r"\Cref{tab:results}"
        result = fix_ref_crossref(text)
        assert "@tab:results" in result

    def test_multiple_refs(self):
        text = r"See \ref{fig:a} and \ref{fig:b}."
        result = fix_ref_crossref(text)
        assert "@fig:a" in result
        assert "@fig:b" in result


class TestFixCitations:
    def test_single_cite(self):
        text = r"As shown by \cite{smith2023}."
        result = fix_citations(text)
        assert "[@smith2023]" in result

    def test_multi_cite(self):
        text = r"\cite{a,b,c}"
        result = fix_citations(text)
        assert "[@a; @b; @c]" in result

    def test_citep(self):
        text = r"\citep{jones2024}"
        result = fix_citations(text)
        assert "[@jones2024]" in result

    def test_citet(self):
        text = r"\citet{lee2022}"
        result = fix_citations(text)
        assert "@lee2022" in result
        assert "[" not in result  # citet 不加方括号


class TestFixEquationNumbering:
    def test_equation_env(self):
        text = r"\begin{equation}\label{eq:loss}L = \sum x_i\end{equation}"
        result = fix_equation_numbering(text)
        assert "$$" in result
        assert "{#eq:loss}" in result

    def test_equation_star(self):
        text = r"\begin{equation*}E = mc^2\end{equation*}"
        result = fix_equation_numbering(text)
        assert "$$E = mc^2$$" in result

    def test_align_env(self):
        text = r"\begin{align}a &= b \\ c &= d\end{align}"
        result = fix_equation_numbering(text)
        assert "aligned" in result
        assert "$$" in result


class TestInjectFigureLabels:
    def test_figure_with_label(self):
        text = r"![Architecture](media/fig1.png) \label{fig:arch}"
        result = inject_figure_labels(text)
        assert "{#fig:arch}" in result

    def test_figure_with_comment_label(self):
        text = "![Diagram](media/fig2.png)\n% \\label{fig:diagram}"
        result = inject_figure_labels(text)
        assert "{#fig:diagram}" in result


class TestFixImagePaths:
    def test_absolute_to_relative(self):
        text = "![img](/workspace/2301.12345/media/fig.png)"
        result = fix_image_paths(text)
        assert "media/fig.png" in result
        assert not result.startswith("![img](/")

    def test_already_relative(self):
        text = "![img](media/fig.png)"
        result = fix_image_paths(text)
        assert "media/fig.png" in result


class TestCleanLatexRemnants:
    def test_textbf(self):
        text = r"This is \textbf{bold} text."
        result = clean_latex_remnants(text)
        assert "**bold**" in result

    def test_textit(self):
        text = r"This is \textit{italic} text."
        result = clean_latex_remnants(text)
        assert "*italic*" in result

    def test_emph(self):
        text = r"\emph{emphasized}"
        result = clean_latex_remnants(text)
        assert "*emphasized*" in result

    def test_url(self):
        text = r"\url{https://example.com}"
        result = clean_latex_remnants(text)
        assert "[https://example.com](https://example.com)" in result

    def test_href(self):
        text = r"\href{https://arxiv.org}{arXiv}"
        result = clean_latex_remnants(text)
        assert "[arXiv](https://arxiv.org)" in result

    def test_maketitle(self):
        text = r"\maketitle"
        result = clean_latex_remnants(text)
        assert r"\maketitle" not in result

    def test_vspace(self):
        text = r"Before \vspace{1em} After"
        result = clean_latex_remnants(text)
        assert r"\vspace" not in result


class TestCleanWhitespace:
    def test_excessive_blank_lines(self):
        text = "Line 1\n\n\n\n\n\nLine 2"
        result = clean_whitespace(text)
        assert "\n\n\n\n" not in result

    def test_trailing_spaces(self):
        text = "Line with spaces   \nAnother line  "
        result = clean_whitespace(text)
        assert "   \n" not in result

    def test_ends_with_newline(self):
        text = "Content"
        result = clean_whitespace(text)
        assert result.endswith("\n")


class TestPostprocessMarkdown:
    def test_full_pipeline(self, tmp_path):
        md_file = tmp_path / "test.md"
        md_file.write_text(r"""# 测试论文

## 引言

如图 \ref{fig:arch} 所示，我们的模型 \cite{smith2023} 使用了
\textbf{Transformer} 架构。

$$E = mc^2$$

![架构图](media/arch.png) \label{fig:arch}

\begin{equation}\label{eq:loss}
L = \sum_{i} \ell(y_i)
\end{equation}

参见方程 \eqref{eq:loss}。




多余空行。
""")

        result = postprocess_markdown(str(md_file))
        content = result.read_text()

        # 检查交叉引用
        assert "@fig:arch" in content
        assert r"\ref" not in content

        # 检查引用
        assert "[@smith2023]" in content

        # 检查格式清理
        assert "**Transformer**" in content

        # 检查没有过多空行
        assert "\n\n\n\n" not in content
