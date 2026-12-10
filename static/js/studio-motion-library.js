/* Reference library for the Animation projects page. */
(() => {
    'use strict';

    const byId = id => document.getElementById(id);
    const modeTabs = byId('motionModeTabs');
    const requestedModule = new URLSearchParams(location.search).get('module');
    if (!modeTabs || (requestedModule !== null && requestedModule.trim().toLowerCase() !== 'motion')) {
        if (modeTabs) modeTabs.hidden = true;
        return;
    }

    const main = modeTabs.closest('main');
    const library = byId('motionLibraryView');
    const grid = byId('motionLibraryGrid');
    const sourceTabs = byId('motionSourceTabs');
    const sourcePanel = byId('motionSourcePanel');
    const search = byId('motionLibrarySearch');
    const category = byId('motionLibraryCategory');
    const specimen = byId('motionSpecimenText');
    const listStatus = byId('motionLibraryState');
    const inspector = byId('motionInspector');
    const inspectorActions = byId('motionInspectorActions');
    const inspectorBody = byId('motionInspectorBody');
    const lightbox = byId('motionLightbox');
    const lightboxMedia = byId('motionLightboxMedia');
    const detail = byId('motionDetailDialog');
    const detailBody = byId('motionDetailBody');
    const confirmDialog = byId('motionConfirmDialog');
    const upload = byId('motionUploadDialog');
    const uploadForm = byId('motionUploadForm');
    const basketList = byId('motionBasketItems');
    const basketProject = byId('motionBasketProject');
    const preferencesBody = byId('motionPreferencesBody');
    const preferencesDocument = byId('motionPreferencesDocument');
    const preferencesNotice = byId('motionPreferencesStatus');
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
    const sources = [
        ['personal-picks', '我的精选对标', 'My reference picks', 'bookmark'],
        ['openmotion', '实拍动效模板', 'Live-action motion templates', 'film'],
        ['motion-prompt', '可播代码动效', 'Playable motion sketches', 'clapperboard'],
        ['styles', '视觉风格画廊', 'Visual style gallery', 'palette'],
        ['overlay', '表达叠层模板', 'Expression overlays', 'layers'],
        ['atlas', '视觉效果词典', 'Visual effects atlas', 'book-open'],
        ['typography', '内置字体样张', 'Type specimens', 'type'],
        ['favorites', '我的收藏', 'Favorites', 'heart'],
    ];
    const sourceLabel = source => {
        const entry = sources.find(([id]) => id === source);
        return entry ? tr(entry[1], entry[2]) : source;
    };
    const categoryEntries = source => list(state.overview?.categories?.[source.replaceAll('-', '_')]);
    const views = { projects: byId('motionProjectsView'), library, preferences: byId('motionPreferencesView') };
    const endpoint = '/api/studio/motion/library';
    const pageSize = 24;
    const basketLimit = 8;
    const state = {
        mode: '', source: 'personal-picks', category: '', expanded: new Set(), total: 0, page: 1, pages: 1, items: [], listPhase: '',
        overview: null, favorites: null, favoriteBusy: new Set(),
        basket: null, basketOpen: false, basketBusy: new Set(), basketNotes: new Map(), basketCommand: false,
        pickSaves: new Set(), pickDrafts: new Map(),
        prefs: null, prefsBusy: false, selectedId: null, detailItem: null, detailFocus: null,
        uploadFile: null, uploading: false,
    };
    let itemsRequest;
    let overviewRequest;
    let stateRequest;
    let stateQueue = Promise.resolve();
    let searchTimer;
    let projectsRequest;
    let hoveredCard;

    const tr = (zh, en) => String(window.StudioI18n?.lang?.() || document.documentElement.lang).startsWith('en') ? en : zh;
    const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
        ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
    const icon = name => `<i data-lucide="${name}" aria-hidden="true"></i>`;
    const icons = () => window.lucide?.createIcons();
    const list = value => Array.isArray(value) ? value : [];
    const labels = value => [...new Set((Array.isArray(value) ? value : String(value ?? '').split(/[,，\n]/))
        .map(part => part.trim()).filter(Boolean))];

    function webUrl(value, sameOrigin = false) {
        if (typeof value !== 'string' || !value.trim()) return '';
        try {
            const url = new URL(value, location.href);
            if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return '';
            return !sameOrigin || url.origin === location.origin ? url.href : '';
        } catch {
            return '';
        }
    }

    async function api(path, options = {}) {
        const response = await fetch(path.startsWith('/api/') ? path : endpoint + path, {
            cache: 'no-store', ...options,
        });
        if (response.status === 204) return null;
        const data = await response.json().catch(() => null);
        if (response.ok && data !== null) return data;
        if (response.ok) throw new Error(tr('工作台返回的数据无法读取。', 'The workspace returned unreadable data.'));
        const reason = data?.detail ?? data?.message;
        const message = typeof reason === 'string' && reason !== 'Not Found' ? reason :
            list(reason).map(entry => entry.msg).filter(Boolean).join(' · ');
        const fallback = response.status === 404 && ['/overview', '/items', '/preferences'].some(prefix => path.startsWith(prefix))
            ? tr('参考库接口暂不可用。', 'The reference library service is unavailable.')
            : tr('请求失败。', 'The request failed.');
        throw new Error(`${message || fallback} (HTTP ${response.status})`);
    }

    function send(path, method, payload) {
        return api(path, {
            method,
            ...(payload === undefined ? {} : {
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            }),
        });
    }

    function status(node, message = '', error = false) {
        node.textContent = message;
        node.hidden = !message;
        node.dataset.error = String(error);
    }

    function feedback(message = '', error = false, control) {
        const target = control && inspector.contains(control) ? byId('motionInspectorStatus') : byId('motionLibraryFeedback');
        status(target, message, error);
    }

    function bindTabs(group, choose) {
        group.addEventListener('click', event => {
            const tab = event.target.closest('[role="tab"]');
            if (tab && group.contains(tab)) choose(tab);
        });
        group.addEventListener('keydown', event => {
            const tabs = [...group.querySelectorAll('[role="tab"]')];
            const index = tabs.indexOf(event.target);
            if (index < 0) return;
            const steps = group.getAttribute('aria-orientation') === 'vertical'
                ? { ArrowUp: -1, ArrowDown: 1 } : { ArrowLeft: -1, ArrowRight: 1 };
            let next = index;
            if (event.key === 'Home') next = 0;
            else if (event.key === 'End') next = tabs.length - 1;
            else if (event.key in steps) next = (index + tabs.length + steps[event.key]) % tabs.length;
            else return;
            event.preventDefault();
            const id = tabs[next].id;
            choose(tabs[next]);
            byId(id)?.focus();
        });
    }

    function selectTabs(group, property, value) {
        for (const tab of group.querySelectorAll('[role="tab"]')) {
            const active = tab.dataset[property] === value;
            tab.setAttribute('aria-selected', String(active));
            tab.classList.toggle('active', active);
            tab.tabIndex = active ? 0 : -1;
        }
    }

    function hashMode(url) {
        const value = url.hash.slice(1).replace(/^tab=/, '');
        return Object.hasOwn(views, value) ? value : '';
    }

    function modeFromUrl() {
        const url = new URL(location.href);
        const mode = hashMode(url) || url.searchParams.get('tab');
        return Object.hasOwn(views, mode) ? mode : 'projects';
    }

    function setMode(mode, writeUrl = false) {
        if (state.mode === mode) return;
        const previousView = views[state.mode];
        const restoreFocus = previousView?.contains(document.activeElement);
        pausePreviews();
        if (lightbox.open) lightbox.close();
        clearTimeout(searchTimer);
        if (confirmDialog.open) confirmDialog.close('cancel');
        if (detail.open) detail.close();
        if (upload.open) upload.close();
        state.mode = mode;
        main.dataset.motionView = mode;
        for (const [key, panel] of Object.entries(views)) panel.hidden = key !== mode;
        selectTabs(modeTabs, 'mode', mode);
        if (restoreFocus) modeTabs.querySelector('[aria-selected="true"]').focus();
        if (writeUrl) {
            const url = new URL(location.href);
            if (hashMode(url)) url.hash = '';
            url.searchParams.set('tab', mode);
            history.pushState(null, '', url);
        }
        if (mode === 'library') {
            loadOverview();
            loadUserState();
            loadItems();
        } else {
            itemsRequest?.abort();
            if (mode === 'preferences') loadPreferences();
        }
    }

    function renderSourceTabs() {
        const focusedId = sourceTabs.contains(document.activeElement) ? document.activeElement.id : '';
        sourceTabs.innerHTML = sources.map(([source, zh, en, symbol]) => {
            const categories = categoryEntries(source);
            const active = state.source === source;
            const expanded = state.expanded.has(source);
            const label = tr(zh, en);
            const count = source === 'favorites'
                ? state.favorites?.size ?? state.overview?.favorites_count
                : state.overview?.counts?.[source.replaceAll('-', '_')];
            const expandLabel = expanded ? tr(`收起 ${label}`, `Collapse ${label}`) : tr(`展开 ${label}`, `Expand ${label}`);
            return `<div class="tree-branch" role="presentation">
                <div class="tree-sort-line" role="presentation">
                    <button id="motionSource-${source}" type="button" role="tab" aria-controls="${sourcePanel.id}"
                        aria-selected="${active}" tabindex="${active ? 0 : -1}" data-source="${source}" title="${esc(label)}"
                        class="tree-row tree-parent ${active ? (state.category ? 'contains-active' : 'active') : ''}">
                        <span class="tree-row-icon">${icon(symbol)}</span><span class="tree-row-name">${esc(label)}</span>
                        <span class="tree-row-count">${count ?? '—'}</span>
                    </button>
                    ${categories.length ? `<button id="motionExpand-${source}" class="asset-icon-btn motion-icon-btn motion-expand" type="button"
                        data-expand="${source}" aria-expanded="${expanded}" aria-controls="motionCategories-${source}"
                        title="${esc(expandLabel)}" aria-label="${esc(expandLabel)}">${icon('chevron-down')}</button>` : ''}
                </div>
                ${categories.length ? `<div id="motionCategories-${source}" class="tree-children" aria-label="${esc(label)}" role="group" ${expanded ? '' : 'hidden'}>
                    ${categories.map((name, index) => {
                        const selected = active && name === state.category;
                        return `<button id="motionCategory-${source}-${index}" class="tree-row tree-child ${selected ? 'active' : ''}" type="button"
                            data-category-source="${source}" data-category="${esc(name)}" aria-pressed="${selected}" title="${esc(name)}">
                            <span class="tree-elbow"></span><span class="tree-row-icon">${icon('folder')}</span><span class="tree-row-name">${esc(name)}</span>
                        </button>`;
                    }).join('')}
                </div>` : ''}
            </div>`;
        }).join('');
        sourcePanel.setAttribute('aria-labelledby', `motionSource-${state.source}`);
        const counts = state.overview?.counts;
        byId('motionLibraryTotal').textContent = counts
            ? countLabel(Object.values(counts).reduce((total, count) => total + count, 0)) : '';
        if (focusedId) byId(focusedId)?.focus({ preventScroll: true });
        icons();
    }

    function countLabel(count) {
        return tr(`${count} 项参考`, `${count} reference${count === 1 ? '' : 's'}`);
    }

    function renderHeading() {
        const name = [sourceLabel(state.source), state.category].filter(Boolean).join(' / ');
        const heading = byId('motionLibraryHeading');
        heading.textContent = name;
        heading.title = name;
        byId('motionLibraryResults').textContent = state.listPhase === 'ready' ? countLabel(state.total) : '';
    }

    function renderFilters() {
        category.replaceChildren(new Option(tr('全部分类', 'All categories'), ''));
        for (const name of categoryEntries(state.source)) category.add(new Option(name, name));
        category.value = state.category;
        byId('motionSpecimenField').hidden = state.source !== 'typography';
        renderHeading();
    }

    function setSource(source, { reset = false, filter = '' } = {}) {
        const changed = source !== state.source || filter !== state.category;
        state.expanded.add(source);
        state.source = source;
        state.category = filter;
        if (reset) search.value = '';
        renderSourceTabs();
        renderFilters();
        if (!changed && !reset) return;
        clearTimeout(searchTimer);
        feedback();
        state.page = 1;
        loadItems({ resetScroll: true });
    }

    async function loadOverview() {
        const request = {};
        overviewRequest = request;
        const notice = byId('motionOverviewStatus');
        try {
            const data = await api('/overview');
            if (overviewRequest !== request) return;
            state.overview = data;
            renderSourceTabs();
            renderFilters();
            status(notice);
        } catch (error) {
            if (overviewRequest !== request) return;
            status(notice, `${tr('读取参考库概览失败。', 'Could not read the library overview.')} ${error.message}`, true);
        }
    }

    function pagination() {
        byId('motionLibraryPages').hidden = state.listPhase !== 'ready' || !state.items.length;
        byId('motionLibraryPrev').disabled = state.page <= 1;
        byId('motionLibraryNext').disabled = state.page >= state.pages;
        byId('motionLibraryPageLabel').textContent = tr(`第 ${state.page} 页，共 ${state.pages} 页`, `Page ${state.page} of ${state.pages}`);
    }

    function renderListStatus() {
        listStatus.replaceChildren();
        listStatus.hidden = (state.listPhase === 'ready' && state.items.length > 0) || (state.listPhase === 'loading' && grid.childElementCount > 0);
        if (listStatus.hidden) return;
        if (state.listPhase === 'loading') {
            listStatus.textContent = tr('正在读取参考…', 'Loading references…');
        } else if (state.listPhase === 'error') {
            listStatus.innerHTML = `<strong>${tr('参考读取失败', 'Could not load references')}</strong>
                <span class="motion-status">${esc(state.listError)}</span>
                <button type="button" class="asset-btn motion-btn" data-action="retry">${tr('重新读取', 'Retry')}</button>`;
        } else if (!state.items.length) {
            if (state.source === 'personal-picks' && !search.value.trim()) {
                listStatus.innerHTML = `<button class="motion-drop" type="button" data-action="upload">
                    ${icon('upload')}<strong>${tr('把喜欢的动画收进来', 'Keep the animations you like')}</strong>
                    <span>${tr('拖放视频或图片，也可以点击选文件。', 'Drop a video or image, or click to choose a file.')}</span></button>
                    <div class="motion-form-actions">
                        <button type="button" class="asset-btn motion-btn" data-jump="openmotion">${tr('浏览实拍动效模板', 'Browse live-action templates')}</button>
                        <button type="button" class="asset-btn motion-btn" data-jump="motion-prompt">${tr('浏览可播代码动效', 'Browse playable sketches')}</button>
                    </div>`;
                bindDrop(listStatus.querySelector('.motion-drop'), file => openUpload(file));
                icons();
            } else {
                listStatus.textContent = state.source === 'favorites' && !search.value.trim()
                    ? tr('点击参考上的爱心，即可在这里查看。', 'Use the heart on a reference to keep it here.')
                    : tr('没有匹配的参考。可以换个关键词或分类。', 'No matching references. Try another search or category.');
            }
        }
    }

    async function loadItems({ resetScroll = false } = {}) {
        if (state.mode !== 'library') return;
        itemsRequest?.abort();
        const request = new AbortController();
        itemsRequest = request;
        stopCardHover();
        cardObserver?.disconnect();
        if (resetScroll) grid.parentElement.scrollTop = 0;
        const requestedPage = state.page;
        const params = new URLSearchParams({
            source: state.source, category: state.category, q: search.value.trim(),
            page: requestedPage, page_size: pageSize,
        });
        state.listPhase = 'loading';
        grid.setAttribute('aria-busy', 'true');
        // Keep pagination mounted while a page request is in flight so it retains focus.
        for (const id of ['motionLibraryPrev', 'motionLibraryNext']) byId(id).setAttribute('aria-disabled', 'true');
        const listKey = params.toString();
        const keepCards = !resetScroll && grid.dataset.listKey === listKey && grid.childElementCount > 0;
        if (!keepCards) grid.replaceChildren();
        grid.inert = true;
        renderHeading();
        renderListStatus();
        try {
            const data = await api(`/items?${params}`, { signal: request.signal });
            if (request.signal.aborted || request !== itemsRequest) return;
            if (!Array.isArray(data.items) || !Number.isFinite(data.total)) {
                throw new Error(tr('参考列表格式异常。', 'The item list has an unexpected format.'));
            }
            state.items = data.items;
            state.total = data.total;
            state.pages = Math.max(1, Math.ceil(data.total / pageSize));
            state.page = Math.max(1, Number(data.page) || requestedPage);
            if (state.page > state.pages) {
                state.page = state.pages;
                return loadItems();
            }
            state.listPhase = 'ready';
            grid.dataset.listKey = listKey;
            renderCards();
            const selected = state.items.find(item => item.id === state.selectedId) ?? state.items[0];
            selectItem(selected);
        } catch (error) {
            if (request.signal.aborted || request !== itemsRequest) return;
            state.items = [];
            grid.replaceChildren();
            state.listPhase = 'error';
            state.listError = error.message;
            selectItem(null);
        } finally {
            if (!request.signal.aborted && request === itemsRequest) {
                grid.inert = false;
                grid.setAttribute('aria-busy', 'false');
                for (const id of ['motionLibraryPrev', 'motionLibraryNext']) byId(id).removeAttribute('aria-disabled');
                renderHeading();
                renderListStatus();
                pagination();
            }
        }
    }

    const previewKinds = {
        video: ['film', '视频', 'Video'],
        canvas: ['clapperboard', '代码动效', 'Code motion'],
        image: ['image', '图片', 'Image'],
        font: ['type', '字体', 'Font'],
        text: ['file-text', '文字', 'Text'],
    };
    const kindLabel = item => {
        const [, zh, en] = previewKinds[item.preview_kind] ?? previewKinds.text;
        return tr(zh, en);
    };
    const categoryLabel = item => item.details?.categoryZh || item.category || item.details?.familyNameZh;
    const zoomLabel = () => tr('放大预览', 'Enlarge preview');
    const isPick = item => item.source === 'personal-picks';
    const isFavorite = item => Boolean(state.favorites?.has(item.id) ?? item.favorited);
    const inBasket = item => Boolean(state.basket?.some(entry => entry.id === item.id) ?? item.in_basket);

    function iconButton(action, name, label, attrs = '') {
        return `<button type="button" class="asset-icon-btn motion-icon-btn" data-action="${action}" title="${esc(label)}"
            aria-label="${esc(label)}" ${attrs}>${icon(name)}</button>`;
    }

    function imageMarkup(url, alt = '', attrs = '') {
        return url ? `<img src="${esc(url)}" alt="${esc(alt)}" decoding="async" ${attrs}>` : '';
    }

    function frameStrip(item) {
        const frames = list(item.frames).map(frame => webUrl(frame)).filter(Boolean).slice(0, 6);
        const contact = item.source === 'openmotion' ? webUrl(item.poster_url) : '';
        if (!frames.length && contact) frames.push(contact);
        return frames.length ? `<div class="motion-filmstrip">${frames.map((url, index) => {
            const label = contact ? tr('关键帧总览', 'Contact sheet') : tr(`关键帧 ${index + 1}`, `Keyframe ${index + 1}`);
            return `<button type="button" data-action="detail" data-image="${esc(url)}" aria-label="${esc(label)}" title="${esc(label)}">
                ${imageMarkup(url, '', 'loading="lazy"')}</button>`;
        }).join('')}</div>` : '';
    }

    function videoMarkup(item, scope) {
        const url = webUrl(item.preview_url);
        const poster = webUrl(item.poster_url);
        if (scope === 'card') {
            return `${poster ? imageMarkup(poster, '', 'loading="lazy"') : placeholder(item, true)}
                <video muted loop playsinline preload="none" data-video-url="${esc(url)}" aria-hidden="true"></video>`;
        }
        return `<video ${scope === 'lightbox' ? 'class="asset-lightbox-video"' : ''} controls loop playsinline muted preload="auto"
            src="${esc(url)}" ${poster ? `poster="${esc(poster)}"` : ''} aria-label="${esc(item.title)}"></video>`;
    }

    function canvasMarkup(item, scope) {
        const { width, height } = item.runtime ?? {};
        const ratio = width > 0 && height > 0 ? height / width : 9 / 16;
        const limit = { card: 480, inspector: 720, lightbox: 1280 }[scope];
        const w = Math.min(Number(width) || 640, limit);
        return `<canvas width="${w}" height="${Math.max(1, Math.round(w * ratio))}"
            ${scope === 'lightbox' ? 'class="motion-lightbox-canvas"' : ''} role="img" aria-label="${esc(item.title)}"></canvas>`;
    }

    function specimenStage(scope) {
        const label = tr('样张文字', 'Specimen text');
        return `<div class="motion-font-stage">
            <div class="motion-font-specimen">${esc(specimen.value)}</div>
            ${scope === 'card' ? '' : `<input class="motion-field" data-specimen-editor type="text" autocomplete="off" aria-label="${label}" value="${esc(specimen.value)}">`}
            <span class="motion-font-status" role="status" hidden></span></div>`;
    }

    function placeholder(item, compact) {
        const symbol = sources.find(([source]) => source === item.source)?.[3] ?? 'file-text';
        const summary = item.summary || item.notes || categoryLabel(item) || sourceLabel(item.source);
        return `<div class="motion-preview-placeholder ${compact ? '' : 'motion-text-hero'}">${icon(symbol)}
            <p>${esc(summary)}</p></div>`;
    }

    function preview(item, scope) {
        if (item.preview_kind === 'font') return specimenStage(scope);
        if (item.preview_kind === 'canvas' && item.runtime) {
            return (scope === 'card' ? placeholder(item, true) : '') + canvasMarkup(item, scope);
        }
        const url = webUrl(item.preview_url);
        if (item.preview_kind === 'video' && url) return videoMarkup(item, scope);
        const image = url || webUrl(item.poster_url);
        if (!image) return placeholder(item, scope === 'card');
        return imageMarkup(image, item.title, scope === 'card' ? 'loading="lazy"' : '');
    }

    function previewImage(item) {
        if (item.preview_kind === 'image') return webUrl(item.preview_url || item.poster_url);
        if (item.preview_kind === 'video' && !webUrl(item.preview_url)) return webUrl(item.poster_url);
        return '';
    }

    function fontWeight(item) {
        const { min, max } = item.font?.weight_range ?? item.details?.weight ?? {};
        return [...new Set([min, max])].filter(value => Number.isFinite(value) && value >= 1 && value <= 1000);
    }

    function specs(item) {
        const data = item.details ?? {};
        const catalog = data.catalog ?? {};
        const contribution = data.visualContributionZh || data.visualContribution;
        const rows = [
            [tr('画面贡献', 'Visual contribution'), contribution !== item.summary && contribution],
            [tr('画面动作', 'What happens'), data.whatHappensZh || catalog.actions?.summary],
            [tr('动作规格', 'Motion specifications'), data.motionSpecZh],
            [tr('适用条件', 'Use when'), data.whenToUseZh || data.useConditionsZh || data.useConditions || catalog.fit?.summary],
            [tr('镜头', 'Camera'), catalog.cameraSpaceChange?.summary],
            [tr('限制', 'Limitations'), data.limitationsZh || data.limitations || catalog.limitations?.summary],
            [tr('支持文字', 'Scripts'), item.font?.scripts ?? data.scripts],
            [tr('字重', 'Weight'), fontWeight(item).join('–')],
            [tr('周期', 'Cycle'), item.runtime?.cycle_seconds && `${item.runtime.cycle_seconds}s`],
        ].map(([label, value]) => {
            const text = Array.isArray(value) ? value.join('\n') : value;
            return typeof text === 'string' && text.trim()
                ? `<div class="param-row"><strong>${label}</strong><span>${esc(text)}</span></div>` : '';
        }).join('');
        return rows ? `<div class="params-list">${rows}</div>` : '';
    }

    function promptBlocks(item) {
        const example = item.details?.askExampleZh;
        const notes = isPick(item) ? '' : item.notes;
        const summary = item.summary || item.details?.visualContributionZh || item.details?.visualContribution;
        const blocks = new Map();
        if (example || notes) blocks.set(example || notes, example || item.source === 'motion-prompt'
            ? tr('指令示例', 'Example instruction') : tr('参考说明', 'Reference guide'));
        if (summary && !blocks.has(summary)) blocks.set(summary, tr('画面摘要', 'Visual summary'));
        return [...blocks].map(([text, label]) => `<section class="prompt-block">
            <div class="prompt-block-head"><strong>${label}</strong>
                <button class="asset-btn motion-btn" type="button" data-action="copy-spec">${icon('copy')}<span>${tr('复制', 'Copy')}</span></button>
            </div><div class="prompt-block-body">${esc(text)}</div></section>`).join('');
    }

    function tags(item) {
        const values = labels(item.tags);
        return values.length ? `<div class="motion-tags">${values.map(tag =>
            `<span class="motion-tag">${esc(tag)}</span>`).join('')}</div>` : '';
    }

    function itemActions(full = false) {
        return `${full ? `<button class="asset-btn motion-btn" type="button" data-action="detail">
                ${icon('maximize-2')}<span>${zoomLabel()}</span></button>` : ''}
            ${iconButton('favorite', 'heart', tr('收藏', 'Add to favorites'))}
            ${full ? `<button type="button" data-action="basket" class="asset-btn motion-btn primary">
                ${icon('inbox')}<span></span></button>` : iconButton('basket', 'inbox', tr('加入参考篮', 'Add to basket'))}`;
    }

    function pickForm(item) {
        if (!isPick(item)) return '';
        return `<form class="motion-reference-form">
            <label><span>${tr('标签（逗号分隔）', 'Tags (comma separated)')}</span><input class="motion-field" name="tags" value="${esc(labels(item.tags).join(', '))}"></label>
            <label><span>${tr('借鉴备注', 'Reference notes')}</span><textarea class="motion-field" name="notes" rows="3">${esc(item.notes)}</textarea></label>
            <div class="motion-form-actions"><button class="asset-btn motion-btn" type="submit">${tr('保存', 'Save')}</button>
                <button class="asset-btn motion-btn danger" type="button" data-action="delete">${icon('trash-2')}<span>${tr('删除', 'Delete')}</span></button>
                <span class="motion-status" role="status" hidden></span></div>
        </form>`;
    }

    function detailMeta(item) {
        const backend = item.details?.renderBackend ||
            (item.runtime ? 'Canvas 2D' : item.font ? 'FontFace' : '—');
        const rows = [
            [tr('来源', 'Source'), sourceLabel(item.source)],
            [tr('分类', 'Category'), categoryLabel(item) || '—'],
            [tr('预览形式', 'Preview type'), kindLabel(item)],
            [tr('渲染方式', 'Renderer'), backend],
        ];
        return `<div class="detail-meta-grid">${rows.map(([label, value]) =>
            `<div class="detail-meta"><span>${label}</span><strong>${esc(value)}</strong></div>`).join('')}</div>`;
    }

    function canvasControls() {
        return `${iconButton('play-canvas', 'play', tr('播放', 'Play'), 'aria-pressed="false"')}
            ${iconButton('replay-canvas', 'rotate-ccw', tr('重播', 'Replay'))}`;
    }

    function renderCards() {
        stopCardHover();
        cardObserver?.disconnect();
        grid.innerHTML = state.items.map((item, index) => `
            <article class="asset-card motion-card motion-reference-card" data-item-index="${index}" tabindex="0" aria-label="${esc(item.title)}">
                <div class="asset-thumb motion-card-thumb">
                    ${preview(item, 'card')}
                    <span class="asset-kind-badge motion-kind-badge" title="${kindLabel(item)}">${icon((previewKinds[item.preview_kind] ?? previewKinds.text)[0])}</span>
                    <div class="motion-card-quick">${itemActions()}</div>
                    <div class="asset-card-hover-cue motion-card-hover-cue">
                        <button class="motion-zoom-target" type="button" data-action="detail">${icon('maximize-2')}<span>${zoomLabel()}</span></button>
                    </div>
                </div>
                <div class="asset-card-body motion-card-body">
                    <div class="asset-card-name motion-card-name" title="${esc(item.title)}">${esc(item.title)}</div>
                    <div class="asset-card-meta motion-card-meta">${esc(categoryLabel(item) || item.name_en || sourceLabel(item.source))} · ${kindLabel(item)}</div>
                </div>
            </article>`).join('');
        for (const card of grid.children) {
            const item = state.items[card.dataset.itemIndex];
            if (cardObserver) cardObserver.observe(card);
            else prepareCard(card, item);
            card.addEventListener('pointerenter', event => {
                if (event.pointerType === 'mouse' && !reducedMotion.matches) startCardHover(card, item);
            });
            card.addEventListener('pointerleave', () => {
                if (hoveredCard === card) stopCardHover();
            });
        }
        updateActions();
        icons();
    }

    function selectItem(item, force = false) {
        const previous = state.detailItem;
        state.detailItem = item ?? null;
        state.selectedId = item?.id ?? null;
        for (const card of grid.children) {
            const active = item != null && state.items[card.dataset.itemIndex]?.id === item.id;
            card.classList.toggle('active', active);
            card.toggleAttribute('data-selected', active);
            if (active) card.setAttribute('aria-current', 'true');
            else card.removeAttribute('aria-current');
        }
        if (force || previous !== state.detailItem || !inspectorBody.children.length) renderInspector();
        else updateActions();
    }

    function renderInspector() {
        stopMedia(inspectorBody);
        const item = state.detailItem;
        status(byId('motionInspectorStatus'));
        inspectorActions.innerHTML = item ? itemActions(true) : '';
        if (!item) {
            inspectorBody.innerHTML = `<div class="detail-empty">${icon('scan-eye')}<span>${tr('选择一条参考，查看预览与详情。', 'Select a reference to preview it and see its details.')}</span></div>`;
            icons();
            return;
        }
        const sourceLink = webUrl(item.source_url);
        const isImage = Boolean(previewImage(item));
        const stage = preview(item, 'inspector');
        const media = isImage
            ? `<button type="button" class="detail-media-frame detail-media-zoomable" data-action="detail" aria-label="${zoomLabel()}">${stage}</button>`
            : `<div class="detail-media-frame detail-media-zoomable">${stage}
                <div class="motion-stage-actions">${item.preview_kind === 'canvas' ? canvasControls() : ''}
                    ${iconButton('detail', 'maximize-2', zoomLabel())}</div>
            </div>`;
        inspectorBody.innerHTML = `<div class="detail-body">
            <div class="detail-media">${media}</div>
            ${frameStrip(item)}
            <div><div class="detail-name">${esc(item.title)}</div>
                ${item.name_en && item.name_en !== item.title ? `<p class="motion-detail-en" lang="en">${esc(item.name_en)}</p>` : ''}</div>
            ${detailMeta(item)}
            ${promptBlocks(item)}
            ${specs(item)}
            <div class="motion-item-tags">${tags(item)}</div>
            ${pickForm(item)}
            ${sourceLink ? `<a class="motion-detail-link" href="${esc(sourceLink)}" target="_blank" rel="noopener noreferrer">${icon('external-link')}${tr('查看参考来源', 'Open source')}</a>` : ''}
        </div>`;
        const draft = state.pickDrafts.get(item.id);
        const form = inspectorBody.querySelector('.motion-reference-form');
        if (form) {
            for (const [name, value] of Object.entries(draft ?? {})) form.elements[name].value = value;
            form.querySelector('[type="submit"]').disabled = state.pickSaves.has(item.id);
        }
        inspectorBody.scrollTop = 0;
        attachPreview(inspectorBody, item, byId('motionInspectorStatus'));
        updateActions();
        icons();
    }

    const cardObserver = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting || !grid.contains(entry.target)) continue;
            cardObserver.unobserve(entry.target);
            prepareCard(entry.target, state.items[entry.target.dataset.itemIndex]);
        }
    }, { root: grid.parentElement, rootMargin: '80px' }) : null;

    function prepareCard(card, item) {
        if (!item) return;
        const canvas = card.querySelector('canvas');
        if (canvas) prepareCanvas(canvas, item);
        const video = card.querySelector('video');
        if (video && !item.poster_url) loadCardVideo(video, true);
        const font = card.querySelector('.motion-font-stage');
        if (font) loadFont(font, item);
    }

    function loadCardVideo(video, firstFrame) {
        if (video.hasAttribute('src')) return;
        video.preload = firstFrame ? 'auto' : 'metadata';
        if (firstFrame) video.addEventListener('loadeddata', () => video.classList.add('has-frame'), { once: true });
        video.src = video.dataset.videoUrl;
    }

    function startCardHover(card, item) {
        stopCardHover();
        hoveredCard = card;
        const canvas = card.querySelector('canvas');
        if (canvas) setCanvasPlaying(canvas, item, true);
        const video = card.querySelector('video');
        if (!video) return;
        loadCardVideo(video, !item.poster_url);
        video.play().then(() => {
            if (hoveredCard === card && !video.paused) video.classList.add('has-frame');
        }).catch(() => {});
    }

    function stopCardHover() {
        const card = hoveredCard;
        if (!card) return;
        hoveredCard = null;
        const video = card.querySelector('video');
        if (video) {
            video.pause();
            if (card.querySelector('.motion-card-thumb > img')) video.classList.remove('has-frame');
            if (video.readyState > 0) video.currentTime = 0;
        }
        const canvas = card.querySelector('canvas');
        if (canvas) stopCanvas(canvas, 1.2);
    }

    const canvasPlayers = new WeakMap();

    function prepareCanvas(canvas, item, notice) {
        if (canvasPlayers.has(canvas)) return canvasPlayers.get(canvas);
        const player = { time: 1.2, playing: false, frame: 0, notice };
        canvasPlayers.set(canvas, player);
        player.ready = (async () => {
            const url = webUrl(item.runtime?.module_url, true);
            const ctx = canvas.getContext('2d');
            if (!url || !ctx || item.runtime?.local_number == null) throw new Error('Invalid canvas runtime');
            const mod = await import(url);
            await mod.ready;
            const element = mod.createElement(item.runtime.local_number);
            player.draw = () => {
                ctx.save();
                try {
                    ctx.setTransform(1, 0, 0, 1, 0, 0);
                    ctx.clearRect(0, 0, canvas.width, canvas.height);
                    element.draw(ctx, canvas.width, canvas.height, player.time);
                    canvas.classList.add('has-frame');
                } finally {
                    ctx.restore();
                }
            };
            if (canvas.isConnected) player.draw();
            return true;
        })().catch(() => {
            canvasFailure(canvas, player);
            return false;
        });
        return player;
    }

    function canvasFailure(canvas, player) {
        stopCanvas(canvas);
        if (player.notice && canvas.isConnected) status(player.notice, tr('动效预览加载失败。', 'Could not load the animation.'), true);
    }

    function updateCanvasControl(canvas, enabled) {
        const button = canvas.parentElement?.querySelector('[data-action="play-canvas"]');
        if (!button) return;
        const label = enabled ? tr('暂停', 'Pause') : tr('播放', 'Play');
        button.setAttribute('aria-pressed', String(enabled));
        button.setAttribute('aria-label', label);
        button.title = label;
        button.innerHTML = icon(enabled ? 'pause' : 'play');
        icons();
    }

    async function setCanvasPlaying(canvas, item, playing, reset = false) {
        const player = prepareCanvas(canvas, item);
        stopCanvas(canvas);
        if (reset) player.time = 0;
        if (!playing) return;
        player.playing = true;
        updateCanvasControl(canvas, true);
        if (!await player.ready || !player.playing || player.frame || !canvas.isConnected) return;
        const elapsed = player.time;
        const start = performance.now();
        const tick = now => {
            if (!player.playing || !canvas.isConnected) return;
            player.time = elapsed + (now - start) / 1000;
            try {
                player.draw();
                player.frame = requestAnimationFrame(tick);
            } catch {
                canvasFailure(canvas, player);
            }
        };
        player.frame = requestAnimationFrame(tick);
    }

    function stopCanvas(canvas, resetTime) {
        const player = canvasPlayers.get(canvas);
        if (!player) return;
        player.playing = false;
        cancelAnimationFrame(player.frame);
        player.frame = 0;
        if (resetTime !== undefined) {
            player.time = resetTime;
            try { player.draw?.(); } catch { canvasFailure(canvas, player); }
        }
        updateCanvasControl(canvas, false);
    }

    function attachPreview(root, item, notice) {
        const autoplay = !reducedMotion.matches && !document.hidden && state.mode === 'library'
            && (root === lightboxMedia || !lightbox.open);
        const font = root.querySelector('.motion-font-stage');
        if (font) loadFont(font, item);
        const canvas = root.querySelector('canvas');
        if (canvas) {
            prepareCanvas(canvas, item, notice);
            if (autoplay) setCanvasPlaying(canvas, item, true, true);
        }
        const video = root.querySelector('video');
        if (video) {
            video.addEventListener('error', () => status(notice, tr('此视频无法播放。', 'This video could not play.'), true));
            if (autoplay) video.play().catch(() => {});
        }
    }

    function stopMedia(root) {
        root.querySelector('video')?.pause();
        const canvas = root.querySelector('canvas');
        if (canvas) stopCanvas(canvas);
    }

    function showLightbox(item, opener) {
        if (lightbox.open) return;
        stopCardHover();
        const inspectorVideo = inspectorBody.querySelector('video');
        const inspectorCanvas = inspectorBody.querySelector('canvas');
        const resumeVideo = inspectorVideo && !inspectorVideo.paused;
        const resumeCanvas = inspectorCanvas && canvasPlayers.get(inspectorCanvas)?.playing;
        stopMedia(inspectorBody);
        const image = webUrl(opener?.dataset.image) || previewImage(item);
        const notice = byId('motionLightboxStatus');
        status(notice);
        lightbox.classList.remove('zoomed', 'dragging');
        lightboxMedia.innerHTML = image
            ? imageMarkup(image, item.title, `class="asset-lightbox-image" draggable="false" role="button" tabindex="0" aria-label="${esc(tr('缩放图片', 'Zoom image'))}" aria-pressed="false"`)
            : item.preview_kind === 'canvas' && item.runtime
                ? `${preview(item, 'lightbox')}<div class="motion-stage-actions">${canvasControls()}</div>`
                : item.preview_kind === 'video' && webUrl(item.preview_url)
                    ? preview(item, 'lightbox')
                    : `<div class="asset-lightbox-text">${preview(item, 'lightbox')}</div>`;
        lightbox.showModal();
        attachPreview(lightboxMedia, item, notice);
        const zoomImage = lightboxMedia.querySelector('.asset-lightbox-image');
        if (zoomImage) bindImageZoom(zoomImage);
        lightboxMedia.onclick = event => {
            const button = event.target.closest('[data-action]');
            if (button) canvasAction(button, item, lightboxMedia);
        };
        lightbox.addEventListener('close', () => {
            stopMedia(lightboxMedia);
            lightboxMedia.replaceChildren();
            if (state.mode !== 'library' || document.hidden) return;
            if (opener?.isConnected) opener.focus({ preventScroll: true });
            if (reducedMotion.matches) return;
            if (resumeVideo && inspectorVideo.isConnected) inspectorVideo.play().catch(() => {});
            if (resumeCanvas && inspectorCanvas.isConnected) setCanvasPlaying(inspectorCanvas, item, true);
        }, { once: true });
        icons();
    }

    function bindImageZoom(image) {
        let scale = 1;
        let pan;
        let x = 0;
        let y = 0;
        const transform = () => {
            const zoomed = scale > 1;
            image.style.transform = zoomed ? `translate(${x}px, ${y}px) scale(${scale})` : '';
            image.setAttribute('aria-pressed', String(zoomed));
            lightbox.classList.toggle('zoomed', zoomed);
        };
        const toggle = () => {
            scale = scale > 1 ? 1 : 2;
            x = y = 0;
            transform();
        };
        image.addEventListener('click', () => {
            if (!pan?.moved) toggle();
            pan = null;
        });
        image.addEventListener('keydown', event => {
            if (!['Enter', ' '].includes(event.key)) return;
            event.preventDefault();
            toggle();
        });
        image.addEventListener('pointerdown', event => {
            if (scale <= 1 || event.button !== 0) return;
            pan = { id: event.pointerId, x: event.clientX - x, y: event.clientY - y, moved: false };
            image.setPointerCapture(event.pointerId);
        });
        image.addEventListener('pointermove', event => {
            if (event.pointerId !== pan?.id || !image.hasPointerCapture(event.pointerId)) return;
            const dx = event.clientX - pan.x;
            const dy = event.clientY - pan.y;
            if (!pan.moved && Math.hypot(dx - x, dy - y) < 4) return;
            pan.moved = true;
            x = dx;
            y = dy;
            lightbox.classList.add('dragging');
            transform();
        });
        image.addEventListener('lostpointercapture', () => lightbox.classList.remove('dragging'));
        image.addEventListener('wheel', event => {
            event.preventDefault();
            const next = Math.min(8, Math.max(1, scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15)));
            if (next > 1) {
                const bounds = lightboxMedia.getBoundingClientRect();
                const left = event.clientX - (bounds.left + bounds.width / 2);
                const top = event.clientY - (bounds.top + bounds.height / 2);
                x = left - (left - x) * next / scale;
                y = top - (top - y) * next / scale;
            } else {
                x = y = 0;
            }
            scale = next;
            transform();
        }, { passive: false });
    }

    const fonts = new Map();
    let fontSequence = 0;
    async function loadFont(stage, item) {
        const fontUrl = webUrl(item.font?.file_url);
        const label = stage.querySelector('.motion-font-status');
        if (!fontUrl || typeof FontFace !== 'function') {
            status(label, tr('字体文件暂不可用', 'Font file unavailable'), true);
            return;
        }
        const weight = fontWeight(item).join(' ') || 'normal';
        const style = item.details?.style === 'italic' ? 'italic' : 'normal';
        const key = JSON.stringify([fontUrl, weight, style]);
        if (!fonts.has(key)) {
            const family = `MotionSpecimen${++fontSequence}`;
            fonts.set(key, (async () => {
                const font = new FontFace(family, `url(${JSON.stringify(fontUrl)})`, { weight, style });
                await font.load();
                document.fonts.add(font);
                return family;
            })());
        }
        const pending = fonts.get(key);
        try {
            const family = await pending;
            if (!stage.isConnected) return;
            const text = stage.querySelector('.motion-font-specimen');
            text.style.fontFamily = `${family}, var(--studio-font-ui, sans-serif)`;
            text.style.fontStyle = style;
            const [min, max = min] = fontWeight(item);
            if (min) text.style.fontWeight = Math.max(min, Math.min(400, max));
            status(label);
        } catch {
            if (fonts.get(key) === pending) fonts.delete(key);
            status(label, tr('字体加载失败', 'Font failed to load'), true);
        }
    }

    function updateActions() {
        const cards = [...grid.children].map(card => [card, state.items[card.dataset.itemIndex]]);
        if (state.detailItem) cards.push([inspectorActions, state.detailItem]);
        for (const [card, item] of cards) {
            if (!item) continue;
            const heart = card.querySelector('[data-action="favorite"]');
            const basket = card.querySelector('[data-action="basket"]');
            const favorite = isFavorite(item);
            const label = favorite ? tr('取消收藏', 'Remove from favorites') : tr('收藏', 'Add to favorites');
            heart.disabled = state.favorites === null || state.favoriteBusy.has(item.id);
            heart.setAttribute('aria-pressed', String(favorite));
            heart.setAttribute('aria-label', label);
            heart.title = label;
            const picked = inBasket(item);
            const basketLabel = picked ? tr('移出参考篮', 'Remove from basket') : tr('加入参考篮', 'Add to basket');
            basket.disabled = state.basket === null || state.basketCommand || state.basketBusy.has(item.id);
            basket.setAttribute('aria-pressed', String(picked));
            basket.setAttribute('aria-label', basketLabel);
            basket.title = basketLabel;
            if (card === inspectorActions) basket.querySelector('span').textContent = basketLabel;
        }
    }

    // These endpoints return the entire user state. Apply their receipts in write order.
    function queueState(operation) {
        const turn = stateQueue.then(operation);
        stateQueue = turn.catch(() => {});
        return turn;
    }

    function applyUserState(data) {
        if (!Array.isArray(data?.basket) || !Array.isArray(data.favorites)) {
            throw new Error(tr('参考篮与收藏状态无法读取。', 'Could not read basket and favorite state.'));
        }
        state.basket = data.basket;
        state.favorites = new Set(data.favorites);
        renderBasket();
        renderSourceTabs();
        updateActions();
    }

    function loadUserState() {
        if (stateRequest) return stateRequest;
        stateRequest = queueState(async () => {
            try {
                applyUserState(await api('/state'));
            } catch (error) {
                feedback(`${tr('读取参考篮与收藏失败。可从参考篮重试。', 'Could not read the basket and favorites. Retry from the basket.')} ${error.message}`, true);
            }
        }).finally(() => { stateRequest = null; });
        return stateRequest;
    }

    async function toggleFavorite(item, control) {
        if (state.favoriteBusy.has(item.id) || state.favorites === null) return;
        state.favoriteBusy.add(item.id);
        updateActions();
        try {
            await queueState(async () => applyUserState(await send('/favorites/toggle', 'POST', { id: item.id })));
            if (state.source === 'favorites') loadItems();
        } catch (error) {
            feedback(`${tr('收藏更新失败。', 'Could not update the favorite.')} ${error.message}`, true, control);
        } finally {
            state.favoriteBusy.delete(item.id);
            updateActions();
        }
    }

    function rememberPickDraft(form) {
        const item = state.detailItem;
        if (!item) return;
        const draft = {};
        for (const name of ['notes', 'tags']) {
            const field = form.elements[name];
            if (field.value !== field.defaultValue) draft[name] = field.value;
        }
        if (Object.keys(draft).length) state.pickDrafts.set(item.id, draft);
        else state.pickDrafts.delete(item.id);
    }

    async function savePick(item, form) {
        if (state.pickSaves.has(item.id)) return;
        rememberPickDraft(form);
        const draft = state.pickDrafts.get(item.id);
        const notice = form.querySelector('.motion-status');
        if (!draft) {
            status(notice, tr('备注与标签已保存。', 'Notes and tags are already saved.'));
            return;
        }
        const payload = { ...draft };
        if (Object.hasOwn(draft, 'tags')) payload.tags = labels(draft.tags);
        state.pickSaves.add(item.id);
        form.querySelector('[type="submit"]').disabled = true;
        const currentForm = () => state.detailItem?.id === item.id
            ? inspectorBody.querySelector('.motion-reference-form') : null;
        try {
            const { item: updated } = await queueState(() =>
                send(`/personal-picks/${encodeURIComponent(item.id)}`, 'PATCH', payload));
            Object.assign(item, updated);
            const listed = state.items.find(entry => entry.id === item.id);
            if (listed) Object.assign(listed, updated);
            const current = currentForm();
            const pending = { ...state.pickDrafts.get(item.id) };
            for (const [name, value] of [['notes', updated.notes], ['tags', updated.tags.join(', ')]]) {
                if (pending[name] === draft[name] || pending[name] === value) delete pending[name];
                if (!current) continue;
                const field = current.elements[name];
                field.defaultValue = value;
                field.value = pending[name] ?? value;
            }
            if (Object.keys(pending).length) state.pickDrafts.set(item.id, pending);
            else state.pickDrafts.delete(item.id);
            if (current) {
                inspectorBody.querySelector('.motion-item-tags').innerHTML = tags(item);
                status(current.querySelector('.motion-status'), tr('已保存备注与标签。', 'Notes and tags saved.'));
            }
        } catch (error) {
            feedback(`${tr('保存失败。', 'Could not save.')} ${error.message}`, true,
                currentForm() ?? undefined);
        } finally {
            state.pickSaves.delete(item.id);
            const current = currentForm();
            if (current) current.querySelector('[type="submit"]').disabled = false;
        }
    }

    function confirmAction(title, message, action) {
        if (confirmDialog.open) return Promise.resolve(false);
        byId('motionConfirmTitle').textContent = title;
        byId('motionConfirmText').textContent = message;
        byId('motionConfirmSubmit').textContent = action;
        confirmDialog.returnValue = '';
        confirmDialog.showModal();
        return new Promise(resolve => {
            confirmDialog.addEventListener('close', () => resolve(confirmDialog.returnValue === 'confirm'), { once: true });
        });
    }

    async function deletePick(item, control) {
        const confirm = await confirmAction(tr('删除对标参考', 'Delete reference'),
            tr(`删除「${item.title}」及其关键帧？它也会从收藏和参考篮移除。`, `Delete “${item.title}” and its keyframes? It will also be removed from favorites and the basket.`),
            tr('删除参考', 'Delete reference'));
        if (!confirm) return;
        control.disabled = true;
        try {
            await queueState(async () => {
                await send(`/personal-picks/${encodeURIComponent(item.id)}`, 'DELETE');
                // Deleting a pick also removes it from the persisted basket and favorites.
                if (state.basket !== null) applyUserState({
                    basket: state.basket.filter(entry => entry.id !== item.id),
                    favorites: [...state.favorites].filter(id => id !== item.id),
                });
            });
            state.pickDrafts.delete(item.id);
            if (state.detailItem?.id === item.id) selectItem(null);
            feedback(tr('已删除对标参考。', 'Reference deleted.'));
            loadOverview();
            loadItems();
        } catch (error) {
            feedback(`${tr('删除失败。', 'Could not delete the reference.')} ${error.message}`, true, control);
        } finally {
            control.disabled = false;
        }
    }

    function basketPayload(item, note = '') {
        return { id: item.id, source: item.source, title: item.title, note };
    }

    function renderBasket() {
        const entries = state.basket ?? [];
        byId('motionBasketCount').textContent = state.basket === null ? `(—/${basketLimit})` : `(${entries.length}/${basketLimit})`;
        byId('motionBasketToggle').setAttribute('aria-expanded', String(state.basketOpen));
        byId('motionBasket').hidden = !state.basketOpen;
        byId('motionBasketPanel').hidden = !state.basketOpen;
        byId('motionBasketClear').disabled = !entries.length || state.basketCommand;
        byId('motionBasketCopy').disabled = !entries.length || state.basketCommand;
        if (!entries.length) {
            basketList.innerHTML = state.basket === null
                ? `<button type="button" class="asset-btn motion-btn" data-action="retry-state">${tr('重新读取参考篮', 'Reload basket')}</button>`
                : `<span class="motion-status">${tr('从参考卡片加入内容，最多 8 项。', 'Add up to eight items from the reference cards.')}</span>`;
        }
        const rows = new Map([...basketList.querySelectorAll('.motion-basket-row')].map(row => [row.dataset.id, row]));
        const ids = new Set(entries.map(entry => entry.id));
        for (const [id, row] of rows) if (!ids.has(id)) row.remove();
        for (const [id, draft] of state.basketNotes) {
            if (ids.has(id)) continue;
            clearTimeout(draft.timer);
            state.basketNotes.delete(id);
        }
        if (entries.length && !rows.size) basketList.replaceChildren();
        for (const entry of entries) {
            let row = rows.get(entry.id);
            const name = tr(`移除 ${entry.title}`, `Remove ${entry.title}`);
            if (!row) {
                row = document.createElement('div');
                row.className = 'motion-basket-row';
                row.dataset.id = entry.id;
                row.innerHTML = `<strong></strong><input class="motion-field" type="text" autocomplete="off">
                    ${iconButton('remove-basket', 'x', name)}`;
                basketList.append(row);
            }
            const [title, field, remove] = row.children;
            title.textContent = entry.title;
            title.title = entry.title;
            field.setAttribute('aria-label', tr(`${entry.title} 的借鉴备注`, `Reference note for ${entry.title}`));
            field.placeholder = tr('本片怎么借鉴？', 'How will you use it?');
            const value = state.basketNotes.get(entry.id)?.value ?? entry.note;
            if (field.value !== value) field.value = value;
            field.disabled = state.basketCommand;
            remove.disabled = state.basketBusy.has(entry.id) || state.basketCommand;
            remove.title = name;
            remove.setAttribute('aria-label', name);
        }
        icons();
    }

    async function changeBasket(item, remove, control) {
        if (state.basketBusy.has(item.id) || state.basket === null || state.basketCommand) return;
        state.basketBusy.add(item.id);
        updateActions();
        renderBasket();
        try {
            await queueState(async () => {
                if (!remove && !inBasket(item) && state.basket.length >= basketLimit) {
                    throw new Error(tr('参考篮已满，请先移除一项。', 'The basket is full. Remove an item first.'));
                }
                const data = remove ? await send(`/basket/${encodeURIComponent(item.id)}`, 'DELETE') :
                    await send('/basket', 'POST', basketPayload(item));
                applyUserState(data);
            });
            feedback(remove ? tr('已从参考篮移除。', 'Removed from basket.') : tr('已加入本片参考篮。', 'Added to the reference basket.'), false, control);
        } catch (error) {
            feedback(error.message, true, control);
        } finally {
            state.basketBusy.delete(item.id);
            renderBasket();
            updateActions();
        }
    }

    function saveBasketNote(id, draft) {
        clearTimeout(draft.timer);
        return queueState(async () => {
            const entry = state.basket?.find(item => item.id === id);
            if (!entry || state.basketNotes.get(id) !== draft) return;
            const value = draft.value;
            const data = await send('/basket', 'POST', basketPayload(entry, value));
            if (draft.value === value) {
                clearTimeout(draft.timer);
                state.basketNotes.delete(id);
            }
            applyUserState(data);
        });
    }

    function basketStatus(message, error = false) {
        status(byId('motionBasketFeedback'), message, error);
    }

    function noteChanged(field) {
        const id = field.closest('.motion-basket-row').dataset.id;
        const draft = state.basketNotes.get(id) ?? {};
        clearTimeout(draft.timer);
        draft.value = field.value;
        state.basketNotes.set(id, draft);
        draft.timer = setTimeout(async () => {
            try {
                await saveBasketNote(id, draft);
                basketStatus(tr('备注已保存。', 'Note saved.'));
            } catch (error) {
                basketStatus(`${tr('备注保存失败，已保留输入。', 'Could not save the note. Your draft is still here.')} ${error.message}`, true);
            }
        }, 350);
    }

    async function loadProjects() {
        if (projectsRequest) return;
        projectsRequest = api('/api/studio/projects?module=motion');
        try {
            const { projects } = await projectsRequest;
            for (const project of projects) {
                basketProject.add(new Option(project.name, project.id));
            }
        } catch (error) {
            projectsRequest = null;
            basketStatus(`${tr('项目列表暂不可用。', 'The project list is unavailable.')} ${error.message}`, true);
        }
    }

    function toggleBasket() {
        state.basketOpen = !state.basketOpen;
        renderBasket();
        if (state.basketOpen) {
            loadProjects();
            if (state.basket === null) loadUserState();
        }
    }

    async function basketCommand(operation, failure, control) {
        if (state.basketCommand || !state.basket?.length) return;
        state.basketCommand = true;
        renderBasket();
        updateActions();
        try {
            await operation();
        } catch (error) {
            basketStatus(`${failure} ${error.message}`, true);
        } finally {
            state.basketCommand = false;
            renderBasket();
            updateActions();
            if (document.activeElement === document.body && !detail.open && state.mode === 'library') {
                (control.disabled ? byId('motionBasketToggle') : control).focus();
            }
        }
    }

    function clearBasket(control) {
        basketCommand(async () => {
            const confirmed = await confirmAction(tr('清空参考篮', 'Clear basket'),
                tr('移除篮内全部参考和本片借鉴备注？', 'Remove all references and their notes from the basket?'),
                tr('清空参考篮', 'Clear basket'));
            if (!confirmed) return;
            await queueState(async () => applyUserState(await send('/basket', 'DELETE')));
            basketStatus(tr('已清空参考篮。', 'Basket cleared.'));
        }, tr('清空失败。', 'Could not clear the basket.'), control);
    }

    async function copyText(text) {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch {
            return false;
        }
    }

    function showPrompt(prompt, opener, title = tr('复制给 Agent 的制作指令', 'Production instructions for Agent'),
        message = tr('请复制下方指令，粘贴到 Agent 对话。', 'Copy these instructions and paste them into your Agent chat.')) {
        pausePreviews();
        state.detailFocus = opener;
        byId('motionDetailTitle').textContent = title;
        status(byId('motionDetailStatus'));
        const note = document.createElement('p');
        note.className = 'motion-status';
        note.textContent = message;
        const preview = document.createElement('pre');
        preview.className = 'motion-copy-preview';
        preview.tabIndex = 0;
        preview.setAttribute('aria-labelledby', 'motionDetailTitle');
        preview.textContent = prompt;
        detailBody.replaceChildren(note, preview);
        if (!detail.open) detail.showModal();
        preview.focus();
        const range = document.createRange();
        range.selectNodeContents(preview);
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
    }

    function copyPrompt(control) {
        const projectId = basketProject.value;
        const instruction = byId('motionBasketInstruction').value.trim();
        basketCommand(async () => {
            await Promise.all([...state.basketNotes].map(([id, draft]) => saveBasketNote(id, draft)));
            const { prompt } = await queueState(() => send('/agent-prompt', 'POST', {
                project_id: projectId || null,
                extra_instruction: instruction,
                lang: tr('zh', 'en'),
            }));
            if (typeof prompt !== 'string' || !prompt.trim()) throw new Error(tr('未收到制作指令。', 'No production instructions were returned.'));
            if (await copyText(prompt)) {
                basketStatus(tr('已复制制作指令。', 'Production instructions copied.'));
            } else if (state.mode === 'library') {
                showPrompt(prompt, control);
            } else {
                basketStatus(tr('未能自动复制。可返回参考篮重新复制。', 'Automatic copy was unavailable. Open the basket to try again.'), true);
            }
        }, tr('复制指令失败。', 'Could not copy instructions.'), control);
    }

    const uploadPicker = byId('motionUploadFile');
    const uploadDrop = byId('motionUploadDrop');
    const uploadStatus = byId('motionUploadStatus');
    const validFile = /\.(mp4|mov|webm|m4v|gif|png|jpe?g|webp)$/i;

    function selectUpload(file) {
        if (!file || state.uploading) return;
        if (!validFile.test(file.name)) {
            status(uploadStatus, tr('请选择 MP4、MOV、WebM、M4V、GIF、PNG、JPG 或 WebP 文件。', 'Choose an MP4, MOV, WebM, M4V, GIF, PNG, JPG or WebP file.'), true);
            return;
        }
        if (file.size > 300 * 1024 * 1024) {
            status(uploadStatus, tr('参考文件不能超过 300 MB。', 'The reference file must be 300 MB or smaller.'), true);
            return;
        }
        state.uploadFile = file;
        const filename = byId('motionUploadFilename');
        filename.title = file.name;
        status(filename, file.name);
        status(uploadStatus);
    }

    function bindDrop(target, chooseFile) {
        target.addEventListener('dragover', event => {
            if (!event.dataTransfer.types.includes('Files')) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'copy';
            target.classList.add('is-dragging');
        });
        target.addEventListener('dragleave', event => {
            if (!target.contains(event.relatedTarget)) target.classList.remove('is-dragging');
        });
        target.addEventListener('drop', event => {
            event.preventDefault();
            target.classList.remove('is-dragging');
            const file = event.dataTransfer.files[0];
            if (file) chooseFile(file);
        });
    }

    function openUpload(file) {
        pausePreviews();
        if (!upload.open) upload.showModal();
        if (file) selectUpload(file);
    }

    async function submitUpload(event) {
        event.preventDefault();
        if (state.uploading) return;
        if (!state.uploadFile) {
            status(uploadStatus, tr('请先添加视频或图片。', 'Add a video or image first.'), true);
            uploadDrop.focus();
            return;
        }
        const data = new FormData(uploadForm);
        const sourceUrl = data.get('source_url').trim();
        if (sourceUrl && !webUrl(sourceUrl)) {
            status(uploadStatus, tr('请输入有效的 HTTP 或 HTTPS 来源链接。', 'Enter a valid HTTP or HTTPS source link.'), true);
            uploadForm.elements.source_url.focus();
            return;
        }
        data.append('file', state.uploadFile);
        const controls = uploadForm.querySelectorAll('input, textarea, button:not([data-close-dialog])');
        state.uploading = true;
        for (const control of controls) control.disabled = true;
        status(uploadStatus, tr('正在上传并提取视频关键帧…', 'Uploading and extracting video keyframes…'));
        uploadStatus.innerHTML = `<span class="motion-spinner">${icon('loader-circle')}${esc(uploadStatus.textContent)}</span>`;
        icons();
        try {
            await api('/personal-picks', { method: 'POST', body: data });
            state.uploadFile = null;
            uploadForm.reset();
            status(byId('motionUploadFilename'));
            status(uploadStatus);
            if (upload.open) upload.close();
            loadOverview();
            if (state.mode === 'library') {
                setSource('personal-picks', { reset: true });
                byId('motionSource-personal-picks').focus();
            }
            feedback(tr('已上传到我的精选对标。', 'Uploaded to your reference picks.'));
        } catch (error) {
            const message = `${tr('上传失败。', 'Upload failed.')} ${error.message}`;
            status(uploadStatus, message, true);
            if (!upload.open) feedback(message, true);
        } finally {
            state.uploading = false;
            for (const control of controls) control.disabled = false;
        }
    }

    function renderPreferenceMarkdown(prompt) {
        const inline = text => esc(text).replace(/`([^`]+)`|\*\*(.+?)\*\*/g, (_, code, bold) =>
            code === undefined ? `<strong>${bold.replace(/`([^`]+)`/g, '<code>$1</code>')}</strong>` : `<code>${code}</code>`);
        const html = [];
        let paragraph = [];
        let listType = '';
        function flushParagraph() {
            if (paragraph.length) html.push(`<p>${inline(paragraph.join(' '))}</p>`);
            paragraph = [];
        }
        function closeList() {
            if (listType) html.push(`</${listType}>`);
            listType = '';
        }
        for (const raw of prompt.split(/\r?\n/)) {
            const line = raw.trim();
            const heading = /^(#{2,3})\s+(.+)$/.exec(line);
            const entry = /^(?:-|([0-9]{1,9})\.)\s+(.+)$/.exec(line);
            if (entry) {
                flushParagraph();
                const type = entry[1] ? 'ol' : 'ul';
                if (type !== listType) {
                    closeList();
                    listType = type;
                    html.push(type === 'ol' ? `<ol start="${entry[1]}">` : '<ul>');
                }
                html.push(`<li>${inline(entry[2])}</li>`);
            } else {
                closeList();
                if (!line || heading) flushParagraph();
                if (heading) {
                    const tag = `h${heading[1].length}`;
                    html.push(`<${tag}>${inline(heading[2])}</${tag}>`);
                } else if (line) {
                    paragraph.push(line);
                }
            }
        }
        closeList();
        flushParagraph();
        return html.join('');
    }

    function renderPreferenceMetadata() {
        const prefs = state.prefs;
        const badge = byId('motionPreferencesSync');
        const updated = byId('motionPreferencesUpdated');
        badge.hidden = !prefs;
        updated.hidden = !prefs?.updated_at;
        if (!prefs) return;
        const name = 'knowledge/动画创作偏好.md';
        badge.textContent = prefs.knowledge_synced
            ? tr(`已同步到 ${name}`, `Synced with ${name}`)
            : tr('仅本地生效', 'Applied locally');
        if (prefs.updated_at) {
            updated.dateTime = prefs.updated_at;
            const date = new Date(prefs.updated_at);
            const display = Number.isNaN(date.getTime()) ? prefs.updated_at : date.toLocaleString(tr('zh-CN', 'en'), {
                dateStyle: 'medium', timeStyle: 'short',
            });
            updated.textContent = tr(`更新于 ${display}`, `Updated ${display}`);
        }
    }

    function applyPreferences(prefs) {
        if (typeof prefs?.preference_prompt !== 'string') {
            throw new Error(tr('工作台返回的数据无法读取。', 'The workspace returned unreadable data.'));
        }
        state.prefs = prefs;
        const prompt = prefs.preference_prompt;
        const hasPrompt = Boolean(prompt.trim());
        const empty = byId('motionPreferencesEmpty');
        if (hasPrompt && empty.contains(document.activeElement)) byId('motionPreferencesAgentCopy').focus();
        preferencesDocument.innerHTML = hasPrompt ? renderPreferenceMarkdown(prompt) : '';
        preferencesDocument.hidden = !hasPrompt;
        empty.hidden = hasPrompt;
        preferencesBody.hidden = false;
        byId('motionPreferencesCopyRaw').disabled = !hasPrompt;
        renderPreferenceMetadata();
    }

    function preferenceStatus(message = '', error = false) {
        preferencesNotice.textContent = message;
        preferencesNotice.dataset.error = String(error);
    }

    async function loadPreferences(showSuccess = false) {
        if (state.prefsBusy) return;
        const refresh = byId('motionPreferencesRefresh');
        const retry = byId('motionPreferencesRetry');
        state.prefsBusy = true;
        refresh.setAttribute('aria-disabled', 'true');
        preferencesBody.setAttribute('aria-busy', 'true');
        if (retry === document.activeElement) refresh.focus();
        retry.hidden = true;
        preferenceStatus(tr('正在读取审美偏好…', 'Loading aesthetic preferences…'));
        try {
            applyPreferences(await api('/preferences'));
            preferenceStatus(showSuccess ? tr('已读取最新偏好。', 'Latest preferences loaded.') : '');
        } catch (error) {
            preferenceStatus(`${tr('读取偏好失败。', 'Could not read preferences.')} ${error.message}`, true);
            retry.hidden = false;
        } finally {
            state.prefsBusy = false;
            preferencesBody.removeAttribute('aria-busy');
            refresh.removeAttribute('aria-disabled');
        }
    }

    function preferenceAgentInstruction() {
        const url = `${location.origin}${endpoint}/preferences`;
        return tr(
            `请在画梦枋中帮我设定或修改动画审美偏好。\n\n1. 先 GET ${url} 读取当前的 preference_prompt。\n2. 听我说明想调整或重写哪些偏好，例如视觉风格、贴纸和拼贴造型、色板、阴影、转场、运镜、动效、字幕和制作流程。按我确认的要求整理成完整的自然语言提示词，局部修改时保留其余内容。\n3. PUT ${url}，以 application/json 提交 {"preference_prompt": "完整提示词"}。保存会自动同步到 knowledge/动画创作偏好.md，并默认应用到画梦枋的所有动画项目。以返回的正文和同步状态确认保存结果。`,
            `Help me set or update my animation aesthetic preferences in Huamengfang.\n\n1. GET ${url} and read the current preference_prompt.\n2. Ask what I want to adjust or rewrite, such as visual style, sticker and collage shapes, palette, shadows, transitions, camera movement, motion, subtitles, and workflow. Turn my confirmed choices into a complete natural-language prompt, keeping other preferences when making a partial edit.\n3. PUT ${url} with application/json and {"preference_prompt": "the full prompt"}. Saving syncs to knowledge/动画创作偏好.md and applies the prompt by default to every Huamengfang Motion project. Verify the saved text and sync status in the response.`,
        );
    }

    async function copyPreferences(control, forAgent) {
        const text = forAgent ? preferenceAgentInstruction() : state.prefs?.preference_prompt;
        if (!text) return;
        const copied = await copyText(text);
        if (state.mode !== 'preferences') return;
        if (copied) {
            preferenceStatus(forAgent ? tr('已复制指令，可粘贴到 Agent 对话。', 'Instructions copied. Paste them into your Agent chat.')
                : tr('已复制偏好全文。', 'Preference prompt copied.'));
        } else {
            preferenceStatus(tr('可在弹窗中复制文字。', 'Copy the text from the dialog.'));
            if (forAgent) showPrompt(text, control, tr('动画审美偏好修改指令', 'Instructions for updating aesthetic preferences'));
            else showPrompt(text, control, tr('动画审美偏好全文', 'Full aesthetic preference prompt'),
                tr('请复制下方偏好全文。', 'Copy the full preference prompt below.'));
        }
    }

    function canvasAction(button, item, root) {
        const canvas = root.querySelector('canvas');
        if (!canvas) return;
        const replay = button.dataset.action === 'replay-canvas';
        const playing = canvasPlayers.get(canvas)?.playing;
        setCanvasPlaying(canvas, item, replay || !playing, replay);
    }

    async function copySpec(button) {
        const body = button.closest('.prompt-block').querySelector('.prompt-block-body');
        const copied = await copyText(body.textContent);
        if (!copied) {
            feedback(tr('无法复制，请手动选中文字。', 'Could not copy. Select the text to copy it manually.'), true, button);
            return;
        }
        const label = button.querySelector('span');
        label.textContent = tr('已复制', 'Copied');
        clearTimeout(button.copyTimer);
        button.copyTimer = setTimeout(() => { label.textContent = tr('复制', 'Copy'); }, 1200);
    }

    function itemClick(event, item) {
        const button = event.target.closest('button[data-action]');
        if (!button || !item) return;
        const action = button.dataset.action;
        if (action === 'favorite') toggleFavorite(item, button);
        else if (action === 'basket') changeBasket(item, inBasket(item), button);
        else if (action === 'delete') deletePick(item, button);
        else if (action === 'detail') showLightbox(item, button);
        else if (action === 'copy-spec') copySpec(button);
        else if (action === 'play-canvas' || action === 'replay-canvas') canvasAction(button, item, inspectorBody);
    }

    function itemForEvent(event) {
        return state.items[event.target.closest('[data-item-index]')?.dataset.itemIndex];
    }

    function bindDialog(dialog) {
        let backdropPress = false;
        dialog.addEventListener('pointerdown', event => { backdropPress = event.target === dialog; });
        dialog.addEventListener('click', event => {
            if ((event.target === dialog && backdropPress) || event.target.closest('[data-close-dialog]')) {
                dialog.close();
            }
            backdropPress = false;
        });
    }

    function changePage(delta) {
        if (state.listPhase !== 'ready') return;
        const page = state.page + delta;
        if (page < 1 || page > state.pages) return;
        state.page = page;
        loadItems({ resetScroll: true });
    }

    function filterSearch(event) {
        if (event.isComposing) return;
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => {
            state.page = 1;
            loadItems({ resetScroll: true });
        }, 250);
    }

    const translated = [];
    for (const [key, attribute] of [
        ['motionEn', null], ['motionAriaEn', 'aria-label'], ['motionTitleEn', 'title'], ['motionPlaceholderEn', 'placeholder'],
    ]) {
        const marker = key.replace(/[A-Z]/g, letter => '-' + letter.toLowerCase());
        for (const node of document.querySelectorAll(`[data-${marker}]`)) {
            translated.push({ node, key, attribute, zh: attribute ? node.getAttribute(attribute) : node.textContent });
        }
    }

    function updateLanguage() {
        for (const { node, key, attribute, zh } of translated) {
            const value = tr(zh, node.dataset[key]);
            if (attribute) node.setAttribute(attribute, value);
            else node.textContent = value;
        }
        renderSourceTabs();
        renderFilters();
        pagination();
        renderPreferenceMetadata();
        renderBasket();
        if (state.listPhase) renderListStatus();
        if (state.listPhase === 'ready') renderCards();
        selectItem(state.detailItem, true);
    }

    bindTabs(modeTabs, tab => setMode(tab.dataset.mode, true));
    bindTabs(sourceTabs, tab => setSource(tab.dataset.source));
    sourceTabs.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (button?.dataset.expand) {
            const source = button.dataset.expand;
            if (state.expanded.has(source)) state.expanded.delete(source);
            else state.expanded.add(source);
            renderSourceTabs();
        } else if (button?.dataset.categorySource) {
            setSource(button.dataset.categorySource, { filter: button.dataset.category });
        }
    });
    window.addEventListener('popstate', () => setMode(modeFromUrl()));
    window.addEventListener('hashchange', () => setMode(modeFromUrl()));
    window.addEventListener('studio-lang-change', updateLanguage);
    search.addEventListener('input', filterSearch);
    search.addEventListener('compositionend', filterSearch);
    category.addEventListener('change', () => setSource(state.source, { filter: category.value }));
    specimen.addEventListener('input', () => updateSpecimen(specimen.value));
    function updateSpecimen(value) {
        specimen.value = value;
        for (const text of document.querySelectorAll('.motion-font-specimen')) text.textContent = value;
        for (const editor of document.querySelectorAll('[data-specimen-editor]')) {
            if (editor.value !== value) editor.value = value;
        }
    }
    grid.addEventListener('click', event => {
        const item = itemForEvent(event);
        if (!item) return;
        const action = event.target.closest('button[data-action]')?.dataset.action;
        if (!action || action === 'detail') selectItem(item);
        if (action) itemClick(event, item);
    });
    grid.addEventListener('dblclick', event => {
        const item = itemForEvent(event);
        if (item && !event.target.closest('button')) showLightbox(item, event.target.closest('article'));
    });
    grid.addEventListener('keydown', event => {
        if (!event.target.matches('.motion-card') || !['Enter', ' '].includes(event.key)) return;
        event.preventDefault();
        const item = itemForEvent(event);
        selectItem(item);
    });
    inspector.addEventListener('click', event => itemClick(event, state.detailItem));
    inspectorBody.addEventListener('input', event => {
        if (event.target.matches('[data-specimen-editor]')) updateSpecimen(event.target.value);
        const form = event.target.closest('.motion-reference-form');
        if (form) rememberPickDraft(form);
    });
    lightboxMedia.addEventListener('input', event => {
        if (event.target.matches('[data-specimen-editor]')) updateSpecimen(event.target.value);
    });
    inspectorBody.addEventListener('submit', event => {
        if (!event.target.matches('.motion-reference-form') || !state.detailItem) return;
        event.preventDefault();
        savePick(state.detailItem, event.target);
    });
    listStatus.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (button?.dataset.jump) {
            setSource(button.dataset.jump, { reset: true });
            byId(`motionSource-${button.dataset.jump}`).focus();
        } else if (button?.dataset.action === 'upload') openUpload();
        else if (button?.dataset.action === 'retry') {
            if (!state.overview) loadOverview();
            if (state.basket === null) loadUserState();
            loadItems();
        }
    });
    byId('motionLibraryPrev').addEventListener('click', () => changePage(-1));
    byId('motionLibraryNext').addEventListener('click', () => changePage(1));
    byId('motionUploadButton').addEventListener('click', () => openUpload());
    byId('motionSideUploadButton').addEventListener('click', () => {
        openUpload();
        uploadPicker.click();
    });
    bindDrop(byId('motionSideUpload'), openUpload);
    uploadDrop.addEventListener('click', () => uploadPicker.click());
    uploadPicker.addEventListener('change', () => selectUpload(uploadPicker.files[0]));
    uploadForm.addEventListener('submit', submitUpload);
    bindDrop(uploadDrop, selectUpload);
    for (const dialog of [upload, detail, confirmDialog, lightbox]) bindDialog(dialog);
    detail.addEventListener('close', () => {
        if (detail.open) return;
        detailBody.replaceChildren();
        if (state.mode === 'library' && state.detailFocus?.isConnected) state.detailFocus.focus();
        state.detailFocus = null;
    });
    byId('motionBasketToggle').addEventListener('click', toggleBasket);
    byId('motionBasketClose').addEventListener('click', () => {
        toggleBasket();
        byId('motionBasketToggle').focus({ preventScroll: true });
    });
    byId('motionBasketClear').addEventListener('click', event => clearBasket(event.currentTarget));
    byId('motionBasketCopy').addEventListener('click', event => copyPrompt(event.currentTarget));
    basketList.addEventListener('input', event => {
        if (event.target.matches('input')) noteChanged(event.target);
    });
    basketList.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (button?.dataset.action === 'retry-state') loadUserState();
        if (button?.dataset.action === 'remove-basket') {
            const id = button.closest('.motion-basket-row').dataset.id;
            const entry = state.basket?.find(item => item.id === id);
            if (entry) changeBasket(entry, true, button);
        }
    });
    for (const id of ['motionPreferencesRefresh', 'motionPreferencesRetry']) {
        byId(id).addEventListener('click', () => loadPreferences(true));
    }
    for (const id of ['motionPreferencesAgentCopy', 'motionPreferencesEmptyCopy']) {
        byId(id).addEventListener('click', event => copyPreferences(event.currentTarget, true));
    }
    byId('motionPreferencesCopyRaw').addEventListener('click', event => copyPreferences(event.currentTarget, false));
    function pausePreviews() {
        stopCardHover();
        stopMedia(inspectorBody);
        stopMedia(lightboxMedia);
    }
    document.addEventListener('visibilitychange', () => { if (document.hidden) pausePreviews(); });
    reducedMotion.addEventListener('change', event => { if (event.matches) pausePreviews(); });

    updateLanguage();
    setMode(modeFromUrl());
})();
