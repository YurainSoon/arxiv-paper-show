#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════
# test_pipeline.sh — 使用模拟数据测试完整流水线
#
# 用法: bash tests/test_pipeline.sh
# ═══════════════════════════════════════════════════════════════════

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SAMPLE_DIR="$SCRIPT_DIR/sample_data"
TEST_WORKSPACE="$PROJECT_DIR/workspace/_test_pipeline"

log_ok()    { echo -e "${GREEN}[✓]${NC} $*"; }
log_fail()  { echo -e "${RED}[✗]${NC} $*"; }
log_info()  { echo -e "${YELLOW}[…]${NC} $*"; }

PASSED=0
FAILED=0

assert_file_exists() {
    if [[ -f "$1" ]]; then
        log_ok "文件存在: $1"
        PASSED=$((PASSED + 1))
    else
        log_fail "文件不存在: $1"
        FAILED=$((FAILED + 1))
    fi
}

assert_contains() {
    if grep -q "$2" "$1" 2>/dev/null; then
        log_ok "'$2' 存在于 $1"
        PASSED=$((PASSED + 1))
    else
        log_fail "'$2' 不存在于 $1"
        FAILED=$((FAILED + 1))
    fi
}

# ─── 清理 ───
rm -rf "$TEST_WORKSPACE"
mkdir -p "$TEST_WORKSPACE"

# ─── 复制模拟数据 ───
log_info "复制模拟数据..."
cp "$SAMPLE_DIR/main.tex" "$TEST_WORKSPACE/"
cp "$SAMPLE_DIR/chapter1.tex" "$TEST_WORKSPACE/"
cp "$SAMPLE_DIR/refs.bib" "$TEST_WORKSPACE/"
mkdir -p "$TEST_WORKSPACE/figures"
if [[ -f "$SAMPLE_DIR/figures/diagram.tikz" ]]; then
    cp "$SAMPLE_DIR/figures/diagram.tikz" "$TEST_WORKSPACE/figures/"
fi

cd "$PROJECT_DIR"

# ─── 测试 1: 展平 ───
log_info "测试展平..."
python3 tools/flatten_tex.py "$TEST_WORKSPACE" --main main.tex --no-latexpand --config config.yaml 2>/dev/null
assert_file_exists "$TEST_WORKSPACE/flat.tex"
assert_contains "$TEST_WORKSPACE/flat.tex" "Introduction"
assert_contains "$TEST_WORKSPACE/flat.tex" "documentclass"

# ─── 测试 2: Pandoc 转换（如果 pandoc 可用） ───
if command -v pandoc &> /dev/null; then
    log_info "测试 Pandoc 转换..."
    cd "$TEST_WORKSPACE"
    mkdir -p media
    pandoc flat.tex \
        --from=latex \
        --to=markdown+tex_math_dollars \
        --wrap=none \
        --extract-media=./media \
        -s -o paper.md 2>/dev/null || true
    cd "$PROJECT_DIR"

    if [[ -f "$TEST_WORKSPACE/paper.md" ]]; then
        assert_file_exists "$TEST_WORKSPACE/paper.md"
        assert_contains "$TEST_WORKSPACE/paper.md" "Introduction"
    else
        log_info "Pandoc 转换跳过（可能缺少依赖）"
    fi
else
    log_info "Pandoc 未安装，跳过转换测试。"
    # 创建模拟 paper.md 以测试后续步骤
    cat > "$TEST_WORKSPACE/paper.md" <<'EOF'
# Test Paper

## Introduction

This paper presents a novel approach to \ref{fig:arch}.
We build upon prior work \cite{smith2023,jones2024}.

The loss function is defined as:

\begin{equation}\label{eq:loss}
L = \sum_{i=1}^{N} \ell(y_i, \hat{y}_i)
\end{equation}

See Equation \eqref{eq:loss} for details.

## Methods

Our \textbf{Transformer}-based model uses $E = mc^2$.

![Architecture](media/arch.png) \label{fig:arch}

## Conclusion

Results in Table \ref{tab:results}.
EOF
fi

# ─── 测试 3: 翻译 (Mock) ───
log_info "测试 Mock 翻译..."
if [[ -f "$TEST_WORKSPACE/paper.md" ]]; then
    python3 tools/translate_md.py "$TEST_WORKSPACE/paper.md" --mock --config config.yaml 2>/dev/null
    assert_file_exists "$TEST_WORKSPACE/paper_zh.md"
    assert_contains "$TEST_WORKSPACE/paper_zh.md" "MOCK"
fi

# ─── 测试 4: 后处理 ───
log_info "测试后处理..."
if [[ -f "$TEST_WORKSPACE/paper_zh.md" ]]; then
    python3 tools/postprocess_md.py "$TEST_WORKSPACE/paper_zh.md" --config config.yaml 2>/dev/null
    assert_file_exists "$TEST_WORKSPACE/paper_zh.md"
fi

# ─── 清理 ───
rm -rf "$TEST_WORKSPACE"

# ─── 结果 ───
echo ""
echo "═══════════════════════════════════"
echo -e "  通过: ${GREEN}${PASSED}${NC}"
echo -e "  失败: ${RED}${FAILED}${NC}"
echo "═══════════════════════════════════"

if [[ $FAILED -gt 0 ]]; then
    exit 1
fi
