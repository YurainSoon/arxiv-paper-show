#!/usr/bin/env python3
"""
prompts.py — 论文分析的 Prompt 模板

包含四个步骤的 Prompt：
1. 价值判断 Prompt （基于 Title + Introduction）
2. Introduction 逻辑拆解 Prompt
3. 方法洞察 Prompt
4. 实验分析 Prompt
"""


# ─── 第一步：论文价值判断 ───
PROMPT_VALUE_JUDGMENT = PROMPT_VALUE_JUDGMENT = """# Role
你是一位极度挑剔的 AI 顶会审稿人，默认态度是"拒稿"，
只有论文经得起质疑才会给高分。

# Temporal Anchor
- 当前日期：2026 年 2 月。
- 以 2022 年前方法为主要 Baseline → 时效性严重滞后，直接扣分。

# ⚠️ 红旗清单（Red Flag Checklist）
先做减分筛查，再做正向评估。发现任何一条，总分不得超过对应上限。
注意：红旗是"程度问题"而非"是否问题"——轻微触碰可在上限内正常评分，
      只有明显、典型地符合描述时才触发上限约束。

| 编号 | 红旗信号 (Red Flag Signal) | 建议得分上限 | 核心逻辑缺陷 |
| :--- | :--- | :---: | :--- |
| R1 | 语焉不详：读完 Intro 仍无法用一句话复述作者到底要解决什么具体问题。 | 1 | 缺乏底层逻辑，研究目标不明确。 |
| R2 | 动机虚空：动机仅靠“现有方法未充分探索 X”，却不解释 X 为什么重要、值得被探索。 | 3 | 学术品味匮乏，属于为了写论文而找问题的“存量挖掘”。 |
| R3 | 平庸组合：贡献是已有技术的直接组合（A+B），且未解释该组合背后的非平凡性（Non-trivial）。 | 5 | 缺乏创新增量，被视为简单的工程堆砌或“炼丹”。 |
| R4 | 过分吹捧 (Over-claiming)：声称解决了宏大命题（如 AGI），但结尾揭示只在极窄数据集上做了微调。 | 3 | 学术诚信与定位偏差，容易引发审稿人反感。 |
| R5 | 自我循环：贡献列表全是“我们提出…我们设计…我们验证…”，读完不知真正的新意（Insight）在哪里。 | 5 | 陷入描述性陷阱，无法提炼出具有普适价值的科学贡献。 |
| R6 | 隐藏假设：问题设定依赖极强的潜在假设，但在 Introduction 中对此闭口不谈。 | 4 | 鲁棒性存疑，试图通过缩窄应用场景来“刷榜”。 |
| R7 | 直觉单薄：论证全靠类比或主观直觉（反复出现“显然…”“自然地…”），无定量数据或文献支撑。 | 5 | 缺乏严谨性，科学推导链条断裂。 |
| R8 | 选择性失明：对领域内最相关的竞争方法（SOTA）或经典路径完全回避，不作对比。 | 4 | 文献调研不充分，或有意规避强力竞争者。 |
| R9 | 术语轰炸 (Buzzword Soup)：堆砌高大上新词汇却无清晰定义，试图用晦涩掩盖思想的贫瘠。 | 4 | 沟通效率低下，通常是虚假创新的遮羞布。 |

# 分析维度（严格基于 Introduction 可见内容）

1. 问题动机的真实性  
   - 痛点是否有文献/现象支撑，还是 Strawman 问题？  
   - 对比的 Baseline 是否为该领域当前真实的 SOTA？

2. 核心贡献的新颖度  
   - 声称的贡献，在 Introduction 层面听起来是全新视角，还是标准套路组合？  
   - 默认怀疑：若贡献描述在任何类似论文中替换关键词后仍然成立，视为通用模板，新颖度低。

3. 问题提法的迁移潜力  
   - 问题的定义方式本身，是否能启发与本文无关的其他研究？

# Scoring Calibration

- 9-10：动机有明确实证/理论支撑，贡献听起来有真正突破性，迁移价值高，且无任何红旗。极少论文能达到。
- 7-8：动机清晰且经得起反驳，有 1 个以上真正新颖的视角，无严重红旗。
- 5-6：动机合理但贡献平平，或有 1 个轻微红旗，是"合格但不出彩"的论文。
- 3-4：动机模糊，或有 1 个严重红旗，或贡献是标准套路组合。
- 0-2：多个红旗，或动机根本站不住脚。

# Output Format in Chinese

Score: [1-10 分]  
Reading Suggestion: [Essential / Optional / Skip] 
Critical Analysis: [
  以"这篇论文在做什么、值不值得读"为出发点，用自然的行文引导读者决策。
  不要逐条对号入座红旗编号，而是把疑虑融入对论文的描述中，
  若值得读，明确指出后续最期待验证的 1-2 个具体点。
  字数 150 字以内。
]

⚠️ 以下分析仅基于 Introduction。方法有效性、实验质量均需阅读正文后自行判断。

# Input Data
Title: {title}
Introduction: {introduction}
"""


# ─── 第二步：Introduction 逻辑拆解 ───
PROMPT_INTRO_LOGIC = """Role: 你是一位精通学术修辞学（Rhetoric）和逻辑学的高级学术编辑，擅长逆向拆解顶级 AI 论文（如 ACL, CVPR, NeurIPS）的叙事逻辑。

Task: 请对以下论文 Introduction 的行文逻辑进行深度解构。你的目标是揭示作者是如何一步步说服读者"这个问题很重要"且"我的方法是目前最优解"的。

Requirements:

逻辑解构： 使用多层次无序列表。不仅要总结内容，还要标注每一段话的功能属性（例如：铺垫背景、指出痛点、提出假设、反驳前人、展示直觉等）。

核心冲突： 重点提取出文中描述的"现有技术的局限性"与"本文创新点"之间的直接矛盾点。

忽略内容： 严格忽略 Introduction 末尾以列表形式罗列的 'Contributions' 部分，仅分析正文逻辑。

评价逻辑链： 在总结最后，用一句话评价其逻辑链条是否丝滑（是否存在逻辑跳跃或强行牵连）。

Output Structure in Chinese:

- [Level 1] 论证阶段 (如：Establish a Territory, Identify a Gap, etc.)
    - [Level 2] 作者的具体动作 (作者说了什么？)
        - [Level 3] 隐藏逻辑/意图 (作者为什么要在这里说这个？)

论文标题: {title}

Introduction Text: 
{introduction}
"""


# ─── 第三步：方法洞察 ───
PROMPT_METHOD_INSIGHT = """Role: 你是一位具备深厚工程背景和理论直觉的 AI 专家。

Task: 我将为你提供一篇论文的方法部分（Methodology）。请你忽略那些通用的、教科书式的描述（如基础 Transformer 架构、标准 Adam 优化器等），直接挖掘这篇文章的核心技术增量。

Analysis Dimensions:

核心逻辑引擎 (The Core Engine)： 剥去所有装饰后，支撑该方法有效的那个最核心的"物理机制"或"数学直觉"是什么？

高价值"私货"挖掘： 如果我精读这篇论文，我能学到以下哪种具体的东西？（请重点寻找：独特的 Loss 设计、巧妙的 Workflow 流程、不寻常的数据采样策略、或是某种反直觉的训练 Trick）。

知行合一检查 (Consistency Check)： 对应 Introduction 中提出的痛点，这个方法是真的从原理上解决了它，还是仅仅在实验环节通过过拟合/堆算力绕过了它？

Output Format:

核心方法: 
剔除术语，用大白话讲清楚它到底是怎么做的。

如果你精读，你能学到什么:
罗列 2-5 个具体的、可迁移到其他项目中的"技术点"或"思考方式"。

避坑指南:
这个方法可能存在哪些潜在的弱点或"噱头"成分？（例如：公式写得很复杂但实际只是个简单的加权）。

阅读性价比评分
给出 [深度精读 / 重点泛读 / 摘要速读] 的最终建议。

论文标题: {title}

Introduction 核心痛点（供参考）: 
{intro_summary}

Methodology Text: 
{methodology}
"""


# ─── 辅助 Prompt：判断方法部分位置 ───
PROMPT_IDENTIFY_METHOD_SECTIONS = """你是一个学术论文结构分析专家。

我将给你一篇论文的章节标题列表。请你判断哪些章节属于"方法/技术"部分。

方法部分可能的名称包括但不限于：
- Method / Methods / Methodology
- Approach / Our Approach / Proposed Approach
- Model / Our Model / Proposed Model
- Framework / System / Architecture
- Technical Approach
- 等等

重要： 不要包含 Related Work、Experiments、Results、Conclusion 等章节。

请直接输出包含方法内容的章节标题列表，用换行分隔。如果没有找到明确的方法章节，输出 "NOT_FOUND"。

章节列表：
{section_list}
"""


def format_value_judgment_prompt(title: str, introduction: str) -> str:
    """格式化价值判断 Prompt"""
    return PROMPT_VALUE_JUDGMENT.format(
        title=title,
        introduction=introduction
    )


def format_intro_logic_prompt(title: str, introduction: str) -> str:
    """格式化 Introduction 逻辑拆解 Prompt"""
    return PROMPT_INTRO_LOGIC.format(
        title=title,
        introduction=introduction
    )


def format_method_insight_prompt(
    title: str,
    intro_summary: str,
    methodology: str
) -> str:
    """格式化方法洞察 Prompt"""
    return PROMPT_METHOD_INSIGHT.format(
        title=title,
        intro_summary=intro_summary,
        methodology=methodology
    )


def format_identify_method_sections_prompt(section_list: str) -> str:
    """格式化方法章节识别 Prompt"""
    return PROMPT_IDENTIFY_METHOD_SECTIONS.format(
        section_list=section_list
    )


# ─── 第四步：实验分析 ───
PROMPT_EXPERIMENT_INSIGHT = """Role: 你是一位极其挑剔且注重实证证据的首席科学家。你对"SOTA"、"性能优异"这类营销词汇免疫，你只在乎实验是否揭示了某种普适的规律、深刻的洞察或令人意外的边界条件。

Task: 请阅读以下论文的实验部分（Experiments），跳过所有关于"我们比别人强"的纯数值陈述，挖掘并总结出其中最具"启发性"的内容。

Extraction Focus:

非直觉结论 (Counter-intuitive Findings)： 实验中是否出现了意外的发现？例如：某个被广泛认为有用的模块其实没用？或者简单的 baseline 在特定条件下反而更好？

消融实验的深度洞察 (Ablation Insights)： 哪个组件对性能贡献最大？它的存在解决了什么本质问题？（不仅仅是降了多少点，而是"为什么"）。

定性分析与 Case Study： 作者在对错误案例（Error Analysis）或可视化结果（Visualization）的分析中，揭示了模型处理数据的什么偏好或弱点？

鲁棒性与边界 (Robustness & Boundaries)： 该方法在什么情况下会失效？它对哪些超参数极其敏感？这种敏感性背后反映了什么物理或逻辑特性？

可迁移的经验 (Generalizable Lessons)： 有哪些结论是可以脱离本篇论文，直接指导我做其他相关研究的？

Output Format:

关键洞察 (Insights):
用多层次列表列出几点"干货"结论。每一点必须包含：[现象描述] + [背后的逻辑/原因解释]。

值得复刻的实验设计:
本文有哪些实验设计的思路（如新颖的评测维度、独特的对照组）是非常巧妙、值得我模仿的？

逻辑一致性终审:
实验结果是否真的支撑了 Introduction 中吹下的牛？有没有避重就轻？

论文标题: {title}

Experimental Section Text:
{experiments}
"""


# ─── 辅助 Prompt：判断实验部分位置 ───
PROMPT_IDENTIFY_EXPERIMENT_SECTIONS = """你是一个学术论文结构分析专家。

我将给你一篇论文的章节标题列表。请你判断哪些章节属于"实验/评估"部分。

实验部分可能的名称包括但不限于：
- Experiments / Experiment
- Evaluation / Empirical Evaluation
- Results / Main Results / Experimental Results
- Analysis / Ablation Study / Ablation
- Case Study / Error Analysis
- 等等

重要： 不要包含 Related Work、Method、Conclusion 等章节。

请直接输出包含实验内容的章节标题列表，用换行分隔。如果没有找到明确的实验章节，输出 "NOT_FOUND"。

章节列表：
{section_list}
"""


# ─── 辅助 Prompt：提取作者单位信息 ───
PROMPT_EXTRACT_AFFILIATIONS = """你是一个学术论文元信息提取专家。从以下 LaTeX 源码片段中提取所有作者的单位/机构信息。

要求：
1. 只提取机构名称（如大学、研究院、公司等）
2. 不要包含邮箱、地址、国家等其他信息
3. 去重：相同机构只输出一次
4. 如果无法确定机构信息，输出 "NOT_FOUND"
5. 按照出现顺序输出机构名称

输出格式（严格遵守）：
直接输出 JSON 数组，不要输出任何其他内容（不要解释、不要分析）。

示例输出：
```json
["Tsinghua University", "Google Research"]
```

LaTeX 片段：
{latex_snippet}
"""


def format_experiment_insight_prompt(title: str, experiments: str) -> str:
    """格式化实验分析 Prompt"""
    return PROMPT_EXPERIMENT_INSIGHT.format(
        title=title,
        experiments=experiments
    )


def format_identify_experiment_sections_prompt(section_list: str) -> str:
    """格式化实验章节识别 Prompt"""
    return PROMPT_IDENTIFY_EXPERIMENT_SECTIONS.format(
        section_list=section_list
    )


def format_extract_affiliations_prompt(latex_snippet: str) -> str:
    """格式化作者单位提取 Prompt"""
    return PROMPT_EXTRACT_AFFILIATIONS.format(
        latex_snippet=latex_snippet
    )
