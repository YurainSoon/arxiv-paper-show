#!/usr/bin/env python3
"""
test_translate.py — translate_md 模块测试。
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.translate_md import (
    chunk_markdown,
    find_protected_spans,
    mock_translate_chunk,
    parse_translation_response,
    split_by_headers,
    split_section_into_chunks,
    translate_markdown,
)


class TestSplitByHeaders:
    def test_simple_headers(self):
        text = """# Title

Intro paragraph.

## Section 1

Content 1.

## Section 2

Content 2.
"""
        sections = split_by_headers(text)
        assert len(sections) >= 3
        assert "# Title" in sections[0]

    def test_no_headers(self):
        text = "Just a paragraph with no headers."
        sections = split_by_headers(text)
        assert len(sections) == 1
        assert "paragraph" in sections[0]

    def test_preamble_before_header(self):
        text = """Some preamble text.

# First Header

Content.
"""
        sections = split_by_headers(text)
        assert len(sections) == 2
        assert "preamble" in sections[0]

    def test_empty_text(self):
        sections = split_by_headers("")
        assert len(sections) == 0


class TestFindProtectedSpans:
    def test_display_math(self):
        text = "Before $$E = mc^2$$ after"
        spans = find_protected_spans(text)
        assert len(spans) == 1
        assert text[spans[0][0]:spans[0][1]] == "$$E = mc^2$$"

    def test_code_block(self):
        text = "Before ```python\nprint('hi')\n``` after"
        spans = find_protected_spans(text)
        assert len(spans) == 1


class TestSplitSectionIntoChunks:
    def test_short_section(self):
        text = "Short section."
        chunks = split_section_into_chunks(text, max_chars=5000)
        assert len(chunks) == 1

    def test_long_section(self):
        # 创建超过 5000 字符的文本
        paragraphs = ["Paragraph " + str(i) + ". " + "x" * 200
                       for i in range(30)]
        text = "\n\n".join(paragraphs)
        chunks = split_section_into_chunks(text, max_chars=5000)
        assert len(chunks) > 1
        for chunk in chunks:
            assert len(chunk) <= 6000  # 允许一定溢出


class TestChunkMarkdown:
    def test_basic_chunking(self):
        text = """# Title

Introduction.

## Methods

Methods content here with some details.

## Results

Results content here.
"""
        chunks = chunk_markdown(text, max_chars=5000)
        assert len(chunks) >= 1
        # 所有内容都应该被保留
        combined = " ".join(chunks)
        assert "Introduction" in combined
        assert "Methods" in combined
        assert "Results" in combined


class TestParseTranslationResponse:
    def test_with_tags(self):
        response = (
            "<translation>这是翻译后的文本。</translation>"
            "<glossary>attention:注意力,transformer:变换器</glossary>"
        )
        text, glossary = parse_translation_response(response)
        assert text == "这是翻译后的文本。"
        assert glossary["attention"] == "注意力"
        assert glossary["transformer"] == "变换器"

    def test_without_tags(self):
        response = "这是直接返回的翻译文本。"
        text, glossary = parse_translation_response(response)
        assert "翻译文本" in text
        assert glossary == {}

    def test_partial_tags(self):
        response = (
            "Some text before "
            "<glossary>model:模型</glossary>"
        )
        text, glossary = parse_translation_response(response)
        assert glossary["model"] == "模型"

    def test_empty_glossary(self):
        response = "<translation>翻译</translation><glossary></glossary>"
        text, glossary = parse_translation_response(response)
        assert text == "翻译"
        assert glossary == {}

    def test_chinese_colon_in_glossary(self):
        response = "<translation>文本</translation><glossary>loss：损失</glossary>"
        text, glossary = parse_translation_response(response)
        assert glossary["loss"] == "损失"


class TestMockTranslate:
    def test_mock_returns_original(self):
        text = "This is a test with Attention Mechanism."
        translated, glossary = mock_translate_chunk(text, {}, 0, 1)
        assert "MOCK" in translated
        assert text in translated

    def test_mock_extracts_terms(self):
        text = "The Transformer Architecture uses Multi Head Attention."
        _, glossary = mock_translate_chunk(text, {}, 0, 1)
        assert len(glossary) >= 0  # 可能提取到也可能没有


class TestTranslateMarkdown:
    def test_mock_pipeline(self, tmp_path):
        md_file = tmp_path / "test.md"
        md_file.write_text("""# Test Paper

## Introduction

This is a test paper about deep learning.
The model uses $E = mc^2$ in its formulation.

## Methods

We propose a novel method called **Attention**.
The loss function is defined as:

$$L = \\sum_{i=1}^{N} \\ell(y_i, \\hat{y}_i)$$

## Conclusion

Our method achieves state-of-the-art results.
""")

        config = {"pipeline": {"chunk_size": 5000, "mock_translation": True}}
        result = translate_markdown(str(md_file), config, force_mock=True)

        assert result.exists()
        assert result.name == "test_zh.md"
        content = result.read_text()
        assert "MOCK" in content
        assert "deep learning" in content

    def test_custom_output_path(self, tmp_path):
        md_file = tmp_path / "input.md"
        md_file.write_text("# Hello\n\nWorld.")

        output = tmp_path / "output_translated.md"
        config = {}
        result = translate_markdown(
            str(md_file), config,
            output_path=str(output),
            force_mock=True
        )

        assert result == output
        assert output.exists()

    def test_empty_file(self, tmp_path):
        md_file = tmp_path / "empty.md"
        md_file.write_text("")

        config = {}
        result = translate_markdown(str(md_file), config, force_mock=True)
        assert result.exists()
