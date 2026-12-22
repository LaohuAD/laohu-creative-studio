/* 共用项目列表：各模块共用项目存储和交互，不复制项目数据。 */
(function(){
    'use strict';

    const page = document.querySelector('.studio-project-page');
    if(!page) return;

    const params = new URLSearchParams(location.search);
    const supportedModules = ['canvas','hypit','motion','live2d','article','music','script','novel'];
    const requestedModule = String(params.has('module') ? params.get('module') : (document.body?.dataset?.studioModule || 'canvas')).trim().toLowerCase();
    const moduleIsValid = supportedModules.includes(requestedModule);
    const module = moduleIsValid ? requestedModule : null;
    const workspace = window.frameElement?.id === 'frame-' + module ? window.parent.StudioProjectTabs : null;
    const focusedProjectId = params.get('id') || '';
    const state = { projects: [], loading: true, query: '', articleFilter: 'all', blockedProject: null, trashCount: 0, loadError: '', templates: [], templatesLoading: true, templatesError: '', selectedTemplateId: '' };
    const articleCategoryFilters = module === 'article' && document.body?.dataset?.studioModule === 'article'
        ? document.getElementById('articleCategoryFilters') : null;
    const articleCategoryTabs = articleCategoryFilters ? [...articleCategoryFilters.querySelectorAll('[data-article-filter]')] : [];

    const moduleCopy = {
        canvas: {
            zh: { title:'画布', description:'整理素材、连接画布节点，逐步完成作品。', listTitle:'画布项目', empty:'还没有画布项目', emptyHint:'创建项目后，点击项目卡片上的“打开项目”进入画布。', newName:'新画布项目', prepared:'画布环境', module:'画布' },
            en: { title:'Canvas', description:'Organise assets, connect canvas nodes and build each piece step by step.', listTitle:'Canvas projects', empty:'No canvas projects yet', emptyHint:'Create a project, then choose Open project on its card.', newName:'New canvas project', prepared:'Canvas environment', module:'Canvas' }
        },
        hypit: {
            zh: { title:'视频克隆', description:'管理视频克隆项目，连接外部 Agent，并查看制作内容与结果。', listTitle:'视频克隆项目', empty:'还没有视频克隆项目', emptyHint:'创建项目后，点击卡片上的“Agent 接入”复制指令，或点击“打开项目”查看作品。', newName:'新视频克隆项目', prepared:'准备创作技能', module:'视频克隆' },
            en: { title:'Video Cloning', description:'Manage video cloning projects, connect an external Agent and review the work.', listTitle:'Video Cloning projects', empty:'No Video Cloning projects yet', emptyHint:'Create a project, then choose Connect Agent to copy the instructions or Open project to review your work.', newName:'New Video Cloning project', prepared:'Prepare creative skills', module:'Video Cloning' }
        },
        motion: {
            zh: { title:'动画制作', description:'每个项目都有独立的动画工作台。导入录屏、画面和声音，检查片段与成片。', listTitle:'动画制作', empty:'还没有动画项目', emptyHint:'点“新建项目”为作品命名，然后打开工作台或让 Agent 接入。', newName:'新动画项目', prepared:'准备创作技能', module:'动画制作' },
            en: { title:'Animation', description:'Each project has its own animation workbench for footage, artwork, sound and review.', listTitle:'Animation', empty:'No animation projects yet', emptyHint:'Create a project, then open its workbench or connect your Agent.', newName:'New animation', prepared:'Prepare creative skills', module:'Animation' }
        },
        live2d: {
            zh: { title:'虚拟形象', description:'一个项目对应一个角色。告诉 Agent 你想要的形象，打开项目即可表演。', listTitle:'虚拟形象', empty:'还没有虚拟形象', emptyHint:'点“新建项目”，用角色名为项目命名。', newName:'新角色', prepared:'准备创作技能', module:'虚拟形象' },
            en: { title:'Virtual Avatar', description:'One character per project. Describe your avatar to your Agent, then open the project to perform.', listTitle:'Virtual Avatar', empty:'No avatars yet', emptyHint:'Choose New project and enter your character’s name.', newName:'New character', prepared:'Prepare creative skills', module:'Virtual Avatar' }
        },
        article: {
            zh: { title:'文章创作', description:'在同一项目中创作公众号文章和口播稿子。', listTitle:'文章创作', empty:'还没有文章项目', emptyHint:'点“新建项目”为文章命名。创建后，在项目卡片上点“Agent 接入”获取写稿用的指令。', newName:'新文章项目', prepared:'准备创作技能', module:'文章', templateTitle:'排版示例', templateDescription:'了解正文的结构、色彩与排版；封面和标题在文章页单独管理。示例不等于已为当前文章生成排版。', templateLoading:'正在读取版式示例…', templateFailed:'版式示例读取失败', templateEmpty:'暂时没有可用的版式示例', templateRetry:'重试读取示例', templatePreview:'当前示例预览', templateExample:'示例', templateDirectory:'正文版式', templateUnavailable:'预览暂不可用' },
            en: { title:'Article Writing', description:'Write a WeChat article and its narration script in one project.', listTitle:'Article Writing', empty:'No article projects yet', emptyHint:'Choose New project and name the article. On its card, choose Connect Agent to get the instructions for your writing session.', newName:'New article project', prepared:'Prepare creative skills', module:'Articles', templateTitle:'Layout examples', templateDescription:'Explore body structure, color and layout. Titles and covers are managed separately on the article page. Examples are not layouts generated for your article.', templateLoading:'Loading layout examples…', templateFailed:'Could not load layout examples', templateEmpty:'No layout examples are available yet', templateRetry:'Retry loading examples', templatePreview:'Selected example', templateExample:'Example', templateDirectory:'Body layouts', templateUnavailable:'Preview unavailable' }
        },
        music: {
            zh: { title:'音乐创作', description:'管理歌曲作品，接入外部 Agent，并查看歌词、乐谱与音频结果。', listTitle:'音乐项目', empty:'还没有音乐项目', emptyHint:'新建并命名音乐项目，再从项目卡片复制接入指令。创作完成后打开项目查看内容与试听。', newName:'新音乐项目', prepared:'准备创作技能', module:'音乐创作' },
            en: { title:'Music Creation', description:'Manage song projects, connect an external Agent, and review lyrics, scores and audio results.', listTitle:'Music projects', empty:'No music projects yet', emptyHint:'Create and name a music project, then copy its Agent instructions. Open the project to review the content and listen to results.', newName:'New music project', prepared:'Prepare creative skills', module:'Music Creation' }
        },
        script: {
            zh: { title:'短剧创作', description:'按集、场创作短剧，整理视频分段、资产和视频提示词。', listTitle:'短剧创作', empty:'还没有剧本项目', emptyHint:'新建项目后，可通过 Agent 接入整理剧本，再按集、场和分段查看正文。', newName:'新剧本项目', prepared:'准备创作技能', module:'短剧创作' },
            en: { title:'Short Drama Writing', description:'Write short dramas by episode and scene, and organise production parts, assets and video prompts.', listTitle:'Short Drama Writing', empty:'No script projects yet', emptyHint:'Create a project, connect an Agent to organise the script, then review it by episode, scene and segment.', newName:'New script project', prepared:'Prepare creative skills', module:'Short Drama Writing' }
        },
        novel: {
            zh: { title:'小说创作', description:'按卷、章阅读小说，记录人物与世界设定，通过外部 Agent 接续创作。', listTitle:'小说创作', empty:'还没有小说项目', emptyHint:'点“新建项目”为小说命名。之后可在项目卡片上点“Agent 接入”，让 Agent 读取已保存的章节和设定，接着写。', newName:'新小说项目', prepared:'准备创作技能', module:'小说创作' },
            en: { title:'Novel Writing', description:'Read novels by volume and chapter, keep character and world notes, and continue with an external Agent.', listTitle:'Novel Writing', empty:'No novel projects yet', emptyHint:'Choose New project to name your novel. Later, choose Connect Agent on its card so your Agent can read the saved chapters and story details before continuing.', newName:'New novel project', prepared:'Prepare creative skills', module:'Novel Writing' }
        }
    };

    const commonCopy = {
        zh: {
            workspace:'创意工作台', projects:'项目', canvasTools:'画布工具', canvasToolsTitle:'导入工程与回收站', canvasToolsHint:'导入与导出使用同一套工程 ZIP 结构；打开画布后可在工作流工具中导入工程，删除的画布可从回收站恢复。', trashKicker:'画布回收站', trashTitle:'可恢复的画布', search:'搜索项目', prepare:'准备创作技能', newProject:'新建项目', loading:'正在读取项目', loadingHint:'正在读取作品…', loadFailed:'项目列表读取失败', retry:'重新读取', open:'打开项目', rename:'改名', connect:'Agent 接入', remove:'删除', updated:'最近更新', id:'项目 ID', copyDone:'连接信息已复制到剪贴板。', connection:'项目连接信息', copyFailed:'无法自动复制，下面是连接信息：', prepareTitle:'准备创作环境', prepareFailed:'准备环境接口暂不可用', importTitle:'导入工程', importHint:'打开要导入的画布，点“工作流”，把工程 ZIP 拖到“导入工作流”区域。无需解压，导入的节点会追加到当前画布。', trash:'回收站', trashEmpty:'回收站为空', restore:'恢复', purge:'彻底删除', purgeConfirm:'彻底删除后无法恢复，确认继续吗？', restoreDone:'已恢复画布', purgeDone:'已彻底删除', operationFailed:'操作失败', popupTitle:'浏览器拦截了新标签', popupHint:'点击下面的按钮打开项目。', popupOpen:'打开项目', close:'关闭', exportJson:'导出 JSON', exportZip:'导出工程', exporting:'正在导出...', exported:'已导出', exportFailed:'导出失败', zipHint:'工程 ZIP 已导出。要导入这个工程，打开目标画布，点“工作流”，拖入 ZIP 即可。', confirmRename:'重命名项目', renamePlaceholder:'项目名称', renameRequired:'请输入项目名称', confirmDelete:name => `删除「${name}」？项目保存的数据会按模块规则处理。`, selected:'当前项目' },
        en: {
            workspace:'Creative workspace', projects:'Projects', canvasTools:'Canvas tools', canvasToolsTitle:'Import project and trash', canvasToolsHint:'Import and export use the same project ZIP structure. Open a canvas to import a project from Workflow tools; deleted canvases can be restored from Trash.', trashKicker:'Canvas trash', trashTitle:'Recoverable canvases', search:'Search projects', prepare:'Prepare creative skills', newProject:'New project', loading:'Loading projects', loadingHint:'Loading your work…', loadFailed:'Could not load projects', retry:'Retry', open:'Open project', rename:'Rename', connect:'Connect Agent', remove:'Delete', updated:'Updated', id:'Project ID', copyDone:'Connection details copied to the clipboard.', connection:'Project connection', copyFailed:'Automatic copy was unavailable. Connection details:', prepareTitle:'Prepare creative environment', prepareFailed:'The preparation endpoint is not available yet', importTitle:'Import project', importHint:'Open the destination canvas, choose Workflow and drop the project ZIP into the import area. Leave the ZIP intact. Its nodes are added to the current canvas.', trash:'Trash', trashEmpty:'Trash is empty', restore:'Restore', purge:'Delete permanently', purgeConfirm:'This cannot be undone. Continue?', restoreDone:'Canvas restored', purgeDone:'Deleted permanently', operationFailed:'Operation failed', popupTitle:'The browser blocked the new tab', popupHint:'Use the button below to open the project.', popupOpen:'Open project', close:'Close', exportJson:'Export JSON', exportZip:'Export project', exporting:'Exporting...', exported:'Exported', exportFailed:'Export failed', zipHint:'Project ZIP exported. To import it, open the destination canvas, choose Workflow and drop the ZIP into the import area.', confirmRename:'Rename project', renamePlaceholder:'Project name', renameRequired:'Enter a project name', confirmDelete:name => `Delete “${name}”? Saved data will follow the module rules.`, selected:'Current project' }
    };

    function isEnglish(){ return String(window.StudioI18n?.lang?.() || document.documentElement.lang || 'zh').toLowerCase().startsWith('en'); }
    function copy(){ return commonCopy[isEnglish() ? 'en' : 'zh']; }
    function moduleText(){ return moduleCopy[module][isEnglish() ? 'en' : 'zh']; }
    function L(zh, en){ return isEnglish() ? en : zh; }
    function escapeHtml(value){ return String(value == null ? '' : value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char])); }
    function refreshIcons(){ if(window.lucide?.createIcons) window.lucide.createIcons(); }
    function setText(id, value){ const node = document.getElementById(id); if(node) node.textContent = value; }

    function renderUnavailableModule(){
        const english = isEnglish();
        const text = english
            ? {title:'Module unavailable', heading:'This creative module is unavailable', hint:'The module identifier in this link is invalid. Choose a module from the main navigation and try again.'}
            : {title:'模块不可用', heading:'无法打开这个创作模块', hint:'链接中的模块标识无效。请从主菜单选择模块后再试。'};
        document.documentElement.lang = english ? 'en' : 'zh-CN';
        document.title = text.title;
        setText('studioProjectListTitle', text.title);
        setText('studioProjectDescription', text.hint);
        const actions = page.querySelector('.studio-project-toolbar-actions');
        if(actions){ actions.hidden = true; actions.style.display = 'none'; }
        const stateNode = document.getElementById('studioProjectState');
        if(stateNode){ stateNode.hidden = false; }
        const grid = document.getElementById('studioProjectGrid');
        if(grid) grid.replaceChildren();
        document.getElementById('studioProjectGuide')?.remove();
        page.querySelectorAll('button, input').forEach(control => { control.disabled = true; });
        setState('error', text.heading, text.hint);
        refreshIcons();
    }

    if(!moduleIsValid){
        window.addEventListener('studio-lang-change', renderUnavailableModule);
        window.addEventListener('message', event => {
            if(event.origin !== location.origin || event.source !== window.parent) return;
            if(event.data?.type === 'studio-lang' && event.data.lang && window.StudioI18n) window.StudioI18n.set(event.data.lang);
            renderUnavailableModule();
        });
        renderUnavailableModule();
        return;
    }

    function formatTime(value){
        const numeric = Number(value || 0);
        if(!numeric) return '--';
        const date = new Date(numeric < 10000000000 ? numeric * 1000 : numeric);
        if(Number.isNaN(date.getTime())) return '--';
        return date.toLocaleString(isEnglish() ? 'en-US' : 'zh-CN', {year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'});
    }

    async function responseError(response){
        let detail = '';
        try {
            const payload = await response.json();
            detail = payload?.detail;
            if(detail && typeof detail === 'object') detail = detail.message || JSON.stringify(detail);
        } catch(e) {}
        const error = new Error(detail || `${response.status} ${response.statusText}`);
        error.status = response.status;
        return error;
    }

    async function api(path, options){
        const response = await fetch(path, options);
        if(!response.ok) throw await responseError(response);
        const type = response.headers.get('content-type') || '';
        if(type.includes('application/json')) return response.json();
        return response.text();
    }

    async function dialogAlert(message, options={}, host=window){
        if(host.StudioDialog?.alert) return host.StudioDialog.alert(String(message || ''), options);
        setState('error', String(message || copy().operationFailed), '');
        return null;
    }

    async function dialogConfirm(message, options={}, host=window){
        if(host.StudioDialog?.confirm) return host.StudioDialog.confirm(String(message || ''), options);
        return false;
    }

    async function dialogPrompt(message, options={}, host=window){
        if(host.StudioDialog?.prompt) return host.StudioDialog.prompt(String(message || ''), options);
        return null;
    }

    function setState(kind, title, hint){
        const node = document.getElementById('studioProjectState');
        if(!node) return;
        node.hidden = false;
        node.className = `studio-project-state ${kind || ''}`.trim();
        const icon = kind === 'error' ? 'triangle-alert' : kind === 'empty' ? 'folder-open' : 'loader-circle';
        node.innerHTML = `<div class="studio-state-icon"><i data-lucide="${icon}" aria-hidden="true"></i></div><strong>${escapeHtml(title)}</strong><span>${escapeHtml(hint || '')}</span>`;
        refreshIcons();
    }

    function hideState(){
        const node = document.getElementById('studioProjectState');
        if(node) node.hidden = true;
    }

    function updateLanguage(){
        const text = moduleText();
        const common = copy();
        document.documentElement.lang = isEnglish() ? 'en' : 'zh-CN';
        document.title = text.title;
        page.querySelectorAll('[data-copy="workspace"]').forEach(node => { node.textContent = common.workspace; });
        page.querySelectorAll('[data-copy="projects"]').forEach(node => { node.textContent = common.projects; });
        page.querySelectorAll('[data-copy="canvasTools"]').forEach(node => { node.textContent = common.canvasTools; });
        page.querySelectorAll('[data-copy="canvasToolsTitle"]').forEach(node => { node.textContent = common.canvasToolsTitle; });
        page.querySelectorAll('[data-copy="canvasToolsHint"]').forEach(node => { node.textContent = common.canvasToolsHint; });
        page.querySelectorAll('[data-copy="trashKicker"]').forEach(node => { node.textContent = common.trashKicker; });
        page.querySelectorAll('[data-copy="trashTitle"]').forEach(node => { node.textContent = common.trashTitle; });
        page.querySelectorAll('[data-module-label="canvas"]').forEach(node => { node.textContent = L('画布','Canvas'); });
        page.querySelectorAll('[data-module-label="hypit"]').forEach(node => { node.textContent = L('视频克隆','Video Cloning'); });
        page.querySelectorAll('[data-module-label="article"]').forEach(node => { node.textContent = L('文章创作','Article Writing'); });
        page.querySelectorAll('[data-module-label="music"]').forEach(node => { node.textContent = L('音乐创作','Music Creation'); });
        page.querySelectorAll('[data-module-label="script"]').forEach(node => { node.textContent = L('短剧创作','Short Drama Writing'); });
        page.querySelectorAll('[data-module-label="novel"]').forEach(node => { node.textContent = L('小说创作','Novel Writing'); });
        const tabs = page.querySelector('[data-role="module-tabs"]');
        if(tabs) tabs.setAttribute('aria-label', L('创作模块','Creative modules'));
        setText('studioModuleTitle', text.title);
        setText('studioProjectDescription', text.description);
        setText('studioProjectListTitle', text.listTitle);
        setText('studioNewProjectButton', common.newProject);
        const newButton = document.getElementById('studioNewProjectButton');
        if(newButton) newButton.innerHTML = `<i data-lucide="plus" aria-hidden="true"></i><span>${escapeHtml(common.newProject)}</span>`;
        const search = document.getElementById('studioProjectSearch');
        if(search){ search.placeholder = common.search; search.setAttribute('aria-label', common.search); }
        const prepare = document.getElementById('studioPrepareButton');
        if(prepare) prepare.innerHTML = `<i data-lucide="book-open-check" aria-hidden="true"></i><span>${escapeHtml(common.prepare)}</span>`;
        const trash = document.getElementById('studioTrashButton');
        if(trash) trash.innerHTML = `<i data-lucide="trash-2" aria-hidden="true"></i><span>${escapeHtml(common.trash)}</span><b id="studioTrashBadge" class="studio-trash-badge" ${state.trashCount ? '' : 'hidden'}>${state.trashCount}</b>`;
        const importButton = document.getElementById('studioImportGuide');
        if(importButton) importButton.innerHTML = `<i data-lucide="file-input" aria-hidden="true"></i><span>${escapeHtml(L('导入工程','Import project'))}</span>`;
        const langButton = document.getElementById('studioLanguageToggle');
        if(langButton){ langButton.textContent = isEnglish() ? 'EN' : '中'; langButton.title = L('切换语言','Switch language'); langButton.setAttribute('aria-label', langButton.title); }
        const themeButton = document.getElementById('studioThemeToggle');
        if(themeButton){ themeButton.title = L('切换明暗模式','Switch theme'); themeButton.setAttribute('aria-label', themeButton.title); }
        const trashClose = document.getElementById('studioTrashClose');
        if(trashClose){ trashClose.title = L('关闭回收站','Close trash'); trashClose.setAttribute('aria-label', trashClose.title); }
        page.querySelectorAll('[data-module-link]').forEach(link => {
            const isActive = link.dataset.moduleLink === module;
            link.classList.toggle('active', isActive);
            if(isActive) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
        });
        if(state.loading) setState('loading', common.loading, common.loadingHint);
        renderGuide();
        renderArticleTemplates();
        refreshIcons();
        renderProjects();
    }

    function filteredProjects(){
        const query = state.query.trim().toLocaleLowerCase();
        if(!query) return state.projects.slice();
        return state.projects.filter(project => `${project.name || ''} ${project.id || ''}`.toLocaleLowerCase().includes(query));
    }

    function isDailyAutoArticle(project){
        const name = (project?.name || '').trim();
        return name.startsWith('[每日]') || name.startsWith('【每日】') || /^\d{4}-\d{2}-\d{2}[｜|\s_-]/.test(name);
    }

    function articleCategoryLabel(category){
        if(category === 'daily') return L('每日自动', 'Daily Auto');
        if(category === 'manual') return L('手动精品', 'Manual');
        return L('全部', 'All');
    }

    function renderArticleFilters(projects, grid){
        const dailyCount = projects.filter(isDailyAutoArticle).length;
        const counts = {all: projects.length, manual: projects.length - dailyCount, daily: dailyCount};
        articleCategoryFilters.hidden = false;
        articleCategoryFilters.setAttribute('aria-label', L('文章分类', 'Article categories'));
        grid.setAttribute('role', 'tabpanel');
        articleCategoryTabs.forEach(tab => {
            const category = tab.dataset.articleFilter;
            const selected = category === state.articleFilter;
            tab.textContent = `${articleCategoryLabel(category)} (${counts[category]})`;
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
            if(selected) grid.setAttribute('aria-labelledby', tab.id);
        });
    }

    function avatarSummary(avatar){
        const forms = [];
        if(avatar.assembling) forms.push(L('主播分层中', 'Presenter in progress'));
        else if(avatar.layers) forms.push(L(`主播 ${avatar.layers} 层`, `Presenter · ${avatar.layers} layers`));
        else if(avatar.source_id) forms.push(L('主播静态立绘', 'Presenter artwork'));

        if(avatar.pet_layers) forms.push(L(`桌宠 ${avatar.pet_layers} 层`, `Companion · ${avatar.pet_layers} layers`));
        else if(avatar.pet_model) forms.push(L('3D 桌宠', '3D companion'));
        else if(avatar.poster_id) forms.push(L('桌宠静态立绘', 'Companion artwork'));
        else if(avatar.shared_rig) forms.push(L('桌宠共用主播图层', 'Shared companion rig'));
        return forms.join(' · ') || L('尚无角色', 'No avatar yet');
    }

    // One action catalogue for the shelf, its compact view and workspace context menus.
    function projectActions(project){
        const text=copy();
        const actions=[
            ['open',text.open,'arrow-right'],
            ['connect',text.connect,'plug-zap'],
            ['separate',L('在新窗口打开','Open in new window'),'external-link'],
            ['rename',text.rename,'pencil'],
            ['media',L('项目素材','Project media'),'folder-open']
        ];
        if(project.module==='canvas') actions.push(['export-json',text.exportJson,'file-json'],['export-zip',text.exportZip,'package']);
        actions.push(['delete',text.remove,'trash-2']);
        return actions;
    }
    function actionMarkup(project,[type,title,icon],menu=false){
        const utility=['separate','media','export-json','export-zip'].includes(type);
        const cls=menu?(type==='delete'?'danger':'pt-action'):utility?'studio-card-utility':'studio-card-action'+(type==='open'?' open':type==='delete'?' danger':'');
        const label=escapeHtml(title);
        return `<button class="${cls}" type="button" data-card-action="${type}" data-project-id="${escapeHtml(project.id)}" title="${label}">${utility&&!menu?label:`<i data-lucide="${icon}" aria-hidden="true"></i><span>${label}</span>`}</button>`;
    }

    function cardMarkup(project, index){
        const isHypit = project.module === 'hypit';
        const isArticle = module === 'article' || project.module === 'article';
        const isMusic = project.module === 'music';
        const isScript = project.module === 'script';
        const isNovel = project.module === 'novel';
        const selected = focusedProjectId && focusedProjectId === project.id ? ' selected' : '';
        const icon = module === 'live2d' ? 'scan-face' : module === 'motion' ? 'film' : isHypit ? 'flask-conical' : isArticle ? 'notebook-pen' : isMusic ? 'music-2' : isScript ? 'scroll-text' : isNovel ? 'book-open' : 'layers-3';
        const actions=projectActions(project);
        return `<article class="studio-project-card${selected}" data-project-id="${escapeHtml(project.id)}">
            <div class="studio-project-card-head">
            <div class="studio-project-card-icon${isHypit ? ' hypit' : isArticle ? ' article' : isMusic ? ' music' : ''}" data-module-label="${escapeHtml(moduleText().listTitle)}"><i data-lucide="${icon}" aria-hidden="true"></i></div>
                <div class="studio-project-card-head-copy">
                    <h3 class="studio-project-card-title">${escapeHtml(project.name || '')}</h3>
                    ${project.module === 'live2d' && project.avatar ? `<div class="avatar-summary">${escapeHtml(avatarSummary(project.avatar))}</div>` : ''}
                    ${articleCategoryFilters && isDailyAutoArticle(project) ? `<span class="article-category-badge">${articleCategoryLabel('daily')}</span>` : ''}
                </div>
            </div>
            <div class="studio-project-card-meta"><i data-lucide="clock-3" aria-hidden="true"></i><span>${escapeHtml(copy().updated)} ${escapeHtml(formatTime(project.updated_at))}</span></div>
            <div class="studio-project-card-actions">
                ${actions.slice(0,2).map(item=>actionMarkup(project,item)).join('')}
                <button type="button" class="studio-card-action shelf-more" popovertarget="actions-${index}" aria-label="${L('更多操作','More actions')}"><i data-lucide="ellipsis" aria-hidden="true"></i></button>
            </div>
            <div popover="auto" class="shelf-actions" id="actions-${index}" role="group" aria-labelledby="name-${index}">
                <strong id="name-${index}">${escapeHtml(project.name || '')}</strong>
                ${actions.slice(2).filter(([type])=>workspace || type!=='separate').map(item=>actionMarkup(project,item)).join('')}
            </div>
        </article>`;
    }

    function renderProjects(){
        const grid = document.getElementById('studioProjectGrid');
        if(!grid) return;
        syncGuide();
        if(state.loading) return;
        if(state.loadError){ setState('error', copy().loadFailed, state.loadError); return; }
        let visible = filteredProjects();
        if(articleCategoryFilters){
            renderArticleFilters(visible, grid);
            if(state.articleFilter !== 'all'){
                visible = visible.filter(project => isDailyAutoArticle(project) === (state.articleFilter === 'daily'));
            }
        }
        if(!visible.length){
            grid.innerHTML = '';
            if(articleCategoryFilters && state.articleFilter !== 'all'){
                const title = state.articleFilter === 'daily'
                    ? L('没有匹配的每日自动文章', 'No matching daily auto articles')
                    : L('没有匹配的手动精品文章', 'No matching manual articles');
                const hint = state.query.trim()
                    ? L('清除搜索词，或切换到“全部”查看更多结果。', 'Clear the search or choose All to see more results.')
                    : L('切换到“全部”查看文章项目。', 'Choose All to see your article projects.');
                setState('empty', title, hint);
            }else if(!state.projects.length){
                setState('empty', moduleText().empty, moduleText().emptyHint);
            }else{
                setState('empty', L('没有匹配的项目','No matching projects'), L('换一个搜索词试试。','Try a different search term.'));
            }
            return;
        }
        hideState();
        grid.innerHTML = visible.map(cardMarkup).join('');
        refreshIcons();
    }

    function safePreviewUrl(value){
        try {
            const url = new URL(String(value || ''), location.href);
            if(url.origin !== location.origin || !['http:','https:'].includes(url.protocol)) return '';
            return url.href;
        } catch(e){ return ''; }
    }

    function templateOptionMarkup(template){
        const english = isEnglish();
        const name = english ? (template.name_en || template.name || template.id) : (template.name || template.name_en || template.id);
        const description = english ? (template.description_en || template.description || '') : (template.description || template.description_en || '');
        const color = /^#[0-9a-f]{3,8}$/i.test(String(template.color || '')) ? String(template.color) : 'var(--sp-accent)';
        const selected = template.id === state.selectedTemplateId;
        const tabId = `articleTemplateTab-${encodeURIComponent(String(template.id || ''))}`;
        return `<button class="article-template-option${selected ? ' selected' : ''}" id="${escapeHtml(tabId)}" type="button" role="tab" data-template-id="${escapeHtml(template.id)}" aria-selected="${selected ? 'true' : 'false'}" aria-controls="articleTemplatePanel" aria-label="${escapeHtml(`${name}. ${description}`)}" tabindex="${selected ? '0' : '-1'}" style="--article-template-color:${color}">
            <span class="article-template-option-swatch" aria-hidden="true"></span>
            <span class="article-template-option-copy"><span class="article-template-example">${escapeHtml(moduleText().templateExample)}</span><strong>${escapeHtml(name)}</strong><span class="article-template-option-hint">${escapeHtml(description)}</span></span>
            <span class="article-template-option-check" aria-hidden="true">✓</span>
        </button>`;
    }

    function selectedTemplateMarkup(template){
        if(!template) return '';
        const english = isEnglish();
        const name = english ? (template.name_en || template.name || template.id) : (template.name || template.name_en || template.id);
        const description = english ? (template.description_en || template.description || '') : (template.description || template.description_en || '');
        const color = /^#[0-9a-f]{3,8}$/i.test(String(template.color || '')) ? String(template.color) : 'var(--sp-accent)';
        const preview = safePreviewUrl(template.preview_url);
        const tabId = `articleTemplateTab-${encodeURIComponent(String(template.id || ''))}`;
        const previewMarkup = preview
            ? `<iframe id="articleTemplatePreview" title="${escapeHtml(name)} · ${escapeHtml(moduleText().templatePreview)}" sandbox="" referrerpolicy="no-referrer" loading="eager" src="${escapeHtml(preview)}"></iframe>`
            : `<div id="articleTemplatePreviewUnavailable" class="article-template-unavailable">${escapeHtml(moduleText().templateUnavailable)}</div>`;
        return `<section id="articleTemplatePanel" class="article-template-preview-pane" role="tabpanel" aria-labelledby="${escapeHtml(tabId)}" data-template-id="${escapeHtml(template.id)}" style="--article-template-color:${color}">
            <header class="article-template-preview-heading"><span class="article-template-preview-mark" aria-hidden="true"></span><div><span class="article-template-example">${escapeHtml(moduleText().templateExample)} · ${escapeHtml(moduleText().templatePreview)}</span><h3>${escapeHtml(name)}</h3><p>${escapeHtml(description)}</p></div></header>
            <div class="article-template-preview-frame">${previewMarkup}</div>
        </section>`;
    }

    function selectArticleTemplate(id, {keyboard=false}={}){
        const template = state.templates.find(item => item.id === id);
        const directory = document.getElementById('articleTemplateDirectory');
        const panel = document.getElementById('articleTemplatePanel');
        if(!template || !directory || !panel) return;
        if(state.selectedTemplateId !== id){
            state.selectedTemplateId = id;
            directory.dataset.selectedTemplateId = id;
            for(const button of directory.querySelectorAll('.article-template-option')){
                const active = button.dataset.templateId === id;
                button.classList.toggle('selected', active);
                button.setAttribute('aria-selected', String(active));
                button.tabIndex = active ? 0 : -1;
            }
            panel.outerHTML = selectedTemplateMarkup(template);
        }
        const selected = directory.querySelector('[aria-selected="true"]');
        selected?.focus({preventScroll:true});
        if(keyboard) selected?.scrollIntoView({block:'nearest',inline:'nearest'});
    }

    function renderArticleTemplates(){
        if(module !== 'article') return;
        const title = document.getElementById('articleTemplateTitle');
        const description = document.getElementById('articleTemplateDescription');
        const grid = document.getElementById('articleTemplateGrid');
        const stateNode = document.getElementById('articleTemplateState');
        if(title) title.textContent = moduleText().templateTitle;
        if(description) description.textContent = moduleText().templateDescription;
        if(!grid || !stateNode) return;
        if(state.templatesLoading){ stateNode.hidden = false; stateNode.textContent = moduleText().templateLoading; grid.innerHTML = ''; return; }
        if(state.templatesError){
            stateNode.hidden = false; stateNode.textContent = state.templatesError;
            grid.innerHTML = `<button class="studio-secondary-button" type="button" id="articleTemplateRetry">${escapeHtml(moduleText().templateRetry)}</button>`;
            document.getElementById('articleTemplateRetry')?.addEventListener('click', loadArticleTemplates);
            return;
        }
        if(!state.templates.length){ stateNode.hidden = false; stateNode.textContent = moduleText().templateEmpty; grid.innerHTML = ''; return; }
        if(!state.templates.some(template => template.id === state.selectedTemplateId)) state.selectedTemplateId = state.templates[0].id;
        stateNode.hidden = true;
        const selected = state.templates.find(template => template.id === state.selectedTemplateId);
        grid.innerHTML = `<nav id="articleTemplateDirectory" class="article-template-directory" role="tablist" aria-orientation="vertical" aria-label="${escapeHtml(moduleText().templateDirectory)}" data-selected-template-id="${escapeHtml(state.selectedTemplateId)}">
            <div class="article-template-directory-heading"><span>${escapeHtml(moduleText().templateDirectory)}</span><small>${state.templates.length}</small></div>
            <div class="article-template-options">${state.templates.map(templateOptionMarkup).join('')}</div>
        </nav>${selectedTemplateMarkup(selected)}`;
    }

    async function loadArticleTemplates(){
        if(module !== 'article') return;
        state.templatesLoading = true; state.templatesError = ''; renderArticleTemplates();
        try {
            const data = await api('/api/studio/articles/templates');
            state.templates = Array.isArray(data?.templates) ? data.templates : [];
            if(!state.templates.some(template => template.id === state.selectedTemplateId)) state.selectedTemplateId = state.templates[0]?.id || '';
            state.templatesLoading = false;
            renderArticleTemplates();
        } catch(error){
            state.templatesLoading = false;
            state.templatesError = error?.message || moduleText().templateFailed;
            renderArticleTemplates();
        }
    }

    let listRequest = 0;
    async function loadProjects({background=false}={}){
        if(background && (state.loading || state.loadError)) return;
        const request = ++listRequest;
        if(!background){
            state.loading = true;
            state.loadError = '';
            setState('loading', copy().loading, copy().loadingHint);
        }
        try {
            const data = await api(`/api/studio/projects?module=${encodeURIComponent(module)}`);
            if(request !== listRequest) return;
            if(!Array.isArray(data?.projects)) throw new Error(copy().loadFailed);
            if(background && JSON.stringify(state.projects) === JSON.stringify(data.projects)) return;
            state.projects = data.projects;
            state.loading = false;
            renderProjects();
            workspace?.sync(window, module, state.projects.map(p=>({id:p.id, name:p.name, url:projectPath(p)})),
                () => loadProjects({background:true}), showProjectMenu);
            await refreshTrashBadge();
        } catch(error){
            if(request !== listRequest || background) return;
            state.loading = false;
            const hint = error?.message || L('请确认服务端已装配共用项目路由。','Check that the shared project router is mounted on the server.');
            state.loadError = hint;
            if(articleCategoryFilters) articleCategoryFilters.hidden = true;
            setState('error', copy().loadFailed, hint);
            const grid = document.getElementById('studioProjectGrid');
            if(grid) grid.innerHTML = `<button class="studio-secondary-button" type="button" id="studioRetryButton">${escapeHtml(copy().retry)}</button>`;
            document.getElementById('studioRetryButton')?.addEventListener('click', loadProjects);
        }
    }

    function openFallback(project){
        state.blockedProject = project;
        const box = document.getElementById('studioOpenFallback');
        if(!box) return;
        box.hidden = false;
        setText('studioOpenFallbackTitle', copy().popupTitle);
        setText('studioOpenFallbackText', copy().popupHint);
        const button = document.getElementById('studioOpenFallbackButton');
        if(button) button.textContent = copy().popupOpen;
        const close = document.getElementById('studioOpenFallbackClose');
        if(close) close.textContent = copy().close;
        refreshIcons();
    }

    function projectPath(project){
        return module === 'script' ? `/static/script.html?id=${encodeURIComponent(project?.id || '')}` : module === 'novel' ? `/static/novel.html?id=${encodeURIComponent(project?.id || '')}` : project?.url || (module === 'article' ? `/static/article.html?id=${encodeURIComponent(project?.id || '')}` : module === 'music' ? `/static/music.html?id=${encodeURIComponent(project?.id || '')}` : '');
    }
    function navigatePopup(popup, project){
        const path = projectPath(project);
        if(!path) return;
        const target = new URL(path, location.origin).href;
        if(popup){
            try { popup.document.title = moduleText().title; } catch(e) {}
            popup.location.href = target;
            return;
        }
        openFallback(project);
    }

    function openProject(project, separate=false){
        if(!project) return;
        if(!separate && workspace) return workspace.open(window, module, project.id);
        if(!separate && window.parent === window){
            location.assign('/?' + new URLSearchParams({studioModule:module, studioProject:project.id}));
            return;
        }
        navigatePopup(window.open('', '_blank'), project);
    }

    async function createProject(){
        // 命名并保存成功后才开标签；慢请求被浏览器拦截时保留明确的打开入口。
        const name = await dialogPrompt(L('项目名称','Project name'), { title: L('新建项目','New project'), confirmText: L('创建项目','Create project'), placeholder: L('项目名称','Project name'), defaultValue: moduleText().newName });
        if(name == null) return;
        try {
            const data = await api('/api/studio/projects', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({module, name:String(name).trim()}) });
            const project = data?.project;
            await loadProjects();
            // 创建只更新列表；由用户在项目卡片上打开。
        } catch(error){
            await dialogAlert(error?.message || copy().operationFailed, {type:'warning'});
        }
    }

    async function renameProject(project,host=window){
        const name = await dialogPrompt(copy().confirmRename, { title: copy().confirmRename, defaultValue: project.name || '', placeholder: copy().renamePlaceholder },host);
        if(name == null) return;
        if(!String(name).trim()){
            await dialogAlert(copy().renameRequired, {type:'warning'},host);
            return;
        }
        try {
            await api(`/api/studio/projects/${encodeURIComponent(project.id)}?module=${encodeURIComponent(module)}`, { method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({module, name:String(name).trim(), revision:project.revision}) });
            await loadProjects();
        } catch(error){ await dialogAlert(error?.message || copy().operationFailed, {type:'warning'},host); }
    }

    async function deleteProject(project,host=window){
        if(workspace?.isOpen(module, project.id)){
            await dialogAlert(L('请先关闭这个项目的工作台标签，确认草稿已保存后再删除。','Close this project tab and check your drafts before deleting.'), {type:'warning'},host);
            return;
        }
        if(!await dialogConfirm(copy().confirmDelete(project.name || ''), {type:'danger', title:copy().remove},host)) return;
        try {
            await api(`/api/studio/projects/${encodeURIComponent(project.id)}?module=${encodeURIComponent(module)}${project.revision ? `&revision=${encodeURIComponent(project.revision)}` : ''}`, { method:'DELETE' });
            await loadProjects();
        } catch(error){ await dialogAlert(error?.message || copy().operationFailed, {type:'warning'},host); }
    }

    async function copyText(value,field){
        const doc=field.ownerDocument, clipboard=doc.defaultView.navigator.clipboard;
        try {
            if(clipboard?.writeText){ await clipboard.writeText(value); return true; }
        } catch(e) {}
        try {
            field.focus();field.select();
            return doc.execCommand('copy');
        } catch(e){ return false; }
    }

    let guideExpanded;
    const density = document.createElement('button');
    density.type = 'button';
    density.className = 'studio-secondary-button shelf-density';
    const gridView = document.getElementById('studioProjectGrid');
    const densityKey = 'studio.project.compact';
    const setDensity = compact => {
        gridView.classList.toggle('compact', compact);
        density.setAttribute('aria-pressed', String(compact));
        density.title = density.getAttribute('aria-label') || '';
        density.innerHTML = `<i data-lucide="${compact ? 'layout-grid' : 'list'}" aria-hidden="true"></i>`;
    };
    density.addEventListener('click', () => {
        const compact = !gridView.classList.contains('compact');
        setDensity(compact);
        refreshIcons();
        try { localStorage.setItem(densityKey, String(compact)); } catch {}
    });
    window.addEventListener('storage', event => {
        if(event.key !== densityKey) return;
        setDensity(event.newValue === 'true');
        refreshIcons();
    });
    const guideButton = document.createElement('button');
    guideButton.type = 'button';
    guideButton.className = 'studio-secondary-button shelf-guide';
    guideButton.setAttribute('aria-controls', 'studioProjectGuide');

    function syncGuide(){
        const guide = document.getElementById('studioProjectGuide');
        if(!guide) return;
        const expanded = guideExpanded ?? (!state.loading && !state.loadError && !state.projects.length);
        guide.hidden = !expanded;
        guideButton.setAttribute('aria-expanded', String(expanded));
        guideButton.textContent = expanded ? L('收起指南','Hide guide') : L('使用指南','Guide');
    }

    guideButton.addEventListener('click', () => {
        guideExpanded = guideButton.getAttribute('aria-expanded') !== 'true';
        syncGuide();
    });

    function renderGuide(){
        document.querySelector('.studio-project-toolbar-heading')?.append(guideButton, density);
        density.setAttribute('aria-label', L('紧凑列表','Compact list'));
        let compact = gridView.classList.contains('compact');
        try { compact = localStorage.getItem(densityKey) === 'true'; } catch {}
        setDensity(compact);
        let guide = document.getElementById('studioProjectGuide');
        if(!guide){guide=document.createElement('section');guide.id='studioProjectGuide';guide.className='studio-project-guide';document.querySelector('.studio-project-toolbar').after(guide);}
        const create = [
            L('新建项目', 'Create a project'),
            L('点“新建项目”，输入作品名，再点“创建项目”。', 'Choose New project, enter a name and select Create project.')
        ];
        const prepare = [
            L('准备创作技能（可选）', 'Prepare creative skills (optional)'),
            L('点“准备创作技能”，复制指令发给外部 Agent，按需安装或更新。', 'Choose Prepare creative skills and send the instructions to your Agent. You decide what to install or update.')
        ];
        const connect = [
            module === 'canvas' ? L('请 Agent 协助（可选）', 'Work with an Agent (optional)') : L('让 Agent 读取项目', 'Connect your Agent to the project'),
            L('点“Agent 接入”复制指令，连同创作要求发给外部 Agent。它会先核对作品，再按要求处理。', 'Choose Connect Agent. Send the copied instructions and your request together. The Agent checks the project before starting.')
        ];
        const openProject = {
            canvas: [L('打开画布，连接节点', 'Open the canvas and connect nodes'), L('点项目卡片上的“打开项目”。双击画布空白处添加素材或生成节点，把素材连到生成节点后即可配置并运行。', 'Choose Open project on the card. Double-click a blank area to add an asset or a generation node. Connect the asset to the generation node, then configure and run it.')],
            hypit: [L('查看视频制作进度', 'Review video production'), L('点“打开项目”查看 Agent 已写入的内容。视频生成后，可在项目中预览；关闭页面后，已提交的后台任务会继续运行。', 'Choose Open project to review what your Agent has saved. When the video is ready, preview it in the project. Submitted background tasks continue if you close the page.')],
            article: [L('预览并复制文章', 'Preview and copy the article'), L('点“打开项目”，在左栏选择要用的标题、封面和正文版本。检查排版后，点“复制正文”即可粘贴到公众号编辑器。', 'Choose Open project. In the left panel, select the title, cover and body versions you want. Review the layout, then choose Copy article and paste it into the WeChat editor.')],
            music: [L('查看歌词，试听歌曲', 'Read the lyrics and listen'), L('点“打开项目”查看歌词和乐谱。已有音频时，在“音频结果”中点播放图标可试听。点版本卡片会把它设为当前版本。', 'Choose Open project to read the lyrics and score. When audio is available, use the play icon in Audio results to listen. Selecting a version makes it the current one.')],
            script: [L('按场阅读和编辑剧本', 'Read and edit a scene'), L('点“打开项目”，从目录选择一集阅读。要修改某段台词或动作描写，选中对应的场或分段，再编辑正文。', 'Choose Open project and select an episode in the directory to read it. To revise dialogue or action, select the scene or segment and edit its text.')],
            live2d: [L('打开可动角色', 'Open a rigged avatar'), L('先看卡片上的图层数。“静态立绘”需要 Agent 绑定动作。打开可动项目，切到“主播”用“手动”试表情和动作，或切到“桌宠”点空白处让它跑过去。', 'Check the layer counts on the card. Still artwork needs rigging by your Agent. In a rigged project, choose Presenter → Manual to try gestures or switch to Companion and click the stage to run.')],
            motion: [L('打开动画工作台', 'Open the animation workbench'), L('点“打开项目”进入这部作品的原生工作台。可以导入素材，查看 Agent 加入的制作简报、关键帧和预览。', 'Choose Open project to import media and review the brief, keyframes and previews added by your Agent.')],
            novel: [L('阅读章节，查阅设定', 'Read chapters and look up story details'), L('点“打开项目”，从目录选择章节阅读正文。想确认人物在某个故事阶段的设定，可打开“设定库”，选择人物条目和相应版本。', 'Choose Open project and select a chapter in the directory. To check a character’s details at a particular point in the story, open Settings, select the character entry and choose the relevant version.')]
        };
        const directAvatar = [
            L('把图片或想法发给 Agent', 'Send artwork or describe your character'),
            L('有图时说“把这张图做成能说话、能挥手的角色”。也可以说“设计一位蓝衣讲解员，画好后拆件并保存到本项目”。生成和拆件使用“API 设置 → 虚拟形象”的图片创作端口，每个部件分别计费。', 'Try “Turn this image into a talking avatar that can wave” or “Design a host in a blue jacket, then rig and save it here.” The image output in API Settings → Virtual Avatar runs once per generated part.')
        ];
        const steps = module === 'live2d' ? [create, connect, directAvatar, openProject[module]] : module === 'canvas'
            ? [create, openProject[module], connect, prepare]
            : [create, prepare, connect, openProject[module]];
        guide.innerHTML=steps.map(([title,body],i)=>`<div><b>${i+1}</b><section><strong>${escapeHtml(title)}</strong><p>${escapeHtml(body)}</p></section></div>`).join('');
    }

    async function showInstructions(title, intro, value, host=window){
        const doc=host.document;
        let dialog=doc.getElementById('studioConnectionDialog');
        if(!dialog){
            dialog=doc.createElement('dialog');dialog.id='studioConnectionDialog';dialog.className='studio-instructions';
            dialog.innerHTML='<h2></h2><p></p><textarea readonly></textarea><div><button data-copy class="studio-primary-button"></button><button data-close class="studio-secondary-button"></button></div>';
            doc.body.append(dialog);
            dialog.querySelector('[data-close]').onclick=()=>dialog.close();
            dialog.addEventListener('close',()=>{if(dialog.open)return;const target=dialog.returnTarget;dialog.returnTarget=null;if(doc.activeElement===doc.body&&target?.isConnected)target.focus();});
        }
        dialog.querySelector('h2').textContent=title;dialog.querySelector('p').textContent=intro;
        dialog.querySelector('textarea').value=value;dialog.querySelector('textarea').setAttribute('aria-label',title);
        const button=dialog.querySelector('[data-copy]');button.textContent=L('复制指令','Copy instructions');
        button.onclick=async()=>{button.textContent=await copyText(value,dialog.querySelector('textarea'))?L('已复制，请粘贴给 Agent','Copied — paste into your Agent'):L('请选中上方内容复制','Select the text above to copy');};
        dialog.querySelector('[data-close]').textContent=L('关闭','Close');dialog.returnTarget=doc.activeElement;dialog.showModal();dialog.querySelector('textarea').focus();dialog.querySelector('textarea').select();
    }

    let instructionRequest = 0;

    async function connectProject(project,host=window){
        const request = ++instructionRequest;
        const stillCurrent = () => request === instructionRequest && (host===window || workspace?.isCurrent(module));
        try {
            const response = await api(`/api/studio/projects/${encodeURIComponent(project.id)}/connection?module=${encodeURIComponent(module)}&lang=${isEnglish()?'en':'zh'}`);
            if(!stillCurrent()) return;
            if(response?.project_id !== project.id || response.module !== module || typeof response.text !== 'string' || !response.text.trim()){
                throw new Error(L('未取得这个项目的接入指令。请刷新项目列表后重试。','Could not verify the instructions for this project. Refresh the project list and try again.'));
            }
            const introduction = module === 'live2d'
                ? L('复制指令发给外部 Agent，可以同时附图并说“把这张图做成我的虚拟形象，拆好眼口和双臂，试一下挥手”。已有角色可以说“把左手抬高一点，保留其他动作”或“把这个 GLB 设为同一角色的桌宠，接入我的工作状态”。', 'Send these instructions to your external Agent with an image and ask “Rig the face and arms, then test the wave.” For an existing avatar try “Raise the left arm a little” or “Use this GLB as my companion and connect my work status.”')
                : L('点“复制指令”，粘贴到外部 Agent 对话中发送。可以同时写明任务。Agent 核对项目后会直接执行，并回复结果。','Choose Copy instructions and send them in your external Agent chat. Include your task in the same message. The Agent verifies the project, completes the task and reports back.');
            await showInstructions(L('接入：','Connect: ')+(response.project?.name || project.name), introduction, response.text,host);
        } catch(error){ if(stillCurrent()) await dialogAlert(error?.message || copy().operationFailed, {type:'warning'},host); }
    }

    async function prepareEnvironment(){
        const request = ++instructionRequest;
        try {
            const response = await api(`/api/studio/modules/${encodeURIComponent(module)}/preparation?lang=${isEnglish()?'en':'zh'}`);
            if(request !== instructionRequest) return;
            if(response?.module !== module || typeof response.text !== 'string' || !response.text.trim()) throw new Error(copy().prepareFailed);
            const title = L('准备创作技能','Prepare creative skills');
            const intro = L('点“复制指令”，粘贴到外部 Agent 对话中并发送。Agent 会检查已安装的创作技能，发现新版时会先问你是否更新。也可以关闭弹窗，直接使用项目。','Choose Copy instructions, then paste and send them in your external Agent chat. The Agent checks your installed creative skills and asks before updating. You can also close this dialog and go straight to your project.');
            await showInstructions(title, intro, response.text);
        } catch(error){ if(request === instructionRequest) await dialogAlert(error?.message || copy().prepareFailed, {type:'warning', title:copy().prepareTitle}); }
    }

    function downloadBlob(blob, filename){
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url; link.download = filename; document.body.appendChild(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
    }

    function safeName(value, fallback='canvas'){
        return String(value || fallback).replace(/[\\/:*?"<>|]+/g, '_').trim().slice(0, 60) || fallback;
    }

    async function readCanvas(project){
        const response = await api(`/api/canvases/${encodeURIComponent(project.id)}`);
        return response?.canvas || response;
    }

    async function exportCanvasJson(project,host=window){
        try {
            const canvas = await readCanvas(project);
            downloadBlob(new Blob([JSON.stringify(canvas, null, 2)], {type:'application/json'}), `${safeName(canvas?.title || project.name)}.json`);
        } catch(error){ await dialogAlert(error?.message || copy().exportFailed, {type:'warning'},host); }
    }

    async function exportCanvasZip(project,host=window){
        try {
            const canvas = await readCanvas(project);
            const response = await fetch('/api/canvas-workflows/export', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({nodes:canvas?.nodes || [], connections:canvas?.connections || [], settings:canvas?.settings || {}, name:canvas?.title || project.name, filename:`${safeName(canvas?.title || project.name)}.zip`, include_resources:true})});
            if(!response.ok) throw await responseError(response);
            downloadBlob(await response.blob(), `${safeName(canvas?.title || project.name)}.zip`);
            await dialogAlert(copy().zipHint, {type:'info', title:copy().exported},host);
        } catch(error){ await dialogAlert(error?.message || copy().exportFailed, {type:'warning'},host); }
    }

    async function showImportGuide(){
        await dialogAlert(copy().importHint, {type:'info', title:copy().importTitle});
    }

    async function refreshTrashBadge(){
        if(module !== 'canvas') return;
        try {
            const data = await api('/api/canvases/trash');
            const badge = document.getElementById('studioTrashBadge');
            const count = Array.isArray(data?.canvases) ? data.canvases.length : 0;
            state.trashCount = count;
            if(badge){ badge.textContent = String(count); badge.hidden = count < 1; }
        } catch(e) {}
    }

    function trashCardMarkup(canvas){
        return `<article class="studio-trash-card" data-trash-id="${escapeHtml(canvas.id)}">
            <h3>${escapeHtml(canvas.title || canvas.name || L('未命名画布','Untitled canvas'))}</h3>
            <p>${escapeHtml(copy().updated)} ${escapeHtml(formatTime(canvas.deleted_at || canvas.updated_at))}</p>
            <div class="studio-trash-card-actions">
                <button class="studio-card-action" type="button" data-trash-action="restore" data-trash-id="${escapeHtml(canvas.id)}">${escapeHtml(copy().restore)}</button>
                <button class="studio-card-action danger" type="button" data-trash-action="purge" data-trash-id="${escapeHtml(canvas.id)}">${escapeHtml(copy().purge)}</button>
            </div>
        </article>`;
    }

    async function openTrash(){
        const panel = document.getElementById('studioTrashPanel');
        const list = document.getElementById('studioTrashList');
        if(!panel || !list) return;
        panel.hidden = false;
        list.innerHTML = `<div class="studio-trash-empty">${escapeHtml(copy().loading)}</div>`;
        try {
            const data = await api('/api/canvases/trash');
            const items = Array.isArray(data?.canvases) ? data.canvases : [];
            list.innerHTML = items.length ? items.map(trashCardMarkup).join('') : `<div class="studio-trash-empty">${escapeHtml(copy().trashEmpty)}</div>`;
            refreshIcons();
            await refreshTrashBadge();
        } catch(error){ list.innerHTML = `<div class="studio-trash-empty">${escapeHtml(error?.message || copy().operationFailed)}</div>`; }
    }

    function closeTrash(){ const panel = document.getElementById('studioTrashPanel'); if(panel) panel.hidden = true; }

    async function restoreCanvas(id){
        try {
            await api(`/api/canvases/${encodeURIComponent(id)}/restore`, {method:'POST'});
            await openTrash(); await loadProjects();
            await dialogAlert(copy().restoreDone, {type:'info'});
        } catch(error){ await dialogAlert(error?.message || copy().operationFailed, {type:'warning'}); }
    }

    async function purgeCanvas(id){
        if(!await dialogConfirm(copy().purgeConfirm, {type:'danger'})) return;
        try {
            await api(`/api/canvases/${encodeURIComponent(id)}/purge`, {method:'DELETE'});
            await openTrash(); await refreshTrashBadge();
            await dialogAlert(copy().purgeDone, {type:'info'});
        } catch(error){ await dialogAlert(error?.message || copy().operationFailed, {type:'warning'}); }
    }

    function projectById(id){ return state.projects.find(project => String(project.id) === String(id)); }

    function performAction(type,id,event,host=window){
        const project=projectById(id);
        if(!project || (host!==window && !workspace?.isCurrent(module))) return;
        switch(type){
            case 'models': return host.open('/static/api-settings.html?section=hypit','_blank','noopener');
            case 'media': return host.open('/static/asset-manager.html?'+new URLSearchParams({tab:'projects',module:project.module,project:project.id}), '_blank', 'noopener');
            case 'open': return openProject(project,event.metaKey || event.ctrlKey || event.shiftKey);
            case 'separate': return host.open(projectPath(project),'_blank','noopener');
            case 'rename': return renameProject(project,host);
            case 'delete': return deleteProject(project,host);
            case 'connect': return connectProject(project,host);
            case 'export-json': return exportCanvasJson(project,host);
            case 'export-zip': return exportCanvasZip(project,host);
        }
    }

    function showProjectMenu(id,x,y,host=window){
        const project=projectById(id);
        if(!project) return;
        const doc=host.document;
        doc.querySelector('.pt-context')?.remove();
        const menu=doc.createElement('div');
        menu.className='pt-context';
        menu.popover='auto';
        menu.setAttribute('role','group');
        menu.setAttribute('aria-label',project.name);
        menu.innerHTML='<strong>'+escapeHtml(project.name)+'</strong>'+projectActions(project).map(item=>actionMarkup(project,item,true)).join('');
        doc.body.append(menu);
        host.lucide?.createIcons({root:menu});
        menu.addEventListener('toggle',()=>{if(!menu.matches(':popover-open'))menu.remove()});
        menu.addEventListener('click',event=>{
            const action=event.target.closest('[data-card-action]');
            if(!action)return;
            menu.hidePopover();
            performAction(action.dataset.cardAction,id,event,host);
        });
        menu.addEventListener('keydown',event=>{
            const items=[...menu.querySelectorAll('button')];
            const i=items.indexOf(doc.activeElement);
            const next={ArrowDown:i+1,ArrowUp:i-1,Home:0,End:items.length-1}[event.key];
            if(next===undefined)return;
            event.preventDefault();
            items[(next+items.length)%items.length].focus();
        });
        menu.showPopover();
        const bounds=menu.getBoundingClientRect();
        menu.style.left=Math.max(6,Math.min(x,host.innerWidth-bounds.width-6))+'px';
        menu.style.top=Math.max(6,Math.min(y,host.innerHeight-bounds.height-6))+'px';
        menu.querySelector('button').focus({preventScroll:true});
    }
    page.addEventListener('contextmenu',event=>{
        const card=event.target.closest('.studio-project-card');
        if(!card || event.target.closest('[popover],input,textarea') || window.getSelection()?.toString())return;
        event.preventDefault();
        showProjectMenu(card.dataset.projectId,event.clientX,event.clientY);
    });

    let dismissedMenu = false;
    page.addEventListener('pointerdown', event => {
        dismissedMenu = !!document.querySelector('.shelf-actions:popover-open,.pt-context:popover-open') && !event.target.closest('[popover]');
    });
    page.addEventListener('click', event => {
        const templateOption = event.target.closest('.article-template-option');
        if(templateOption && page.contains(templateOption)){
            selectArticleTemplate(templateOption.dataset.templateId);
            return;
        }
        const card = event.target.closest('.studio-project-card');
        if(card && !event.target.closest('button, a, [popover]') && !window.getSelection()?.toString() && !dismissedMenu){

            openProject(projectById(card.dataset.projectId), event.metaKey || event.ctrlKey || event.shiftKey);
            return;
        }
        const action = event.target.closest('[data-card-action]');
        action?.closest('[popover]')?.hidePopover();
        if(action){
            performAction(action.dataset.cardAction,action.dataset.projectId,event);
            return;
        }
        const trashAction = event.target.closest('[data-trash-action]');
        if(trashAction){
            if(trashAction.dataset.trashAction === 'restore') restoreCanvas(trashAction.dataset.trashId);
            if(trashAction.dataset.trashAction === 'purge') purgeCanvas(trashAction.dataset.trashId);
        }
    });

    document.getElementById('articleTemplateGrid')?.addEventListener('keydown', event => {
        const active = event.target.closest('.article-template-option');
        if(!active) return;
        const options = [...(document.getElementById('articleTemplateGrid')?.querySelectorAll('.article-template-option') || [])];
        const index = options.indexOf(active);
        let next = -1;
        if(event.key === 'ArrowDown' || event.key === 'ArrowRight') next = (index + 1) % options.length;
        else if(event.key === 'ArrowUp' || event.key === 'ArrowLeft') next = (index - 1 + options.length) % options.length;
        else if(event.key === 'Home') next = 0;
        else if(event.key === 'End') next = options.length - 1;
        if(next < 0 || !options.length) return;
        event.preventDefault();
        selectArticleTemplate(options[next].dataset.templateId, {keyboard:true});
    });

    articleCategoryFilters?.addEventListener('click', event => {
        const tab = event.target.closest('[data-article-filter]');
        if(!tab || tab.dataset.articleFilter === state.articleFilter) return;
        state.articleFilter = tab.dataset.articleFilter;
        renderProjects();
    });

    articleCategoryFilters?.addEventListener('keydown', event => {
        const index = articleCategoryTabs.indexOf(event.target);
        if(index < 0) return;
        const length = articleCategoryTabs.length;
        let next;
        if(event.key === 'ArrowRight') next = (index + 1) % length;
        else if(event.key === 'ArrowLeft') next = (index - 1 + length) % length;
        else if(event.key === 'Home') next = 0;
        else if(event.key === 'End') next = length - 1;
        else return;
        event.preventDefault();
        articleCategoryTabs[next].click();
        articleCategoryTabs[next].focus();
    });

    document.getElementById('studioProjectSearch')?.addEventListener('input', event => { state.query = event.target.value || ''; renderProjects(); });
    document.getElementById('studioNewProjectButton')?.addEventListener('click', createProject);
    document.getElementById('studioPrepareButton')?.addEventListener('click', prepareEnvironment);
    document.getElementById('studioImportGuide')?.addEventListener('click', showImportGuide);
    document.getElementById('studioTrashButton')?.addEventListener('click', openTrash);
    document.getElementById('studioTrashClose')?.addEventListener('click', closeTrash);
    document.getElementById('studioOpenFallbackClose')?.addEventListener('click', () => { const node = document.getElementById('studioOpenFallback'); if(node) node.hidden = true; state.blockedProject = null; });
    document.getElementById('studioOpenFallbackButton')?.addEventListener('click', () => {
        if(state.blockedProject) navigatePopup(window.open('', '_blank'), state.blockedProject);
    });
    document.getElementById('studioThemeToggle')?.addEventListener('click', () => {
        const current = window.StudioTheme?.get?.() || 'light';
        window.StudioTheme?.set?.(current === 'dark' ? 'light' : 'dark');
        updateLanguage();
    });
    document.getElementById('studioLanguageToggle')?.addEventListener('click', () => {
        window.StudioI18n?.toggle?.();
        updateLanguage();
    });
    document.addEventListener('keydown', event => { if(event.key === 'Escape') closeTrash(); });
    window.addEventListener('studio-lang-change', updateLanguage);
    window.addEventListener('message', event => {
        if(event.origin !== location.origin || event.source !== window.parent) return;
        if(event.data?.type === 'studio-lang' && event.data.lang && window.StudioI18n) window.StudioI18n.set(event.data.lang);
    });

    async function runtimeSetup(){
        if(module!=='hypit')return;
        try{
            const status=await api('/api/studio/hypit/runtime');
            if(status.ready)return;
            const button=document.createElement('button');button.className='studio-secondary-button';button.type='button';
            button.textContent=L('安装预览组件','Install preview component');
            document.getElementById('studioPrepareButton').after(button);
            button.onclick=async()=>{
                if(!await dialogConfirm(L('首次使用需要下载视频克隆预览组件到工作台。它用于打开作品，与 Agent 端的创作技能不同。现在安装？','Download the Video Cloning preview component into this workbench? It opens your work and is separate from the creative skills in your Agent.'),{title:L('安装预览组件','Install preview component')}))return;
                button.disabled=true;button.textContent=L('正在安装…','Installing…');
                try{await api('/api/studio/hypit/runtime/prepare',{method:'POST'});button.remove();}
                catch(error){button.disabled=false;button.textContent=L('重试安装','Retry installation');await dialogAlert(error.message,{type:'warning'});}
            };
        }catch(error){await dialogAlert(error.message,{type:'warning'});}
    }
    updateLanguage();
    refreshIcons();
    loadProjects();
    loadArticleTemplates();
    runtimeSetup();
})();
