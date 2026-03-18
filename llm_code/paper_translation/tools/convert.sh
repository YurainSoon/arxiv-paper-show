#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════
# convert.sh — paper_translation 主流水线脚本
#
# 流程: 下载 → 展平 → 渲染 TikZ → 渲染表格 → Pandoc 转换 → 翻译 → 后处理
#
# 用法:
#   bash tools/convert.sh <arxiv_id> [--mock] [--config config.yaml]
#
# 示例:
#   bash tools/convert.sh 2301.12345
#   bash tools/convert.sh 2301.12345 --mock
#   bash tools/convert.sh 2301.12345 --config my_config.yaml
# ═══════════════════════════════════════════════════════════════════

set -euo pipefail

# ─── 颜色定义 ───
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color
BOLD='\033[1m'

# ─── 日志函数 ───
log_info()  { echo -e "${BLUE}[INFO]${NC} $*"; }
log_ok()    { echo -e "${GREEN}[✓]${NC} $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*"; }
log_step()  { echo -e "\n${CYAN}${BOLD}═══ $* ═══${NC}\n"; }

# ─── 参数解析 ───
ARXIV_ID=""
MOCK_FLAG=""
CONFIG="config.yaml"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --mock)
            MOCK_FLAG="--mock"
            shift
            ;;
        --config)
            CONFIG="$2"
            shift 2
            ;;
        --config=*)
            CONFIG="${1#*=}"
            shift
            ;;
        --help|-h)
            echo "用法: bash tools/convert.sh <arxiv_id> [--mock] [--config config.yaml]"
            echo ""
            echo "参数:"
            echo "  arxiv_id         arXiv 论文 ID (如 2301.12345)"
            echo "  --mock           使用 Mock 翻译（不调用 API）"
            echo "  --config FILE    指定配置文件路径"
            echo "  --help, -h       显示帮助信息"
            exit 0
            ;;
        -*)
            log_error "未知选项: $1"
            exit 1
            ;;
        *)
            ARXIV_ID="$1"
            shift
            ;;
    esac
done

if [[ -z "$ARXIV_ID" ]]; then
    log_error "请提供 arXiv ID。"
    echo "用法: bash tools/convert.sh <arxiv_id> [--mock] [--config config.yaml]"
    exit 1
fi

# ─── 获取项目根目录 ───
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# 切换到项目根目录
cd "$PROJECT_DIR"

# ─── 读取工作目录配置 ───
WORKSPACE_DIR="workspace"
if command -v python3 &> /dev/null; then
    _ws=$(python3 -c "
import yaml, sys
try:
    with open('$CONFIG') as f:
        cfg = yaml.safe_load(f)
    print(cfg.get('pipeline', {}).get('workspace_dir', 'workspace'))
except:
    print('workspace')
" 2>/dev/null || echo "workspace")
    WORKSPACE_DIR="$_ws"
fi

WORK_DIR="${WORKSPACE_DIR}/${ARXIV_ID}"
OUTPUT_DIR="outputs/${ARXIV_ID}"

log_info "arXiv ID:   ${BOLD}${ARXIV_ID}${NC}"
log_info "配置文件:   ${CONFIG}"
log_info "工作目录:   ${WORK_DIR}"
log_info "输出目录:   ${OUTPUT_DIR}"
log_info "Mock 模式:  ${MOCK_FLAG:-关闭}"
echo ""

# ─── 检查依赖 ───
log_step "步骤 0/7: 检查依赖"

check_cmd() {
    if command -v "$1" &> /dev/null; then
        log_ok "$1 已安装: $(command -v "$1")"
        return 0
    else
        log_warn "$1 未安装"
        return 1
    fi
}

MISSING_DEPS=0
check_cmd python3 || MISSING_DEPS=1
check_cmd pandoc || MISSING_DEPS=1
check_cmd pdflatex || { log_warn "pdflatex 未安装 (TikZ/表格渲染将跳过)"; }

# pandoc-crossref 是可选的
CROSSREF_FILTER=""
if command -v pandoc-crossref &> /dev/null; then
    log_ok "pandoc-crossref 已安装"
    CROSSREF_FILTER="--filter=pandoc-crossref"
else
    log_warn "pandoc-crossref 未安装 (交叉引用需要后处理修正)"
fi

if [[ $MISSING_DEPS -eq 1 ]]; then
    log_error "缺少必要依赖，请安装后重试。"
    exit 1
fi

# ═══════════════════════════════════════════════════════════════════
# 步骤 1: 下载
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 1/7: 下载 arXiv 源码"

if [[ -d "$WORK_DIR" ]] && [[ -f "$WORK_DIR/${ARXIV_ID}.tar.gz" ]]; then
    log_info "源码已存在，跳过下载: ${WORK_DIR}"
else
    python3 tools/downloader.py "$ARXIV_ID" --config "$CONFIG"
fi

if [[ ! -d "$WORK_DIR" ]]; then
    log_error "工作目录不存在: ${WORK_DIR}"
    exit 1
fi

log_ok "下载完成: ${WORK_DIR}"

# ═══════════════════════════════════════════════════════════════════
# 步骤 2: 展平 LaTeX
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 2/7: 展平 LaTeX"

python3 tools/flatten_tex.py "$WORK_DIR" --config "$CONFIG"

if [[ ! -f "$WORK_DIR/flat.tex" ]]; then
    log_error "flat.tex 未生成"
    exit 1
fi

log_ok "展平完成: ${WORK_DIR}/flat.tex ($(wc -c < "$WORK_DIR/flat.tex") bytes)"

# ═══════════════════════════════════════════════════════════════════
# 步骤 3: 渲染 TikZ 图形
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 3/7: 渲染 TikZ 图形"

if command -v pdflatex &> /dev/null; then
    python3 tools/render_tikz.py "$WORK_DIR" --config "$CONFIG" || {
        log_warn "TikZ 渲染出现错误，继续执行..."
    }
else
    log_warn "pdflatex 不可用，跳过 TikZ 渲染。"
fi

# ═══════════════════════════════════════════════════════════════════
# 步骤 4: 渲染复杂表格
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 3.5/7: 渲染复杂表格"

if command -v pdflatex &> /dev/null; then
    python3 tools/render_tables.py "$WORK_DIR" --config "$CONFIG" || {
        log_warn "表格渲染出现错误，继续执行..."
    }
else
    log_warn "pdflatex 不可用，跳过表格渲染。"
fi

# ═══════════════════════════════════════════════════════════════════
# 步骤 4: Pandoc 转换
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 4/7: Pandoc LaTeX → Markdown"

cd "$WORK_DIR"

# 创建 media 目录
mkdir -p media

# 临时移走可能导致 Pandoc 解析挂起的本地 .sty/.bst 文件
# Pandoc 会尝试解析当前目录下的 .sty 文件，某些复杂的 sty（如 fancyhdr）
# 会导致 Pandoc 无限挂起
STY_BACKUP_DIR=$(mktemp -d)
MOVED_FILES=()
for sty_file in *.sty; do
    if [[ -f "$sty_file" ]]; then
        mv "$sty_file" "$STY_BACKUP_DIR/"
        MOVED_FILES+=("$sty_file")
        log_info "临时移走: $sty_file (避免 Pandoc 解析挂起)"
    fi
done

# 清理函数：确保 sty 文件被恢复
restore_sty_files() {
    for f in "${MOVED_FILES[@]}"; do
        if [[ -f "$STY_BACKUP_DIR/$f" ]]; then
            mv "$STY_BACKUP_DIR/$f" "./"
        fi
    done
    rmdir "$STY_BACKUP_DIR" 2>/dev/null || true
}
trap restore_sty_files EXIT

# 检测 pandoc 版本以确定 citeproc 参数
PANDOC_VERSION=$(pandoc --version | head -1 | grep -oP '\d+\.\d+')
PANDOC_MAJOR=$(echo "$PANDOC_VERSION" | cut -d. -f1)
PANDOC_MINOR=$(echo "$PANDOC_VERSION" | cut -d. -f2)
log_info "Pandoc 版本: ${PANDOC_VERSION}"

# 查找 bib 文件
BIB_FILE=""
CITEPROC_FLAG=""
for bib in *.bib; do
    if [[ -f "$bib" ]]; then
        BIB_FILE="$bib"
        # pandoc >= 2.11 使用 --citeproc，旧版使用 --filter pandoc-citeproc
        if [[ $PANDOC_MAJOR -gt 2 ]] || { [[ $PANDOC_MAJOR -eq 2 ]] && [[ $PANDOC_MINOR -ge 11 ]]; }; then
            CITEPROC_FLAG="--citeproc --bibliography=${bib}"
        elif command -v pandoc-citeproc &> /dev/null; then
            CITEPROC_FLAG="--filter pandoc-citeproc --bibliography=${bib}"
        else
            log_warn "pandoc-citeproc 未安装且 pandoc < 2.11，跳过引用处理"
            CITEPROC_FLAG="--bibliography=${bib}"
        fi
        log_info "找到 BibTeX 文件: $bib"
        break
    fi
done

# 构建 Pandoc 命令
PANDOC_CMD="pandoc flat.tex \
    --from=latex \
    --to=markdown+tex_math_dollars+raw_tex \
    --wrap=none \
    --extract-media=./media \
    ${CROSSREF_FILTER} \
    ${CITEPROC_FLAG} \
    -s -o paper.md"

log_info "执行: ${PANDOC_CMD}"
eval "timeout 300 $PANDOC_CMD" || {
    log_warn "Pandoc 转换出现警告/错误。"
    if [[ ! -f paper.md ]]; then
        log_info "尝试去除 crossref/citeproc 重新转换..."
        timeout 300 pandoc flat.tex \
            --from=latex \
            --to=markdown+tex_math_dollars \
            --wrap=none \
            --extract-media=./media \
            -s -o paper.md 2>&1 || true
    fi
    if [[ ! -f paper.md ]]; then
        log_info "尝试最简参数转换..."
        timeout 300 pandoc flat.tex \
            --from=latex \
            --to=markdown \
            --wrap=none \
            -s -o paper.md || {
            log_error "Pandoc 转换彻底失败。"
            restore_sty_files
            cd "$PROJECT_DIR"
            exit 1
        }
    fi
}

# 恢复 sty 文件
restore_sty_files

cd "$PROJECT_DIR"

if [[ ! -f "$WORK_DIR/paper.md" ]]; then
    log_error "paper.md 未生成"
    exit 1
fi

log_ok "Pandoc 转换完成: ${WORK_DIR}/paper.md"

# ═══════════════════════════════════════════════════════════════════
# 步骤 5: 翻译
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 5/7: 翻译 Markdown"

TRANSLATE_CMD="python3 tools/translate_md.py ${WORK_DIR}/paper.md --config ${CONFIG}"
if [[ -n "$MOCK_FLAG" ]]; then
    TRANSLATE_CMD="$TRANSLATE_CMD $MOCK_FLAG"
fi

eval "$TRANSLATE_CMD"

TRANSLATED_FILE="${WORK_DIR}/paper_zh.md"
if [[ ! -f "$TRANSLATED_FILE" ]]; then
    log_error "翻译输出文件不存在: ${TRANSLATED_FILE}"
    exit 1
fi

log_ok "翻译完成: ${TRANSLATED_FILE}"

# ═══════════════════════════════════════════════════════════════════
# 步骤 6: 后处理
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 6/7: 后处理"

python3 tools/postprocess_md.py "${WORK_DIR}/paper.md" --config "$CONFIG"
log_ok "后处理完成: ${WORK_DIR}/paper.md"

python3 tools/postprocess_md.py "$TRANSLATED_FILE" --config "$CONFIG"
log_ok "后处理完成: ${TRANSLATED_FILE}"

# ═══════════════════════════════════════════════════════════════════
# 步骤 7: 整理输出文件
# ═══════════════════════════════════════════════════════════════════
log_step "步骤 7/7: 整理输出文件"

# 创建输出目录
mkdir -p "$OUTPUT_DIR"

# 移动 paper.md 和 paper_zh.md 到输出目录
if [[ -f "$WORK_DIR/paper.md" ]]; then
    mv "$WORK_DIR/paper.md" "$OUTPUT_DIR/paper.md"
    log_ok "已移动: paper.md → ${OUTPUT_DIR}/paper.md"
fi

if [[ -f "$TRANSLATED_FILE" ]]; then
    mv "$TRANSLATED_FILE" "$OUTPUT_DIR/paper_zh.md"
    log_ok "已移动: paper_zh.md → ${OUTPUT_DIR}/paper_zh.md"
fi

# 移动 media 目录（图片等资源）
if [[ -d "$WORK_DIR/media" ]]; then
    if [[ -d "$OUTPUT_DIR/media" ]]; then
        rm -rf "$OUTPUT_DIR/media"
    fi
    mv "$WORK_DIR/media" "$OUTPUT_DIR/media"
    log_ok "已移动: media/ → ${OUTPUT_DIR}/media/"
fi

# 移动 PDF 文件到输出目录
if [[ -f "$WORK_DIR/${ARXIV_ID}.pdf" ]]; then
    mv "$WORK_DIR/${ARXIV_ID}.pdf" "$OUTPUT_DIR/${ARXIV_ID}.pdf"
    log_ok "已移动: ${ARXIV_ID}.pdf → ${OUTPUT_DIR}/${ARXIV_ID}.pdf"
fi

# 移动 Figs 目录（原始论文图片）
if [[ -d "$WORK_DIR/Figs" ]]; then
    if [[ -d "$OUTPUT_DIR/Figs" ]]; then
        rm -rf "$OUTPUT_DIR/Figs"
    fi
    cp -r "$WORK_DIR/Figs" "$OUTPUT_DIR/Figs"
    log_ok "已复制: Figs/ → ${OUTPUT_DIR}/Figs/"
fi

# 删除 tex 源码工作目录
log_info "清理 tex 源码工作目录: ${WORK_DIR}"
rm -rf "$WORK_DIR"
log_ok "已删除: ${WORK_DIR}"

# ═══════════════════════════════════════════════════════════════════
# 完成
# ═══════════════════════════════════════════════════════════════════
echo ""
echo -e "${GREEN}${BOLD}═══════════════════════════════════════${NC}"
echo -e "${GREEN}${BOLD}  转换完成！${NC}"
echo -e "${GREEN}${BOLD}═══════════════════════════════════════${NC}"
echo ""
echo -e "  原始 Markdown: ${BOLD}${OUTPUT_DIR}/paper.md${NC}"
echo -e "  中文 Markdown: ${BOLD}${OUTPUT_DIR}/paper_zh.md${NC}"
echo -e "  媒体文件:      ${BOLD}${OUTPUT_DIR}/media/${NC}"
if [[ -f "$OUTPUT_DIR/${ARXIV_ID}.pdf" ]]; then
echo -e "  论文 PDF:      ${BOLD}${OUTPUT_DIR}/${ARXIV_ID}.pdf${NC}"
fi
echo ""
