#!/usr/bin/env python3
"""
tex_parser.py — LaTeX 文档解析和结构提取

功能：
1. 展平 LaTeX 文件（处理 \input, \include）
2. 提取文档结构（section, subsection 等）
3. 提取标题、作者、摘要、introduction、method 等关键部分
"""

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional, List, Dict, Tuple
from dataclasses import dataclass, field

logger = logging.getLogger("tex_parser")


# ─── 正则模式 ───
RE_INPUT = re.compile(r"(?<!%)\\input\s*\{([^}]+)\}", re.MULTILINE)
RE_INCLUDE = re.compile(r"(?<!%)\\include\s*\{([^}]+)\}", re.MULTILINE)

# 匹配标题 - 需要排除注释行
RE_TITLE = re.compile(r"\\title\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.DOTALL)

# 匹配作者（支持多种格式）- 需要排除注释行
RE_AUTHOR = re.compile(r"\\author\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}", re.DOTALL)

# 匹配摘要
RE_ABSTRACT = re.compile(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", re.DOTALL)

# 匹配 section 结构
RE_SECTION = re.compile(
    r"\\(section|subsection|subsubsection|paragraph)\s*(?:\*?)\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}",
    re.MULTILINE
)

# 匹配注释行（整行被注释）
RE_COMMENT_LINE = re.compile(r"^\s*%.*$", re.MULTILINE)

# 匹配行内注释
RE_COMMENT = re.compile(r"(?<!\\)%.*$", re.MULTILINE)

# 匹配机构/单位信息的多种模式
RE_AFFILIATION_PATTERNS = [
    # \affiliation{...}
    re.compile(r"\\affiliation\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.DOTALL),
    # \institute{...}
    re.compile(r"\\institute\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.DOTALL),
    # \address{...}
    re.compile(r"\\address\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.DOTALL),
    # \institution{...}
    re.compile(r"\\institution\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.DOTALL),
]


@dataclass
class Section:
    """文档章节"""
    level: str          # section, subsection, subsubsection, paragraph
    title: str          # 章节标题
    content: str        # 章节内容
    start_pos: int      # 在文本中的起始位置
    end_pos: int        # 在文本中的结束位置
    subsections: List["Section"] = field(default_factory=list)


@dataclass
class PaperStructure:
    """论文结构化信息"""
    title: str = ""
    authors: List[str] = field(default_factory=list)
    affiliations: List[str] = field(default_factory=list)  # 作者单位/机构
    abstract: str = ""
    sections: List[Section] = field(default_factory=list)
    raw_content: str = ""  # 完整的展平后内容
    
    def get_introduction(self) -> Optional[str]:
        """获取 Introduction 部分内容"""
        for section in self.sections:
            if self._is_introduction(section.title):
                return section.content
        return None
    
    def get_method_sections(self) -> List[Section]:
        """获取方法部分的所有 section"""
        method_sections = []
        for section in self.sections:
            if self._is_method(section.title):
                method_sections.append(section)
        return method_sections
    
    def get_section_titles(self) -> List[str]:
        """获取所有章节标题列表"""
        titles = []
        for section in self.sections:
            titles.append(f"{section.level}: {section.title}")
            for sub in section.subsections:
                titles.append(f"  {sub.level}: {sub.title}")
        return titles
    
    @staticmethod
    def _is_introduction(title: str) -> bool:
        """判断是否为 Introduction 部分"""
        title_lower = title.lower().strip()
        return title_lower in ["introduction", "1. introduction", "i. introduction"] or \
               title_lower.startswith("introduction")
    
    @staticmethod
    def _is_method(title: str) -> bool:
        """判断是否为方法部分"""
        title_lower = title.lower().strip()
        keywords = [
            "method", "approach", "model", "methodology", "proposed",
            "framework", "architecture", "system", "technique",
            "our approach", "our method", "our model",
        ]
        return any(kw in title_lower for kw in keywords)


class TexParser:
    """LaTeX 文档解析器"""
    
    def __init__(self, max_depth: int = 20):
        """
        初始化解析器
        
        Args:
            max_depth: 最大递归展开深度
        """
        self.max_depth = max_depth
    
    def parse(self, tex_path: Path, flatten: bool = True) -> PaperStructure:
        """
        解析 LaTeX 文档
        
        Args:
            tex_path: 主 tex 文件路径
            flatten: 是否展平（处理 \input, \include）
            
        Returns:
            PaperStructure: 解析后的结构化信息
        """
        # logger.info("开始解析 LaTeX 文档: %s", tex_path)
        
        # 读取内容
        content = tex_path.read_text(encoding="utf-8", errors="replace")
        
        # 展平
        if flatten:
            content = self._flatten_tex(content, tex_path.parent)
        
        # 提取结构
        structure = self._extract_structure(content)
        structure.raw_content = content
        
        # logger.info("解析完成: title=%s, sections=%d",
        #             structure.title[:50] if structure.title else "N/A",
        #             len(structure.sections))
        
        return structure
    
    def _flatten_tex(self, content: str, base_dir: Path, 
                     depth: int = 0, visited: set = None) -> str:
        """
        递归展平 LaTeX 文件
        
        处理 \input{} 和 \include{} 指令
        """
        if visited is None:
            visited = set()
        
        if depth > self.max_depth:
            # logger.warning("递归深度超过 %d，停止展开。", self.max_depth)
            return content
        
        def replace_input(match: re.Match) -> str:
            ref_name = match.group(1).strip()
            
            # 处理文件路径
            if not ref_name.endswith(".tex"):
                ref_name += ".tex"
            
            ref_path = base_dir / ref_name
            abs_path = ref_path.resolve()
            
            if abs_path in visited:
                # logger.warning("检测到循环引用: %s, 跳过。", abs_path)
                return f"% [circular ref skipped: {ref_name}]"
            
            if not ref_path.exists():
                # logger.warning("引用文件不存在: %s", ref_path)
                return f"% [file not found: {ref_name}]"
            
            # logger.debug("展开: %s (depth=%d)", ref_path, depth)
            visited.add(abs_path)
            
            try:
                sub_content = ref_path.read_text(encoding="utf-8", errors="replace")
                sub_dir = ref_path.parent
                expanded = self._flatten_tex(sub_content, sub_dir, depth + 1, visited)
                return f"\n% ─── BEGIN input: {ref_name} ───\n{expanded}\n% ─── END input: {ref_name} ───\n"
            except Exception as e:
                logger.error("读取文件失败: %s: %s", ref_path, e)
                return f"% [error reading: {ref_name}]"
        
        content = RE_INPUT.sub(replace_input, content)
        content = RE_INCLUDE.sub(replace_input, content)
        
        return content
    
    def _extract_structure(self, content: str) -> PaperStructure:
        """从 LaTeX 内容中提取结构化信息"""
        structure = PaperStructure()
        
        # 先移除注释行，避免匹配到注释中的内容
        content_no_comments = self._remove_comment_lines(content)
        
        # 提取标题（取最后一个匹配，因为 LaTeX 会渲染最后一个）
        structure.title = self._extract_title(content_no_comments)
        # logger.info("提取到标题: %s", structure.title[:80] if structure.title else "N/A")
        
        # 提取作者（取最后一个匹配）
        structure.authors = self._extract_authors(content_no_comments)
        # logger.info("提取到作者: %s", structure.authors[:5] if structure.authors else "N/A")
        
        # 提取作者单位
        structure.affiliations = self._extract_affiliations(content_no_comments)
        # logger.info("提取到单位: %s", structure.affiliations[:3] if structure.affiliations else "N/A")
        
        # 提取摘要
        structure.abstract = self._extract_abstract(content_no_comments)
        # logger.info("提取到摘要: %d 字符", len(structure.abstract))
        
        # 提取章节结构（这里用原始内容，因为需要位置信息）
        structure.sections = self._extract_sections(content)
        # logger.info("提取到章节: %d 个顶级 section", len(structure.sections))
        
        return structure
    
    def _remove_comment_lines(self, content: str) -> str:
        """移除完整的注释行，保留非注释内容"""
        # 逐行处理，移除以 % 开头的整行（考虑缩进）
        lines = content.split('\n')
        filtered_lines = []
        for line in lines:
            stripped = line.lstrip()
            # 如果这一行不是以 % 开头，就保留
            if not stripped.startswith('%'):
                filtered_lines.append(line)
        return '\n'.join(filtered_lines)
    
    def _extract_title(self, content: str) -> str:
        """
        提取论文标题
        
        注意：取最后一个匹配，因为 LaTeX 会渲染最后一个 \\title 命令
        """
        matches = list(RE_TITLE.finditer(content))
        if matches:
            # 取最后一个匹配
            last_match = matches[-1]
            title = last_match.group(1)
            # 清理 LaTeX 命令
            title = self._clean_latex(title)
            return title.strip()
        return ""
    
    def _extract_authors(self, content: str) -> List[str]:
        """
        提取作者列表
        
        注意：取最后一个匹配，因为 LaTeX 会渲染最后一个 \\author 命令
        """
        matches = list(RE_AUTHOR.finditer(content))
        if not matches:
            return []
        
        # 取最后一个匹配
        last_match = matches[-1]
        author_block = last_match.group(1)
        # 清理并拆分作者
        author_block = self._clean_latex(author_block)
        
        # 尝试多种分隔符
        authors = []
        if "\\and" in author_block or "\\AND" in author_block:
            # 按 \and 分隔
            parts = re.split(r"\\(?:and|AND)", author_block)
            authors = [p.strip() for p in parts if p.strip()]
        elif "," in author_block:
            authors = [a.strip() for a in author_block.split(",") if a.strip()]
        else:
            authors = [author_block.strip()] if author_block.strip() else []
        
        # 进一步清理每个作者名
        cleaned = []
        for author in authors:
            # 移除机构信息（通常在 \\ 或换行后）
            author = re.split(r"\\\\|\n", author)[0]
            author = self._clean_latex(author)
            # 移除上标标记 {1}, {2}, {*} 等
            author = re.sub(r"\{[\d,*†‡§]+\}", "", author)
            # 移除尺寸标记 [4pt] 等
            author = re.sub(r"\[\d+(?:pt|em|mm|cm)?\]", "", author)
            # 清理多余空白
            author = re.sub(r"\s+", " ", author).strip()
            if author:
                cleaned.append(author)
        
        return cleaned
    
    def _extract_affiliations(self, content: str) -> List[str]:
        """
        增强版：提取作者单位/机构信息
        """
        affiliations = []
        
        # 1. 尝试标准模式 (\affiliation, \affil, \institute 等)
        # 建议在常量中增加 RE_AFFILIATION_PATTERNS = [re.compile(r'\\(?:affil|affiliation|institute|address)\s*\{([\s\S]*?)\}')]
        for pattern in RE_AFFILIATION_PATTERNS:
            matches = pattern.finditer(content)
            for match in matches:
                raw_text = match.group(1)
                # 处理可能存在的多个单位（有些模板在 \affil 里用 \and 或 \\ 分隔）
                parts = re.split(r'\\(?:and|AND|\\)', raw_text)
                for p in parts:
                    cleaned = self._clean_affiliation(p)
                    if cleaned and cleaned not in affiliations:
                        affiliations.append(cleaned)
        
        # 2. 如果没找够，从 \author 块中深度挖掘
        if not affiliations:
            matches = list(RE_AUTHOR.finditer(content))
            if matches:
                author_block = matches[-1].group(1)
                # 将 \author 块按常见分隔符切开
                # 注意：这里不仅切 \\，还要注意某些模板用的 \thanks 或 \footnote
                parts = re.split(r'\\\\|\n|\\and|\\AND', author_block)
                
                for part in parts:
                    # 如果该行包含机构关键词，大概率就是单位
                    if self._is_likely_affiliation(part):
                        cleaned = self._clean_affiliation(part)
                        if cleaned and cleaned not in affiliations:
                            affiliations.append(cleaned)
        
        return affiliations

    def _is_likely_affiliation(self, text: str) -> bool:
        """判断字符串是否像一个机构单位"""
        keywords = [
            'university', 'institute', 'college', 'lab', 'center', 'dept', 
            'school', 'inc.', 'corp', 'google', 'amazon', 'microsoft', 'meta',
            'research', 'academy', 'technology', 'hospital', 'china', 'usa', 'uk'
        ]
        text_lower = text.lower()
        return any(kw in text_lower for kw in keywords)

    def _clean_affiliation(self, text: str) -> str:
        """
        深度清理单位信息，处理各种 LaTeX 奇技淫巧
        """
        if not text:
            return ""

        # 1. 处理数学符号和特殊标记 (如 {$$}, $^1$)
        text = re.sub(r'\$[^$]*\$', '', text)  # 移除所有 $...$ 及其内容
        
        # 2. 移除常见的脚注干扰 (例如 "Work done while...", "Equal contribution")
        noise_patterns = [
            r"\{?Work done[^}]*\}?",
            r"\{?Correspondence to[^}]*\}?",
            r"\{?Equal contribution[^}]*\}?",
            r"\\thanks\{[^}]*\}",
            r"\\footnote\{[^}]*\}",
        ]
        for np in noise_patterns:
            text = re.sub(np, "", text, flags=re.IGNORECASE)

        # 3. 处理连续的花括号块： {Dept} {Univ} {City} -> Dept, Univ, City
        # 很多 arXiv 论文喜欢用这种结构
        text = re.sub(r'\}\s*\{', ', ', text)
        
        # 4. 移除剩余的孤立花括号，但保留内容
        text = text.replace('{', '').replace('}', '')

        # 5. 清理 LaTeX 转义字符
        text = text.replace('\\&', '&').replace('\\_', '_').replace('\\%', '%')
        
        # 6. 移除上标序号 (通常在作者和单位对应时使用)
        # 匹配如: 1, 2, a, b, *, † 等作为前缀的情况
        text = re.sub(r'^[0-9a-z*†‡§,\s]+(?=[A-Z])', '', text)

        # 7. 移除末尾多余的标点和空白
        text = re.sub(r'[\s,;\\/]+$', '', text)
        text = re.sub(r'^[\s,;\\/]+', '', text)
        
        # 8. 压缩空白
        text = re.sub(r'\s+', ' ', text).strip()
        
        # 过滤掉清理后太短或纯数字的垃圾条目
        if len(text) < 3 or text.isdigit():
            return ""

        return text
    
    def _extract_abstract(self, content: str) -> str:
        """提取摘要"""
        match = RE_ABSTRACT.search(content)
        if match:
            abstract = match.group(1)
            return self._clean_latex(abstract).strip()
        return ""
    
    def _extract_sections(self, content: str) -> List[Section]:
        """提取所有章节"""
        # 找到所有 section 标记
        section_matches = list(RE_SECTION.finditer(content))
        
        if not section_matches:
            return []
        
        sections = []
        level_order = {"section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}
        
        for i, match in enumerate(section_matches):
            level = match.group(1)
            title = self._clean_latex(match.group(2))
            start_pos = match.end()
            
            # 确定内容结束位置
            if i + 1 < len(section_matches):
                # 下一个相同或更高级别的 section 之前
                next_match = section_matches[i + 1]
                next_level = next_match.group(1)
                
                if level_order.get(next_level, 99) <= level_order.get(level, 99):
                    end_pos = next_match.start()
                else:
                    # 找到下一个同级或更高级的 section
                    end_pos = len(content)
                    for j in range(i + 1, len(section_matches)):
                        if level_order.get(section_matches[j].group(1), 99) <= level_order.get(level, 99):
                            end_pos = section_matches[j].start()
                            break
            else:
                # 最后一个 section，到文档末尾
                # 尝试找到 \end{document} 或 \bibliography
                end_match = re.search(r"\\(?:end\{document\}|bibliography)", content[start_pos:])
                if end_match:
                    end_pos = start_pos + end_match.start()
                else:
                    end_pos = len(content)
            
            section_content = content[start_pos:end_pos].strip()
            
            section = Section(
                level=level,
                title=title,
                content=section_content,
                start_pos=match.start(),
                end_pos=end_pos
            )
            
            # 只添加顶级 section
            if level == "section":
                sections.append(section)
            elif sections:
                # 作为最后一个 section 的 subsection
                sections[-1].subsections.append(section)
        
        return sections
    
    def _clean_latex(self, text: str) -> str:
        """清理 LaTeX 命令，保留纯文本"""
        if not text:
            return ""
        
        # 移除注释
        text = RE_COMMENT.sub("", text)
        
        # 移除常见格式命令但保留内容
        patterns = [
            (r"\\textbf\{([^}]*)\}", r"\1"),
            (r"\\textit\{([^}]*)\}", r"\1"),
            (r"\\emph\{([^}]*)\}", r"\1"),
            (r"\\text\{([^}]*)\}", r"\1"),
            (r"\\textrm\{([^}]*)\}", r"\1"),
            (r"\\texttt\{([^}]*)\}", r"\1"),
            (r"\\underline\{([^}]*)\}", r"\1"),
            (r"\\footnote\{[^}]*\}", ""),
            (r"\\label\{[^}]*\}", ""),
            (r"\\ref\{[^}]*\}", "[ref]"),
            (r"\\cite\{[^}]*\}", "[cite]"),
            (r"\\citep?\{[^}]*\}", "[cite]"),
            (r"~", " "),
            (r"\\\\", " "),
            (r"\\ ", " "),
            (r"\\&", "&"),
            (r"\\%", "%"),
            (r"\\#", "#"),
            (r"\\$", "$"),
            (r"\\_", "_"),
        ]
        
        for pattern, replacement in patterns:
            text = re.sub(pattern, replacement, text)
        
        # 移除其他单命令 (如 \small, \large 等)
        text = re.sub(r"\\[a-zA-Z]+(?:\[[^\]]*\])?\s*", "", text)
        
        # 清理多余空白
        text = re.sub(r"\s+", " ", text)
        
        return text.strip()
    
    def get_section_by_title(self, structure: PaperStructure, 
                             title_pattern: str) -> Optional[Section]:
        """
        根据标题模式查找 section
        
        Args:
            structure: 论文结构
            title_pattern: 标题匹配模式（正则表达式）
            
        Returns:
            匹配的 Section 或 None
        """
        pattern = re.compile(title_pattern, re.IGNORECASE)
        
        for section in structure.sections:
            if pattern.search(section.title):
                return section
            for sub in section.subsections:
                if pattern.search(sub.title):
                    return sub
        
        return None


def flatten_tex_file(tex_path: Path, output_path: Optional[Path] = None) -> Path:
    """
    便捷函数：展平 LaTeX 文件
    
    Args:
        tex_path: 输入 tex 文件路径
        output_path: 输出路径（默认为同目录下的 flat.tex）
        
    Returns:
        输出文件路径
    """
    parser = TexParser()
    structure = parser.parse(tex_path, flatten=True)
    
    if output_path is None:
        output_path = tex_path.parent / "flat.tex"
    
    output_path.write_text(structure.raw_content, encoding="utf-8")
    # logger.info("展平完成: %s -> %s", tex_path, output_path)
    
    return output_path


def main():
    """测试解析器"""
    import argparse
    
    parser = argparse.ArgumentParser(description="解析 LaTeX 论文结构")
    parser.add_argument("tex_file", help="主 tex 文件路径")
    parser.add_argument("--output", help="输出展平后的 tex 文件")
    args = parser.parse_args()
    
    logging.basicConfig(level=logging.INFO)
    
    tex_path = Path(args.tex_file)
    if not tex_path.exists():
        # print(f"文件不存在: {tex_path}")
        return
    
    parser = TexParser()
    structure = parser.parse(tex_path)
    
    # print("="*60)
    # print(f"Title: {structure.title}")
    # print(f"Authors: {', '.join(structure.authors)}")
    # print(f"Abstract: {structure.abstract[:200]}..." if len(structure.abstract) > 200 else f"Abstract: {structure.abstract}")
    # print("="*60)
    # print("Sections:")
    # for title in structure.get_section_titles():
    #     print(f"  {title}")
    # print("="*60)
    
    intro = structure.get_introduction()
    if intro:
        # print(f"Introduction ({len(intro)} chars)")
        # print(intro[:500] + "..." if len(intro) > 500 else intro)
        pass
    
    if args.output:
        output_path = Path(args.output)
        output_path.write_text(structure.raw_content, encoding="utf-8")
        # print(f"\n✓ 展平输出: {output_path}")


if __name__ == "__main__":
    main()
