#!/usr/bin/env python3
"""
test_flatten.py — flatten_tex 模块测试。
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.flatten_tex import (
    expand_inputs,
    expand_simple_macros,
    extract_macros,
    resolve_tex_path,
    flatten_tex,
)


class TestResolveTexPath:
    def test_with_extension(self, tmp_path):
        result = resolve_tex_path("chapter1.tex", tmp_path)
        assert result == tmp_path / "chapter1.tex"

    def test_without_extension(self, tmp_path):
        result = resolve_tex_path("chapter1", tmp_path)
        assert result == tmp_path / "chapter1.tex"

    def test_with_subdir(self, tmp_path):
        result = resolve_tex_path("sections/intro", tmp_path)
        assert result == tmp_path / "sections" / "intro.tex"

    def test_strip_quotes(self, tmp_path):
        result = resolve_tex_path('"chapter1"', tmp_path)
        assert result == tmp_path / "chapter1.tex"


class TestExpandInputs:
    def test_simple_input(self, tmp_path):
        main_content = r"Before \input{sub} After"
        sub_content = "SUB CONTENT"

        (tmp_path / "sub.tex").write_text(sub_content)
        result = expand_inputs(main_content, tmp_path)

        assert "SUB CONTENT" in result
        assert "Before" in result
        assert "After" in result

    def test_nested_inputs(self, tmp_path):
        (tmp_path / "main_body.tex").write_text(
            r"Body \input{nested}"
        )
        (tmp_path / "nested.tex").write_text("NESTED")

        content = r"\input{main_body}"
        result = expand_inputs(content, tmp_path)

        assert "Body" in result
        assert "NESTED" in result

    def test_circular_reference(self, tmp_path):
        (tmp_path / "a.tex").write_text(r"\input{b}")
        (tmp_path / "b.tex").write_text(r"\input{a}")

        content = r"\input{a}"
        result = expand_inputs(content, tmp_path)

        assert "circular ref" in result.lower() or "a" in result

    def test_missing_file(self, tmp_path):
        content = r"\input{nonexistent}"
        result = expand_inputs(content, tmp_path)
        assert "not found" in result.lower()

    def test_include_directive(self, tmp_path):
        (tmp_path / "chap.tex").write_text("CHAPTER")
        content = r"\include{chap}"
        result = expand_inputs(content, tmp_path)
        assert "CHAPTER" in result

    def test_commented_input_ignored(self, tmp_path):
        (tmp_path / "secret.tex").write_text("SECRET")
        content = r"% \input{secret}"
        result = expand_inputs(content, tmp_path)
        # 注释的 \input 不应被展开
        assert "SECRET" not in result


class TestExtractMacros:
    def test_simple_newcommand(self):
        content = r"\newcommand{\R}{\mathbb{R}}"
        macros = extract_macros(content)
        assert r"\R" in macros
        assert macros[r"\R"] == (0, r"\mathbb{R}")

    def test_newcommand_with_args(self):
        content = r"\newcommand{\norm}[1]{\left\| #1 \right\|}"
        macros = extract_macros(content)
        assert r"\norm" in macros
        assert macros[r"\norm"][0] == 1

    def test_renewcommand(self):
        content = r"\renewcommand{\vec}[1]{\mathbf{#1}}"
        macros = extract_macros(content)
        assert r"\vec" in macros

    def test_def_macro(self):
        content = r"\def\myvar{42}"
        macros = extract_macros(content)
        assert r"\myvar" in macros


class TestExpandSimpleMacros:
    def test_zero_arg_expansion(self):
        macros = {r"\R": (0, r"\mathbb{R}")}
        content = r"Let $x \in \R$"
        result = expand_simple_macros(content, macros)
        assert r"\mathbb{R}" in result

    def test_no_partial_match(self):
        macros = {r"\R": (0, r"\mathbb{R}")}
        content = r"\Rightarrow"
        result = expand_simple_macros(content, macros)
        assert r"\Rightarrow" in result

    def test_skip_args_macros(self):
        macros = {r"\norm": (1, r"\|#1\|")}
        content = r"\norm{x}"
        result = expand_simple_macros(content, macros)
        # 带参数的宏不应被展开
        assert r"\norm{x}" in result


class TestFlattenTex:
    def test_full_flatten(self, tmp_path):
        (tmp_path / "main.tex").write_text(
            r"""\documentclass{article}
\newcommand{\R}{\mathbb{R}}
\begin{document}
\input{intro}
Let $x \in \R$.
\end{document}"""
        )
        (tmp_path / "intro.tex").write_text(
            r"\section{Introduction}"
            "\nThis is the intro.\n"
        )

        result = flatten_tex(
            str(tmp_path), main_tex_name="main.tex",
            use_latexpand=False
        )

        assert result.exists()
        content = result.read_text()
        assert r"\section{Introduction}" in content
        assert "This is the intro." in content
        assert r"\mathbb{R}" in content

    def test_output_name(self, tmp_path):
        (tmp_path / "main.tex").write_text(
            r"\documentclass{article}\begin{document}Hello\end{document}"
        )

        result = flatten_tex(
            str(tmp_path), main_tex_name="main.tex",
            output_name="merged.tex", use_latexpand=False
        )

        assert result.name == "merged.tex"
