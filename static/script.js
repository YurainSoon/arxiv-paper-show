$(document).ready(function() {

    // 保存所有论文数据到全局变量，方便后续使用
    let papersData = {};
    let currentUser = null; // 新增：保存当前用户信息
    
    // 新增：获取当前用户信息
    function getCurrentUser() {
        $.get('/api/current_user', function(data) {
            if (data && data.success) {
                currentUser = data.username;
            }
        });
    }

    // 初始化时获取用户信息
    getCurrentUser();
    
    // 初始化论文数据
    function initPapersData() {
        $('.paper-card-small').each(function() {
            const paperId = $(this).data('id');
            // 从服务器端获取论文数据或通过JavaScript传递
            // 这里假设我们需要从后端获取数据
            $.get(`/api/paper/${paperId}`, function(data) {
                if (data && data.success) {
                    papersData[paperId] = data.paper;
                }
            });
        });
    }
    
    // 小卡片点击事件 - 跳转到论文详情页面
    $(document).on('click', '.paper-card-small', function() {
        const paperId = $(this).data('id');
        window.location.href = `/paper/${paperId}`;
    });
    
    // 关闭模态框事件
    $(document).on('click', '.paper-modal-close, .paper-modal-overlay', function() {
        closePaperModal();
    });
    
    // ESC键关闭模态框
    $(document).keydown(function(e) {
        if (e.key === "Escape" && $('#paper-modal').is(':visible')) {
            closePaperModal();
        }
    });
    
    // 打开论文详情模态框
    function openPaperModal(paperId) {
        // 通过Ajax获取论文完整信息（如果还没有缓存）
        if (!papersData[paperId]) {
            $.get(`/api/paper/${paperId}`, function(data) {
                if (data && data.success) {
                    papersData[paperId] = data.paper;
                    renderPaperModal(paperId);
                }
            });
        } else {
            renderPaperModal(paperId);
        }
    }
    
    function renderPaperModal(paperId) {
        const paper = papersData[paperId];
        if (!paper) return;
        
        // 新增：根据 favorited_by 和当前用户判断收藏状态
        const favoritedBy = paper.favorited_by || {};
        const userRating = currentUser && favoritedBy[currentUser] ? favoritedBy[currentUser] : 0;
        const isFavorited = userRating > 0;
        
        // 构建模态框内容HTML
        const modalHTML = `
            <div class="modal-paper-header">
                <h3 class="modal-paper-title">${paper.trans_title}</h3>
                <div class="modal-paper-title-en">${paper.title}</div>
            </div>
            <div class="modal-paper-meta">
                <div class="modal-paper-authors">
                    作者：${paper.authors}<br>
                    发布日期：${paper.date}
                </div>
                <div class="modal-paper-actions">
                    <button class="btn btn-sm ${isFavorited ? 'btn-warning' : 'btn-outline-warning'} toggle-favorite"
                            data-id="${paper.number}">
                        ${isFavorited ? '★ 已收藏' : '☆ 收藏'}
                    </button>
                    <div class="rating-selector d-inline-block" data-id="${paper.number}">
                        ${[1, 2, 3, 4].map(r => 
                            `<span class="rating-option rating-${r} ${userRating === r ? 'selected' : ''}" 
                                  data-rating="${r}">${r}</span>`
                        ).join('')}
                    </div>
                </div>
            </div>
            <div class="modal-paper-content">
                <div class="btn-group mt-2 mb-3">
                    <button class="btn btn-sm btn-outline-primary toggle-summary" data-id="${paper.number}">
                        显示摘要
                    </button>
                    <button class="btn btn-sm btn-outline-success toggle-translation" data-id="${paper.number}">
                        隐藏翻译
                    </button>
                </div>
                <div class="summary-content" id="summary-${paper.number}" style="max-height: 0px;">
                    ${paper.summary || '暂无摘要'}
                </div>
                <div class="translation-content" id="trans-${paper.number}" style="max-height: none;">
                    ${paper.trans_abstract || '暂无翻译'}
                </div>
            </div>
            <div class="modal-paper-footer mt-4">
                <a href="${paper.href ? paper.href : paper.web}" target="_blank" class="btn btn-primary">
                    在ArXiv上查看
                </a>
            </div>
        `;
        // 更新模态框内容
        $('.paper-modal-body').html(modalHTML);
        
        // 显示模态框
        const modal = $('#paper-modal');
        modal.css('display', 'block');
        modal.find('.paper-modal-overlay, .paper-modal-content').addClass('modal-fade-in');
    }

    function closePaperModal() {
        const modal = $('#paper-modal');
        // 直接隐藏模态框，不使用动画和延迟
        modal.css('display', 'none');
        // 重置任何淡出类
        modal.find('.paper-modal-overlay, .paper-modal-content').removeClass('modal-fade-out modal-fade-in');
    }

    // 修改：收藏和评分操作后更新缓存数据
    $(document).on('click', '.toggle-favorite', function() {
        const btn = $(this);
        const paperId = btn.data('id');
        
        $.ajax({
            url: '/toggle_favorite',
            method: 'POST',
            contentType: 'application/json',
            data: JSON.stringify({ number: paperId }),
            success: function(res) {
                if (res.success) {
                    // 更新缓存的论文数据
                    if (papersData[paperId]) {
                        if (!papersData[paperId].favorited_by) {
                            papersData[paperId].favorited_by = {};
                        }
                        if (res.favorite && res.rating > 0) {
                            papersData[paperId].favorited_by[currentUser] = res.rating;
                        } else {
                            delete papersData[paperId].favorited_by[currentUser];
                        }
                    }
                    
                    // 更新按钮状态
                    btn.toggleClass('btn-warning btn-outline-warning');
                    btn.html(res.favorite ? '★ 已收藏' : '☆ 收藏');
                    
                    // **修复**: 明确更新评分显示,包括取消收藏时清除评分
                    updateRatingDisplay(paperId, res.rating);
                    
                    // 更新卡片状态
                    updateCardFavoriteStatus(paperId, res.favorite, res.rating, res.favorite_count);
                }
            },
            error: function(xhr, status, error) {
                console.error('[收藏] AJAX 错误:', status, error);
                alert('操作失败,请重试');
            }
        });
    });

    $(document).on('click', '.rating-selector .rating-option', function() {
        const btn = $(this);
        const paperId = btn.closest('.rating-selector').data('id');
        const rating = btn.data('rating');
        
        $.ajax({
            url: '/set_rating',
            method: 'POST',
            contentType: 'application/json',
            data: JSON.stringify({ number: paperId, rating: rating }),
            success: function(res) {
                if (res.success) {
                    // 更新缓存的论文数据
                    if (papersData[paperId]) {
                        if (!papersData[paperId].favorited_by) {
                            papersData[paperId].favorited_by = {};
                        }
                        if (res.rating > 0) {
                            papersData[paperId].favorited_by[currentUser] = res.rating;
                        } else {
                            delete papersData[paperId].favorited_by[currentUser];
                        }
                    }
                    
                    // 更新收藏按钮状态
                    const favoriteBtn = $(`.toggle-favorite[data-id='${paperId}']`);
                    favoriteBtn.toggleClass('btn-warning btn-outline-warning', res.favorite);
                    favoriteBtn.html(res.favorite ? '★ 已收藏' : '☆ 收藏');
                    
                    // 更新评分显示
                    updateRatingDisplay(paperId, res.rating);
                    
                    // 更新卡片状态
                    updateCardFavoriteStatus(paperId, res.favorite, res.rating, res.favorite_count);
                }
            },
            error: function(xhr, status, error) {
                console.error('[评分] AJAX 错误:', status, error);
                alert('操作失败，请重试');
            }
        });
    });

    $(document).ready(function() {
        var backToTopButton = $('#backToTop');
        
        // 监听滚动事件
        $(window).scroll(function() {
            if ($(window).scrollTop() > 300) {
                backToTopButton.fadeIn();
            } else {
                backToTopButton.fadeOut();
            }
        });
        
        // 点击返回顶部
        backToTopButton.click(function() {
            $('html, body').animate({
                scrollTop: 0
            }, 600);
            return false;
        });
    });


// ========== 推荐论文功能 ==========
$(document).ready(function() {
    let currentRecommendations = null;
    
    // 权重滑块更新
    $('#keywordWeight').on('input', function() {
        const value = $(this).val();
        $('#keywordWeightValue').text(value);
        // 自动调整另一个滑块以保持总和为1
        const tfidfValue = (1 - parseFloat(value)).toFixed(1);
        $('#tfidfWeight').val(tfidfValue);
        $('#tfidfWeightValue').text(tfidfValue);
    });
    
    $('#tfidfWeight').on('input', function() {
        const value = $(this).val();
        $('#tfidfWeightValue').text(value);
        // 自动调整另一个滑块以保持总和为1
        const keywordValue = (1 - parseFloat(value)).toFixed(1);
        $('#keywordWeight').val(keywordValue);
        $('#keywordWeightValue').text(keywordValue);
    });
    
    // 获取推荐
    $('#getRecommendations').click(function() {
        const btn = $(this);
        const originalText = btn.html();
        
        // 获取参数
        const params = {
            top_n: parseInt($('#recommendCount').val()),
            days_range: parseInt($('#daysRange').val()),
            keyword_weight: parseFloat($('#keywordWeight').val()),
            tfidf_weight: parseFloat($('#tfidfWeight').val())
        };
        
        // 验证参数
        if (params.top_n < 1 || params.top_n > 100) {
            alert('推荐数量必须在1-100之间');
            return;
        }
        if (params.days_range < 1 || params.days_range > 365) {
            alert('时间范围必须在1-365天之间');
            return;
        }
        
        // 显示加载状态
        btn.prop('disabled', true).html('<i class="bi bi-hourglass-split me-1"></i>正在推荐...');
        $('#recommendResults').hide();
        $('#downloadRecommendations').hide();
        
        // 发送请求
        $.ajax({
            url: '/api/recommend_papers',
            method: 'POST',
            contentType: 'application/json',
            data: JSON.stringify(params),
            success: function(res) {
                if (res.success) {
                    currentRecommendations = res.recommendations;
                    displayRecommendations(res.recommendations);
                    $('#recommendResults').show();
                    $('#downloadRecommendations').show();
                } else {
                    alert(res.message || '推荐失败');
                }
            },
            error: function(xhr, status, error) {
                console.error('推荐失败:', error);
                alert('推荐失败，请稍后重试');
            },
            complete: function() {
                btn.prop('disabled', false).html(originalText);
            }
        });
    });
    
    // 显示推荐结果
    function displayRecommendations(recommendations) {
        const listContainer = $('#recommendList');
        listContainer.empty();
        
        if (!recommendations || recommendations.length === 0) {
            listContainer.html('<div class="text-muted text-center p-3">没有找到推荐的论文</div>');
            return;
        }
        
        recommendations.forEach((rec, index) => {
            const item = $(`
                <div class="list-group-item recommend-item">
                    <div class="d-flex w-100 justify-content-between align-items-start">
                        <div class="flex-grow-1">
                            <h6 class="mb-1">${index + 1}. ${rec.trans_title || rec.title}</h6>
                            <p class="mb-1 small text-muted">${rec.title}</p>
                            <small class="text-muted">
                                <i class="bi bi-calendar me-1"></i>${rec.date}
                                <i class="bi bi-tags ms-2 me-1"></i>${rec.keywords}
                            </small>
                        </div>
                        <small class="text-muted ms-2">得分: ${rec.score.toFixed(4)}</small>
                    </div>
                    <div class="mt-2 d-flex gap-2 align-items-center">
                        <a href="${rec.href}" target="_blank" class="btn btn-sm btn-outline-primary">
                            <i class="bi bi-box-arrow-up-right me-1"></i>查看论文
                        </a>
                        <div class="rating-selector d-inline-block" data-id="${rec.number}">
                            <button class="btn btn-sm ${rec.favorite ? 'btn-warning' : 'btn-outline-warning'} toggle-favorite"
                                data-id="${rec.number}">
                                ${rec.favorite ? '★ 已收藏' : '☆ 收藏'}
                            </button>
                            ${[1, 2, 3, 4].map(r => 
                                `<span class="rating-option rating-${r} ${rec.rating === r ? 'selected' : ''}" 
                                    data-rating="${r}"
                                    title="评分 ${r}">${r}</span>`
                            ).join('')}
                        </div>
                    </div>
                </div>
            `);
            listContainer.append(item);
        });
    }
    
    // 下载Excel
    $('#downloadRecommendations').click(function() {
        const btn = $(this);
        const originalText = btn.html();
        
        const params = {
            top_n: parseInt($('#recommendCount').val()),
            days_range: parseInt($('#daysRange').val()),
            keyword_weight: parseFloat($('#keywordWeight').val()),
            tfidf_weight: parseFloat($('#tfidfWeight').val())
        };
        
        btn.prop('disabled', true).html('<i class="bi bi-hourglass-split me-1"></i>生成中...');
        
        // 使用fetch下载文件
        fetch('/api/download_recommendations', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(params)
        })
        .then(response => {
            if (!response.ok) {
                throw new Error('下载失败');
            }
            return response.blob();
        })
        .then(blob => {
            // 创建下载链接
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `推荐论文_${new Date().getTime()}.xlsx`;
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            document.body.removeChild(a);
        })
        .catch(error => {
            console.error('下载失败:', error);
            alert('下载失败，请重试');
        })
        .finally(() => {
            btn.prop('disabled', false).html(originalText);
        });
    });
});

// ========== 主题切换功能 ==========
$(document).ready(function() {
    const themeToggle = $('#themeToggle');
    const themeDropdown = $('#themeDropdown');
    const html = $('html');
    
    // 主题配置
    const themes = {
        'light': { icon: 'bi-sun-fill', name: '亮绿' },
        'soft-light': { icon: 'bi-cloud-sun', name: '柔和' },
        'dark': { icon: 'bi-moon-stars-fill', name: '深邃' },
        'rich-dark': { icon: 'bi-stars', name: '暗紫' }
    };
    
    // 读取当前主题
    const currentTheme = html.attr('data-theme') || 'light';
    updateThemeUI(currentTheme);
    
    // 主题切换按钮点击 - 显示/隐藏下拉菜单
    themeToggle.click(function(e) {
        e.stopPropagation();
        themeDropdown.toggleClass('show');
    });
    
    // 点击主题选项
    $('.theme-option').click(function() {
        const theme = $(this).data('theme');
        applyTheme(theme);
        localStorage.setItem('theme', theme);
        themeDropdown.removeClass('show');
    });
    
    // 点击页面其他地方关闭下拉菜单
    $(document).click(function() {
        themeDropdown.removeClass('show');
    });
    
    // 阻止下拉菜单内部点击关闭
    themeDropdown.click(function(e) {
        e.stopPropagation();
    });
    
    // 应用主题
    function applyTheme(theme) {
        html.attr('data-theme', theme);
        updateThemeUI(theme);
    }
    
    // 更新主题UI
    function updateThemeUI(theme) {
        const config = themes[theme];
        if (!config) return;
        
        // 更新切换按钮
        themeToggle.find('.theme-icon')
            .removeClass()
            .addClass(`bi ${config.icon} theme-icon`);
        themeToggle.find('.theme-name').text(config.name);
        
        // 更新下拉菜单中的激活状态
        $('.theme-option').removeClass('active');
        $(`.theme-option[data-theme="${theme}"]`).addClass('active');
    }
});

    $(document).on('click', '.toggle-summary', function () {
        const btn = $(this);
        const paperId = btn.data('id');
        const content = $(`[id="summary-${paperId}"]`);

        if (content.length === 0) {
            console.warn(`❗ 没找到 #summary-${paperId}，请检查 ID 和 data-id 是否匹配`);
            return;
        }

        const currentMaxHeight = content.css('max-height');
        const scrollHeight = content.prop('scrollHeight');
        console.log(`当前 max-height: ${currentMaxHeight}`);
        console.log(`scrollHeight: ${scrollHeight}`);

        const isCollapsed = parseInt(currentMaxHeight) === 0;
        const targetHeight = isCollapsed ? scrollHeight + 'px' : '0px';
        content.css('max-height', targetHeight);
        btn.text(isCollapsed ? '隐藏摘要' : '显示摘要');
    });

    $(document).on('click', '.toggle-translation', function() {
        const btn = $(this);
        const paperId = btn.data('id');
        const content = $(`[id="trans-${paperId}"]`);
        
        // 检查当前状态 - 因为初始状态是展开的，所以逻辑需要反转
        const isExpanded = content.css('max-height') !== '0px';
        const targetHeight = isExpanded ? '0px' : 'none';
        
        // 使用CSS过渡而不是jQuery动画以提高性能
        content.css('max-height', targetHeight);
        btn.text(isExpanded ? '显示翻译' : '隐藏翻译');
    });

// 更新评分显示 - 保留这个正确的版本
function updateRatingDisplay(paperId, rating) {
    const selector = $(`.rating-selector[data-id='${paperId}']`);
    const ratingOptions = selector.find('.rating-option');
    
    // 移除所有选中状态
    ratingOptions.removeClass('selected');
    
    // 如果 rating > 0,则选中对应的评分
    if (rating > 0) {
        ratingOptions.filter(`[data-rating='${rating}']`).addClass('selected');
    }
    
    console.log(`[评分显示更新] paperId: ${paperId}, rating: ${rating}, 找到的评分选项数量: ${ratingOptions.length}`);
}

// 更新卡片中的收藏状态
function updateCardFavoriteStatus(paperId, isFavorite, rating, favoriteCount) {
    const card = $(`.paper-card-small[data-id="${paperId}"]`);
    if (!card.length) return;
    
    let quickActions = card.find('.quick-actions');
    if (!quickActions.length) {
        quickActions = $('<div class="quick-actions mt-2"></div>');
        card.find('.paper-meta').after(quickActions);
    }
    
    // 清空并重新构建状态显示
    quickActions.empty();
    
    if (isFavorite) {
        quickActions.append(`
            <span class="badge bg-warning text-dark">
                <i class="bi bi-star-fill"></i> 已收藏
            </span>
        `);
    }
    
    if (rating && rating > 0) {
        quickActions.append(`
            <span class="badge bg-success">
                评分: ${rating}
            </span>
        `);
    }
    
    if (favoriteCount && favoriteCount > 0) {
        quickActions.append(`
            <span class="badge bg-danger">
                <i class="bi bi-heart-fill"></i> ${favoriteCount}
            </span>
        `);
    }
}

// 标记不感兴趣
$(document).on('click', '.toggle-not-interested', function() {
    const btn = $(this);
    const paperId = btn.data('id');
    console.log('[不感兴趣] 点击按钮，paperId:', paperId);

    $.ajax({
        url: '/toggle_not_interested',
        method: 'POST',
        contentType: 'application/json',
        data: JSON.stringify({ number: paperId }),
        success: function(res) {
            console.log('[不感兴趣] AJAX 返回结果:', res);
            if (res.success) {
                btn.toggleClass('btn-danger btn-outline-danger');
                btn.html(res.not_interested ? '⨉ 不感兴趣' : '+ 不感兴趣');
                console.log(`[不感兴趣] 状态切换为: ${res.not_interested ? '已标记' : '取消标记'}`);
            } else {
                console.warn('[不感兴趣] 操作失败，服务器返回 success = false');
            }
        },
        error: function(xhr, status, error) {
            console.error('[不感兴趣] AJAX 错误:', status, error);
        }
    });
});

// 论文等级选择功能
$(document).on('click', '.rating-selector .rating-option', function() {
    const btn = $(this);
    const paperId = btn.closest('.rating-selector').data('id');
    const rating = btn.data('rating');
    console.log('[评分] 点击评分按钮，paperId:', paperId, '评分:', rating);

    $.ajax({
        url: '/set_rating',
        method: 'POST',
        contentType: 'application/json',
        data: JSON.stringify({ number: paperId, rating: rating }),
        success: function(res) {
            console.log('[评分] AJAX 返回结果:', res);
            if (res.success) {
                // 更新收藏按钮状态
                const favoriteBtn = $(`.toggle-favorite[data-id='${paperId}']`);
                favoriteBtn.toggleClass('btn-warning btn-outline-warning', res.favorite);
                favoriteBtn.html(res.favorite ? '★ 已收藏' : '☆ 收藏');
                console.log(`[评分] 收藏状态同步更新为: ${res.favorite ? '已收藏' : '未收藏'}`);
                
                // 更新评分显示
                updateRatingDisplay(paperId, res.rating);
                
                // ===== 新增: 更新卡片中的收藏和评分状态显示 =====
                updateCardFavoriteStatus(paperId, res.favorite, res.rating);
            } else {
                console.warn('[评分] 操作失败，服务器返回 success = false');
            }
        },
        error: function(xhr, status, error) {
            console.error('[评分] AJAX 错误:', status, error);
        }
    });
});

    // function updateRatingDisplay(paperId, rating) {
    //     const selector = $(`.rating-selector[data-id='${paperId}'] .rating-option`);
    //     selector.removeClass('selected');
    //     selector.filter(`[data-rating='${rating}']`).addClass('selected');
    // }
});

let datePicker;
let startDatePicker;
let endDatePicker;
let allDatesLoaded = false;
let currentPage = 1;
let isLoadingDates = false;

// 过滤功能相关代码
$(document).ready(function() {
    // 搜索表单提交
    $('#searchForm').on('submit', function(e) {
        e.preventDefault();
        applyFilters();
    });
    
    // 关键词复选框变化
    $('.keyword-checkbox').on('change', function() {
        applyFilters();
    });
    
    // 实时搜索（可选，延迟输入）
    let searchTimeout;
    $('#searchInput').on('input', function() {
        clearTimeout(searchTimeout);
        searchTimeout = setTimeout(function() {
            // 可以启用实时搜索，但这里为了性能考虑暂时禁用
            // applyFilters();
        }, 500);
    });
});

// 应用排序
function applySort() {
    const sortBy = $('#sortBy').val();
    const urlParams = new URLSearchParams(window.location.search);
    
    if (sortBy && sortBy !== 'default') {
        urlParams.set('sort_by', sortBy);
    } else {
        urlParams.delete('sort_by');
    }
    
    // 重置页码
    urlParams.set('page', '1');
    
    // 跳转到新URL
    window.location.href = window.location.pathname + '?' + urlParams.toString();
}

// 应用过滤器
function applyFilters() {
    const urlParams = new URLSearchParams(window.location.search);
    const baseUrl = window.location.pathname;
    
    // 保留原有参数
    const newParams = new URLSearchParams();
    
    // 保留日期或会议参数
    if (urlParams.get('date')) {
        newParams.set('date', urlParams.get('date'));
    }
    // 修复：保留日期范围参数
    if (urlParams.get('start_date')) {
        newParams.set('start_date', urlParams.get('start_date'));
    }
    if (urlParams.get('end_date')) {
        newParams.set('end_date', urlParams.get('end_date'));
    }
    if (urlParams.get('type')) {
        newParams.set('type', urlParams.get('type'));
    }
    if (urlParams.get('venue')) {
        newParams.set('venue', urlParams.get('venue'));
    }
    
    // 保留排序参数
    if (urlParams.get('sort_by')) {
        newParams.set('sort_by', urlParams.get('sort_by'));
    }
    
    // 添加搜索参数
    const searchValue = $('#searchInput').val().trim();
    if (searchValue) {
        newParams.set('search', searchValue);
    }
    
    // 添加选中的关键词
    const selectedKeywords = [];
    $('.keyword-checkbox:checked').each(function() {
        selectedKeywords.push($(this).val());
    });
    
    selectedKeywords.forEach(keyword => {
        newParams.append('keywords', keyword);
    });
    
    // 重置页码
    newParams.set('page', '1');
    
    // 跳转到新URL
    window.location.href = baseUrl + '?' + newParams.toString();
}

// 清除搜索
function clearSearch() {
    $('#searchInput').val('');
    applyFilters();
}

// 清除关键词过滤
function clearKeywords() {
    $('.keyword-checkbox').prop('checked', false);
    applyFilters();
}

// 清除所有过滤器
function clearAllFilters() {
    $('#searchInput').val('');
    $('.keyword-checkbox').prop('checked', false);
    
    const urlParams = new URLSearchParams(window.location.search);
    const baseUrl = window.location.pathname;
    const newParams = new URLSearchParams();
    
    // 只保留基本的导航参数
    if (urlParams.get('date')) {
        newParams.set('date', urlParams.get('date'));
    }
    if (urlParams.get('type')) {
        newParams.set('type', urlParams.get('type'));
    }
    if (urlParams.get('venue')) {
        newParams.set('venue', urlParams.get('venue'));
    }
    
    window.location.href = baseUrl + '?' + newParams.toString();
}

// 初始化日期选择器
function initDatePicker(initialDates) {
    const urlParams = new URLSearchParams(window.location.search);
    const currentDate = urlParams.get('date') || initialDates[0];
    const startDate = urlParams.get('start_date');
    const endDate = urlParams.get('end_date');
    
    // 如果URL中有日期范围参数，切换到范围模式
    if (startDate && endDate) {
        $('#dateRangeToggle').prop('checked', true);
        toggleDateRangeMode(true);
    }
    
    // 单日期选择器
    datePicker = flatpickr("#datePicker", {
        locale: "zh",
        mode: "single",
        dateFormat: "Y-m-d",
        defaultDate: currentDate,
        enable: initialDates,
        onOpen: function(selectedDates, dateStr, instance) {
            if (!allDatesLoaded) {
                loadMoreDates();
            }
        },
        onChange: function(selectedDates, dateStr) {
            if(selectedDates.length > 0) {
                const params = new URLSearchParams(window.location.search);
                params.set('date', dateStr);
                params.delete('type');
                params.delete('venue');
                params.delete('start_date');
                params.delete('end_date');
                params.set('page', '1');
                
                window.location.href = '?' + params.toString();
            }
        }
    });
    
    // 开始日期选择器
    startDatePicker = flatpickr("#startDatePicker", {
        locale: "zh",
        mode: "single",
        dateFormat: "Y-m-d",
        defaultDate: startDate || null,
        enable: initialDates,
        onOpen: function(selectedDates, dateStr, instance) {
            if (!allDatesLoaded) {
                loadMoreDates();
            }
        },
        onChange: function(selectedDates, dateStr) {
            // 更新结束日期的最小可选日期
            if (endDatePicker && dateStr) {
                endDatePicker.set('minDate', dateStr);
            }
        }
    });
    
    // 结束日期选择器
    endDatePicker = flatpickr("#endDatePicker", {
        locale: "zh",
        mode: "single",
        dateFormat: "Y-m-d",
        defaultDate: endDate || null,
        enable: initialDates,
        onOpen: function(selectedDates, dateStr, instance) {
            if (!allDatesLoaded) {
                loadMoreDates();
            }
        },
        onChange: function(selectedDates, dateStr) {
            // 更新开始日期的最大可选日期
            if (startDatePicker && dateStr) {
                startDatePicker.set('maxDate', dateStr);
            }
        }
    });
}

// Toggle Switch 事件处理
$(document).ready(function() {
    $('#dateRangeToggle').change(function() {
        const isRangeMode = $(this).is(':checked');
        toggleDateRangeMode(isRangeMode);
        
        // 保存用户偏好
        localStorage.setItem('dateRangeMode', isRangeMode);
    });
    
    // 恢复用户偏好
    const savedMode = localStorage.getItem('dateRangeMode') === 'true';
    if (savedMode && !new URLSearchParams(window.location.search).has('start_date')) {
        $('#dateRangeToggle').prop('checked', true);
        toggleDateRangeMode(true);
    }
});

// 切换日期选择模式
function toggleDateRangeMode(isRangeMode) {
    if (isRangeMode) {
        $('#singleDatePicker').hide();
        $('#rangeDatePicker').show();
    } else {
        $('#singleDatePicker').show();
        $('#rangeDatePicker').hide();
    }
}

// 应用日期范围
function applyDateRange() {
    const startDate = $('#startDatePicker').val();
    const endDate = $('#endDatePicker').val();
    
    if (!startDate || !endDate) {
        alert('请选择开始日期和结束日期');
        return;
    }
    
    if (new Date(startDate) > new Date(endDate)) {
        alert('开始日期不能晚于结束日期');
        return;
    }
    
    const params = new URLSearchParams(window.location.search);
    params.delete('date');
    params.delete('type');
    params.delete('venue');
    params.set('start_date', startDate);
    params.set('end_date', endDate);
    params.set('page', '1');
    
    window.location.href = '?' + params.toString();
}

// 清除单日期
function clearDate() {
    const params = new URLSearchParams(window.location.search);
    params.delete('date');
    params.delete('type');
    params.delete('venue');
    params.set('page', '1');
    
    const queryString = params.toString();
    window.location.href = window.location.pathname + (queryString ? '?' + queryString : '');
}

// 清除开始日期
function clearStartDate() {
    startDatePicker.clear();
}

// 清除结束日期
function clearEndDate() {
    endDatePicker.clear();
}

// 视图切换功能
$(document).ready(function() {
    // 视图切换事件处理
    $('input[name="viewMode"]').change(function() {
        const viewMode = $(this).attr('id');
        const paperContainer = $('#paper-list');
        
        if (viewMode === 'listView') {
            switchToListView(paperContainer);
        } else {
            switchToGridView(paperContainer);
        }
        
        // 保存用户偏好到本地存储
        localStorage.setItem('preferredViewMode', viewMode);
    });
    
    // 页面加载时应用用户偏好的视图模式
    const savedViewMode = localStorage.getItem('preferredViewMode');
    if (savedViewMode) {
        $(`#${savedViewMode}`).prop('checked', true);
        const paperContainer = $('#paper-list');
        
        if (savedViewMode === 'listView') {
            switchToListView(paperContainer);
        } else {
            switchToGridView(paperContainer);
        }
    }
});

function switchToGridView(container) {
    container.removeClass('paper-list').addClass('paper-grid');
    
    container.find('.paper-card-small').each(function() {
        const $card = $(this);
        $card.removeClass('paper-card-list');
        
        // 重构HTML结构为网格视图
        const content = $card.find('.paper-content');
        if (content.length > 0) {
            // 将内容从 .paper-content 中移出，直接放在卡片根部
            const title = content.find('.card-title');
            const titleEn = content.find('.paper-title-en');
            const keywords = content.find('.paper-keywords');
            
            $card.prepend(title);
            title.after(titleEn);
            titleEn.after(keywords);
            
            content.remove();
        }
        
        // 调整meta区域的结构
        const meta = $card.find('.paper-meta');
        meta.removeClass('paper-meta').addClass('paper-meta');
        
        const metaLeft = meta.find('.paper-meta-left');
        if (metaLeft.length > 0) {
            metaLeft.children().unwrap();
        }
    });
}

function switchToListView(container) {
    container.removeClass('paper-grid').addClass('paper-list');
    
    container.find('.paper-card-small').each(function() {
        const $card = $(this);
        $card.addClass('paper-card-list');
        
        // 重构HTML结构为列表视图
        const title = $card.find('.card-title').first();
        const titleEn = $card.find('.paper-title-en').first();
        const keywords = $card.find('.paper-keywords, .mb-2').first();
        const meta = $card.find('.paper-meta').first();
        const quickActions = meta.find('.quick-actions').first();
        
        // 创建内容容器
        if ($card.find('.paper-content').length === 0) {
            const contentWrapper = $('<div class="paper-content"></div>');
            
            // 移动主要内容到容器中
            title.appendTo(contentWrapper);
            titleEn.appendTo(contentWrapper);
            
            // 处理关键词
            if (keywords.length > 0) {
                keywords.addClass('paper-keywords').appendTo(contentWrapper);
            }
            
            $card.prepend(contentWrapper);
        }
        
        // 重组meta区域
        const authors = meta.find('.paper-authors');
        const date = meta.find('.small').not('.paper-authors');
        
        if (meta.find('.paper-meta-left').length === 0) {
            const metaLeft = $('<div class="paper-meta-left"></div>');
            authors.appendTo(metaLeft);
            date.appendTo(metaLeft);
            
            meta.empty();
            metaLeft.appendTo(meta);
            quickActions.appendTo(meta);
        }
    });
}



// function initDatePicker(initialDates) {
//     // 从 URL 中获取当前选中的日期
//     const urlParams = new URLSearchParams(window.location.search);
//     const currentDate = urlParams.get('date') || initialDates[0];
    
//     datePicker = flatpickr("#datePicker", {
//         locale: "zh",
//         mode: "single",
//         dateFormat: "Y-m-d",
//         defaultDate: currentDate,
//         enable: initialDates,
//         onOpen: function(selectedDates, dateStr, instance) {
//             // 只有在第一次打开日期选择器时加载所有日期
//             if (!allDatesLoaded) {
//                 loadMoreDates();
//             }
//         },
//         onChange: function(selectedDates, dateStr) {
//             if(selectedDates.length > 0) {
//                 // 使用 dateStr 而不是 Date 对象，避免时区问题
//                 // dateStr 已经是 "YYYY-MM-DD" 格式
//                 window.location.href = `?date=${dateStr}`;
//             }
//         }
//     });
// }

function loadMoreDates() {
    if (isLoadingDates || allDatesLoaded) return;
    
    isLoadingDates = true;
    
    // 在加载时显示加载状态
    const datepicker = document.querySelector(".flatpickr-calendar");
    if (datepicker) {
        const loadingMsg = document.createElement("div");
        loadingMsg.id = "date-loading";
        loadingMsg.textContent = "正在加载更多日期...";
        loadingMsg.style.padding = "8px";
        loadingMsg.style.textAlign = "center";
        loadingMsg.style.color = "#666";
        datepicker.appendChild(loadingMsg);
    }
    
    $.get(`/api/available_dates?page=${currentPage}&limit=100`, function(data) {
        const newDates = data.dates;
        const hasMore = data.has_more;
        
        // 移除加载状态
        $("#date-loading").remove();
        
        if (newDates.length > 0) {
            // 获取当前已启用的日期
            const currentDates = datePicker.config.enable;
            // 合并新日期
            const updatedDates = [...currentDates, ...newDates];
            // 更新日期选择器
            datePicker.set('enable', updatedDates);
            
            currentPage++;
            
            if (!hasMore) {
                allDatesLoaded = true;
            }
        } else {
            allDatesLoaded = true;
        }
        
        isLoadingDates = false;
    });
}


// 初始化日期选择器 - 使用最近的日期
$.get('/api/recent_dates', function(data) {
    if (data && data.dates) {
        initDatePicker(data.dates);
    }
});

// 论文卡片和模态框交互
$(document).ready(function() {
    
});


// ========== 收藏导出功能 ==========
$(document).ready(function() {
    // 导出按钮点击事件
    $('#confirmExport').click(function() {
        const btn = $(this);
        const originalText = btn.html();
        
        // 获取选中的评分
        const selectedRatings = [];
        $('.export-rating-check:checked').each(function() {
            selectedRatings.push(parseInt($(this).val()));
        });
        
        // 验证
        if (selectedRatings.length === 0) {
            $('#exportWarningText').text('请至少选择一个评分');
            $('#exportWarning').show();
            return;
        }
        
        const daysRange = parseInt($('#daysRange').val());
        if (daysRange < 1 || daysRange > 365) {
            $('#exportWarningText').text('时间范围必须在1-365天之间');
            $('#exportWarning').show();
            return;
        }
        
        $('#exportWarning').hide();
        
        // 显示加载状态
        btn.prop('disabled', true).html('<i class="bi bi-hourglass-split me-1"></i>生成中...');
        
        // 发送请求
        const params = {
            ratings: selectedRatings,
            days_range: daysRange
        };
        
        fetch('/api/export_favorites', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(params)
        })
        .then(response => {
            if (!response.ok) {
                return response.json().then(err => {
                    throw new Error(err.message || '导出失败');
                });
            }
            return response.blob();
        })
        .then(blob => {
            // 创建下载链接
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `我的收藏_${new Date().getTime()}.xlsx`;
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            document.body.removeChild(a);
            
            // 关闭模态框
            $('#exportModal').modal('hide');
        })
        .catch(error => {
            console.error('导出失败:', error);
            $('#exportWarningText').text(error.message || '导出失败，请重试');
            $('#exportWarning').show();
        })
        .finally(() => {
            btn.prop('disabled', false).html(originalText);
        });
    });
    
    // 模态框关闭时重置警告
    $('#exportModal').on('hidden.bs.modal', function() {
        $('#exportWarning').hide();
    });
});

// ========== 初始化 Bootstrap Tooltips ==========
$(document).ready(function() {
    // 初始化所有 tooltip
    var tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'));
    var tooltipList = tooltipTriggerList.map(function (tooltipTriggerEl) {
        return new bootstrap.Tooltip(tooltipTriggerEl, {
            html: true,
            trigger: 'hover focus'
        });
    });
});

$(document).ready(function() {
    // 权重滑块联动
    $('#keywordWeight').on('input', function() {
        const value = $(this).val();
        $('#keywordWeightValue').text(value);
        const tfidfValue = (1 - parseFloat(value)).toFixed(1);
        $('#tfidfWeight').val(tfidfValue);
        $('#tfidfWeightValue').text(tfidfValue);
    });
    
    $('#tfidfWeight').on('input', function() {
        const value = $(this).val();
        $('#tfidfWeightValue').text(value);
        const keywordValue = (1 - parseFloat(value)).toFixed(1);
        $('#keywordWeight').val(keywordValue);
        $('#keywordWeightValue').text(keywordValue);
    });
    
    // 提交推荐表单
    $('#recommendForm').submit(function(e) {
        e.preventDefault();
        
        const params = {
            top_n: parseInt($('#recommendCount').val()),
            days_range: parseInt($('#daysRange').val()),
            keyword_weight: parseFloat($('#keywordWeight').val()),
            tfidf_weight: parseFloat($('#tfidfWeight').val())
        };
        
        // 构建URL参数
        const urlParams = new URLSearchParams(params);
        window.location.href = '/recommendations?' + urlParams.toString();
    });
    
    // 下载Excel
    $('#downloadRecommendations').click(function() {
        const btn = $(this);
        const originalText = btn.html();
        
        const params = {
            top_n: parseInt($('#recommendCount').val()),
            days_range: parseInt($('#daysRange').val()),
            keyword_weight: parseFloat($('#keywordWeight').val()),
            tfidf_weight: parseFloat($('#tfidfWeight').val())
        };
        
        btn.prop('disabled', true).html('<i class="bi bi-hourglass-split me-1"></i>生成中...');
        
        fetch('/api/download_recommendations', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(params)
        })
        .then(response => {
            if (!response.ok) throw new Error('下载失败');
            return response.blob();
        })
        .then(blob => {
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `推荐论文_${new Date().getTime()}.xlsx`;
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            document.body.removeChild(a);
        })
        .catch(error => {
            console.error('下载失败:', error);
            alert('下载失败，请重试');
        })
        .finally(() => {
            btn.prop('disabled', false).html(originalText);
        });
    });
});
