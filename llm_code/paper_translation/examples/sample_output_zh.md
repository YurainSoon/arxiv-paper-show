# 样本论文：paper_translation 流水线演示

**作者**: Demo Author
**日期**: 2024

## 摘要

本文是一个示例 LaTeX 文档，旨在演示 `paper_translation` 流水线。
它包含数学公式、交叉引用、学术引用和结构化章节，
以验证转换系统的所有主要组件。

## 引言 {#sec:intro}

机器学习近年来取得了显著进展。
特别是，深度神经网络在许多任务上达到了最先进的结果。
关键洞察在于，通过从数据中学习分层表示，
这些模型能够捕捉手工设计难以企及的复杂模式。

考虑一个由权重 $\theta \in \mathbb{R}^p$ 参数化的函数
$f: \mathbb{R}^d \to \mathbb{R}^k$。目标是找到：

$$\theta^* = \arg\min_\theta \mathbb{E}_{(x,y) \sim \mathcal{D}}
\left[ \ell(f_\theta(x), y) \right]$$ {#eq:objective}

其中 $\ell$ 是损失函数，$\mathcal{D}$ 是数据分布。

## 方法 {#sec:methods}

我们的方法 **SampleNet** 由以下三个组件组成。

### 特征提取

给定输入 $x \in \mathbb{R}^{H \times W \times C}$，我们提取特征：

$$z = \text{Encoder}(x) \in \mathbb{R}^{d}$$

### 分类头

分类概率计算如下：

$$\begin{aligned}
p(y|x) &= \text{softmax}(Wz + b) \\
\hat{y} &= \arg\max_y p(y|x)
\end{aligned}$$ {#eq:classify}

关于训练目标，参见公式 @eq:objective；
关于推理过程，参见公式 @eq:classify。

## 实验结果

实验结果如 @tab:main 所示。

| 方法 | 准确率 (%) | 参数量 (M) |
|------|-----------|-----------|
| Baseline | 85.2 | 25.6 |
| **SampleNet** | **89.7** | 18.3 |

: 主要实验结果 {#tab:main}

如 @fig:overview 和 @tab:main 所示，我们的方法取得了更优的性能。

## 结论

我们提出了 **SampleNet**，并在标准基准上证明了其有效性。
未来工作包括将其扩展到更大规模的数据集。

---

## 术语表 / Glossary

| English | 中文 |
|---------|------|
| Attention | 注意力 |
| Classification | 分类 |
| Deep Neural Network | 深度神经网络 |
| Feature Extraction | 特征提取 |
| Knowledge Distillation | 知识蒸馏 |
| Loss Function | 损失函数 |
| Machine Learning | 机器学习 |
| Softmax | Softmax 函数 |
| State-of-the-art | 最先进的 |
| Transformer | Transformer 模型 |
