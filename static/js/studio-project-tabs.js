/* The shelf owns the project catalogue. The shell owns navigation only.
   Keep mounted editors in place: moving an iframe in the DOM reloads it. */
(() => {
    'use strict';
    const stage = document.querySelector('.stage');
    const modules = new Map();
    const narrow = matchMedia('(max-width: 1050px)');
    const entry = new URLSearchParams(location.search);
    const entryModule = entry.get('studioModule');
    const tr = (zh,en) => window.StudioI18n?.lang() === 'en' ? en : zh;
    const key = (module, field) => 'studio.projectTabs.' + module + '.' + field;
    const read = (store, name) => {
        try { return JSON.parse(store.getItem(name)); } catch { return null; }
    };
    function write(store,name,value){
        try { store.setItem(name,JSON.stringify(value)); } catch {}
    }
    let current = null, drawer = false;
    const ui = document.createElement('div');
    ui.className = 'project-switcher';
    ui.hidden = true;
    ui.innerHTML = `
        <header class="pt-header">
            <button class="pt-toggle" aria-controls="ptDirectory"><i data-lucide="panel-left-open"></i></button>
            <button class="pt-home"><i data-lucide="layout-grid"></i><span></span></button>
            <div class="pt-tabs"></div>
            <button class="pt-list" aria-expanded="false"><i data-lucide="list"></i><span></span></button>
        </header>
        <div class="pt-shade" hidden></div>
        <section id="ptDirectory" hidden>
            <div class="pt-heading"><strong></strong><button class="pt-hide" aria-controls="ptDirectory" aria-expanded="true"><i data-lucide="panel-left-close"></i></button></div>
            <label class="pt-find"><i data-lucide="search"></i><input type="search"></label>
            <div class="pt-projects"></div>
        </section>
        <section class="pt-picker" hidden>
            <label class="pt-find"><i data-lucide="search"></i><input type="search"></label>
            <div class="pt-results"></div>
        </section>`;
    stage.prepend(ui);
    const get = selector => ui.querySelector(selector);
    const tabs = get('.pt-tabs'), home = get('.pt-home'), toggle = get('.pt-toggle');
    const directory = get('#ptDirectory'), projects = get('.pt-projects'), query = get('#ptDirectory input');
    const list = get('.pt-list'), picker = get('.pt-picker'), filter = get('.pt-picker input');
    const shade = get('.pt-shade');
    const renderIcons = root => lucide.createIcons({root});
    renderIcons(ui);
    const node = (tag,cls,text) => {
        const el = document.createElement(tag);
        el.className = cls;
        if(text !== undefined) el.textContent = text;
        return el;
    };
    function label(el,text){
        el.title = text;
        el.setAttribute('aria-label',text);
    }
    function namedButton(project,full=false){
        const button = node('button','pt-name');
        const name = project.name;
        button.dataset.openId = project.id;
        label(button,name);
        // Reserve the end for episode numbers, dates and distinguishing suffixes.
        const parts = Array.from(name);
        const tail = !full && parts.length > 9 ? parts.splice(-6).join('') : '';
        button.append(node('span','pt-start',parts.join('')));
        if(tail) button.append(node('span','pt-end',tail));
        return button;
    }
    function dismiss(event){
        if(event?.target?.closest('.pt-context')) return;
        picker.hidden = true;
        document.querySelector('.pt-context:popover-open')?.hidePopover();
        const shelfDoc=current?.shelf.contentDocument;
        if(shelfDoc && event?.target?.ownerDocument!==shelfDoc) shelfDoc.querySelector('.pt-context:popover-open')?.hidePopover();
        list.setAttribute('aria-expanded','false');
    }
    function remember(m){
        write(sessionStorage,key(m.id,'open'),{ids:[...m.open.keys()],active:m.active,history:m.history});
    }
    function isOpen(module,id){return modules.get(module)?.open.has(String(id)) || false}
    function projectRow(m,p,full){
        const row = node('div','pt-row');
        row.dataset.id = p.id;
        const name = namedButton(p,full);
        row.append(name);
        if(!full){
            const pin = node('button','pt-pin');
            pin.dataset.pin = p.id;
            const pinned = m.pins.has(p.id);
            pin.setAttribute('aria-pressed',String(pinned));
            label(pin,(pinned?tr('取消置顶','Unpin'):tr('置顶','Pin'))+' · '+p.name);
            pin.innerHTML = '<i data-lucide="'+(pinned?'pin-off':'pin')+'"></i>';
            row.append(pin);
        }
        return row;
    }
    function markRows(root,m){
        for(const el of root.querySelectorAll('.pt-row')){
            const id = el.dataset.id;
            el.classList.toggle('is-open',m.open.has(id));
            el.firstChild.setAttribute('aria-current',String(m.active === id));
        }
    }
    function renderRows(m,full=false){
        const root = full ? get('.pt-results') : projects;
        const scroll = root.scrollTop;
        const term = (full ? filter : query).value.trim().toLocaleLowerCase();
        const items = full ? [...m.open.values()].map(t=>t.project) : [...m.catalog.values()];
        const matches = items.filter(p=>p.name.toLocaleLowerCase().includes(term));
        const content = document.createDocumentFragment();
        function group(title,rows){
            if(!rows.length) return;
            if(title) content.append(node('h3','pt-label',title));
            for(const p of rows) content.append(projectRow(m,p,full));
        }
        if(!matches.length) content.append(node('p','pt-label',tr('没有匹配的项目','No matching projects')));
        else if(full || term) group('',matches);
        else {
            group(tr('置顶','Pinned'),matches.filter(p=>m.pins.has(p.id)));
            group(tr('最近更新','Recently updated'),matches.filter(p=>!m.pins.has(p.id)));
        }
        root.replaceChildren(content);
        renderIcons(root);
        markRows(root,m);
        root.scrollTop = scroll;
    }
    function drawTabs(m){
        const scroll = tabs.scrollLeft;
        const content = document.createDocumentFragment();
        for(const [id,tab] of m.open){
            const item = node('div','pt-tab');
            const button = namedButton(tab.project);
            button.setAttribute('aria-current',String(m.active === id));
            const close = node('button','pt-close');
            close.dataset.close = id;
            label(close,tr('关闭标签','Close tab')+' · '+tab.project.name);
            close.innerHTML = '<i data-lucide="x"></i>';
            item.append(button,close);
            content.append(item);
        }
        tabs.replaceChildren(content);
        renderIcons(tabs);
        tabs.scrollLeft = scroll;
        home.setAttribute('aria-current',String(!m.active));
        get('.pt-list span').textContent = m.open.size;
        label(list,tr('查找已打开的项目','Find an open project')+' · '+m.open.size);
        revealTab();
    }
    function revealTab(){
        const item = get('.pt-tab [aria-current=true]')?.parentElement;
        if(item) item.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    new ResizeObserver(revealTab).observe(tabs);
    function layout(){
        const detail = !!current?.active;
        const show = detail && (narrow.matches ? drawer : !current.folded);
        ui.hidden = !current?.open.size;
        stage.classList.toggle('pt-enabled',!ui.hidden);
        stage.classList.toggle('pt-split',show && !narrow.matches);
        directory.hidden = !show;
        shade.hidden = !(narrow.matches && show);
        toggle.hidden = !detail || show;
        toggle.setAttribute('aria-expanded',String(show));
        if(show) projects.scrollTop = current.scroll;
    }
    function toggleDirectory(){
        if(!current?.active) return;
        if(narrow.matches) drawer = !drawer;
        else {
            current.folded = !current.folded;
            write(localStorage,key(current.id,'folded'),current.folded);
        }
        layout();
        if(directory.hidden) toggle.focus({preventScroll:true});
        else query.focus({preventScroll:true});
    }
    function language(){
        if(!current) return;
        const text = tr('项目管理','Projects');
        get('.pt-home span').textContent = text;
        label(home,text);
        label(toggle,tr('展开项目目录','Show project directory'));
        label(get('.pt-hide'),tr('收起项目目录','Hide project directory'));
        get('.pt-heading strong').textContent = window.StudioI18n.t('nav.'+current.id);
        query.placeholder = tr('搜索本板块项目','Search projects');
        filter.placeholder = tr('搜索已打开的项目','Search open projects');
        for(const el of [query,filter]) el.setAttribute('aria-label',el.placeholder);
    }
    function editor(m,tab){
        if(tab.frame) return tab.frame;
        const frame = document.createElement('iframe');
        frame.dataset.projectModule = m.id;
        frame.dataset.projectId = tab.project.id;
        frame.title = tab.project.name;
        frame.allow = 'fullscreen; autoplay; clipboard-write; picture-in-picture';
        frame.inert = true;
        frame.addEventListener('load',()=>{
            syncThemeToFrame(frame);
            syncScaleToFrame(frame);
            syncLanguageToFrame(frame);
            try { frame.contentDocument.addEventListener('pointerdown',dismiss,true); } catch {}
        });
        frame.src = tab.project.url;
        stage.append(frame);
        tab.frame = frame;
        return frame;
    }
    function foreground(frame){
        for(const old of stage.querySelectorAll('iframe.active')){
            if(old === frame) continue;
            old.inert = true;
            old.classList.remove('active');
        }
        frame.inert = false;
        frame.classList.add('active');
    }
    function show(m,{rebuild=false}={}){
        if(current !== m) return;
        dismiss();
        drawer = false;
        layout();
        if(rebuild){
            language();
            query.value = m.query;
            projects.replaceChildren();
        }
        if(m.active && !projects.firstChild){
            renderRows(m);
            projects.scrollTop = m.scroll;
        }else markRows(projects,m);
        drawTabs(m);
        const tab = m.open.get(m.active);
        foreground(tab ? editor(m,tab) : m.shelf);
        document.title = (tab ? tab.project.name+' · ' : '')+window.StudioI18n.t('studio.productName');
    }
    function select(m,id){
        if(id){
            const project = m.catalog.get(id);
            if(!m.open.has(id)){
                if(!project) return;
                m.open.set(id,{project,frame:null});
            }
            m.history = [id,...m.history.filter(x=>x!==id)];
        }
        m.active = id;
        remember(m);
        show(m);
        if(!id) m.refresh?.();
    }
    function needsCloseCheck(m,tab){
        if(!tab.frame) return false;
        // Removing an iframe does not run the browser's tab-close prompt.
        // Query the editor's own guards, leaving its draft in place on cancel.
        const win = tab.frame.contentWindow;
        let guarded = ['hypit','motion'].includes(m.id);
        try {
            guarded ||= !win.dispatchEvent(new win.Event('beforeunload',{cancelable:true}));
        } catch { guarded = true; }
        return guarded;
    }
    async function close(m,id){
        const tab = m.open.get(id);
        if(!tab) return;
        if(needsCloseCheck(m,tab)){
            const name = tab.project.name;
            const message = ['motion','hypit'].includes(m.id)
                ? tr('请先在「'+name+'」里确认进度已保存。工作台无法核实原生编辑器的保存状态，关闭标签可能丢失未保存的改动。','Check that “'+name+'” has been saved in its editor. The workbench cannot verify this. Closing the tab could lose unsaved changes.')
                : tr('「'+name+'」还有改动未确认保存。关闭标签可能丢失这些内容。','Changes in “'+name+'” may not be saved yet. Closing this tab could lose them.');
            const confirmed = await StudioDialog.confirm(message,{
                title:tr('关闭项目标签？','Close project tab?'),type:'warning',
                cancelText:tr('保留标签','Keep tab'),confirmText:tr('仍然关闭','Close anyway')
            });
            if(!confirmed || current !== m || tab !== m.open.get(id)) return;
        }
        tab.frame?.remove();
        m.open.delete(id);
        m.history = m.history.filter(x=>x!==id);
        if(m.active === id) m.active = m.history[0] || '';
        remember(m);
        show(m);
        if(!m.active) m.refresh?.();
        (get('.pt-tab [aria-current=true]') || home).focus({preventScroll:true});
    }
    function activate(id,shelf){
        if(current && !directory.hidden) current.scroll = projects.scrollTop;
        dismiss();
        if(!shelf.dataset.src.includes('-list.html')){
            current = null;
            layout();
            foreground(shelf);
            document.title = window.StudioI18n.t('studio.productName');
            return;
        }
        if(!modules.has(id)){
            const pins = read(localStorage,key(id,'pins'));
            modules.set(id,{id,shelf,active:'',catalog:new Map(),open:new Map(),history:[],query:'',scroll:0,
                pins:new Set(Array.isArray(pins)?pins:[]),folded:read(localStorage,key(id,'folded'))===true});
            shelf.addEventListener('load',()=>shelf.contentDocument?.addEventListener('pointerdown',dismiss,true));
        }
        current = modules.get(id);
        show(current,{rebuild:true});
        current.refresh?.();
    }
    function sync(source,module,records,refresh,showProjectMenu){
        const m = modules.get(module);
        if(!m || source !== m.shelf.contentWindow) return;
        const catalog = new Map();
        for(const p of records){
            let url;
            try { url = new URL(p.url,location.origin); } catch { continue; }
            const id = String(p.id);
            if(url.origin !== location.origin || !url.pathname.startsWith('/static/')) continue;
            catalog.set(id,{id,name:String(p.name || id),url:url.href});
        }
        const seen = new Set(), duplicates = new Set();
        for(const p of catalog.values()){
            if(seen.has(p.name)) duplicates.add(p.name);
            seen.add(p.name);
        }
        for(const p of catalog.values()) if(duplicates.has(p.name)) p.name += ' · '+p.id.slice(-6);
        m.catalog = catalog;
        const firstRead = !m.refresh;
        if(firstRead){
            const saved = read(sessionStorage,key(module,'open'));
            if(Array.isArray(saved?.ids)){
                for(const id of saved.ids) if(catalog.has(id)) m.open.set(id,{project:catalog.get(id),frame:null});
                m.history = [...new Set([...(Array.isArray(saved.history)?saved.history:[]),...m.open.keys()])].filter(id=>m.open.has(id));
                if(m.open.has(saved.active)) m.active = saved.active;
            }
            const requested = module===entryModule && entry.get('studioProject');
            if(requested){
                const url = new URL(location.href);
                url.searchParams.delete('studioProject');
                url.searchParams.delete('studioModule');
                history.replaceState(history.state,'',url);
                localStorage.setItem('studio_active_page',module);
                if(catalog.has(requested)){
                    if(!m.open.has(requested)) m.open.set(requested,{project:catalog.get(requested),frame:null});
                    m.active = requested;
                    m.history = [requested,...m.history.filter(x=>x!==requested)];
                }else m.active = '';
            }
        }
        m.refresh = refresh;
        m.showProjectMenu = showProjectMenu;
        for(const [id,tab] of m.open){
            if(catalog.has(id)){
                tab.project = catalog.get(id);
                if(tab.frame) tab.frame.title = tab.project.name;
            }else if(!tab.frame){
                m.open.delete(id);
                m.history = m.history.filter(x=>x!==id);
            }
        }
        remember(m);
        if(m !== current) return;
        if(!firstRead && m.active && m.open.has(m.active)){
            // A late catalogue refresh must not dismiss a directory or tab search.
            renderRows(m);
            if(!picker.hidden) renderRows(m,true);
            drawTabs(m);
            document.title = m.open.get(m.active).project.name+' · '+window.StudioI18n.t('studio.productName');
        }else show(m,{rebuild:true});
    }
    window.StudioProjectTabs = {activate,sync,isOpen,entryModule,isCurrent:module=>current?.id===module,open(source,module,id){
        if(current?.id === module && current.shelf.contentWindow === source) select(current,String(id));
    }};
    home.onclick = ()=>select(current,'');
    toggle.onclick = get('.pt-hide').onclick = shade.onclick = toggleDirectory;
    projects.onscroll = ()=>{if(current && !directory.hidden) current.scroll = projects.scrollTop;};
    query.oninput = ()=>{
        current.query = query.value;
        renderRows(current);
        current.scroll = projects.scrollTop = 0;
    };
    list.onclick = ()=>{
        const open = picker.hidden;
        dismiss();
        if(!open) return;
        picker.hidden = false;
        list.setAttribute('aria-expanded','true');
        filter.value = '';
        renderRows(current,true);
        filter.focus();
    };
    filter.oninput = ()=>{renderRows(current,true);get('.pt-results').scrollTop=0;};
    function separate(id){
        const p = current.catalog.get(id) || current.open.get(id)?.project;
        if(p) window.open(p.url,'_blank','noopener');
        dismiss();
    }
    ui.addEventListener('click',event=>{
        const button = event.target.closest('button');
        if(!button) return;
        const {openId,close:closeId,pin} = button.dataset;
        if(closeId) close(current,closeId);
        if(openId){
            if(event.ctrlKey || event.metaKey || event.shiftKey) return separate(openId);
            const fromTabs = tabs.contains(button) || picker.contains(button);
            select(current,openId);
            if(fromTabs) get('.pt-tab [aria-current=true]')?.focus({preventScroll:true});
        }
        if(pin){
            const {pins,id} = current;
            if(pins.has(pin)) pins.delete(pin); else pins.add(pin);
            write(localStorage,key(id,'pins'),[...pins]);
            renderRows(current);
            if(!event.detail) projects.querySelector('[data-pin="'+CSS.escape(pin)+'"]')?.focus();
        }
    });
    ui.addEventListener('contextmenu',event=>{
        const target = event.target.closest('.pt-tab,.pt-row')?.querySelector('[data-open-id]');
        if(!target || !current?.showProjectMenu) return;
        event.preventDefault();
        dismiss();
        current.showProjectMenu(target.dataset.openId,event.clientX,event.clientY,window);
    });
    tabs.addEventListener('wheel',event=>{
        if(tabs.scrollWidth <= tabs.clientWidth || Math.abs(event.deltaX)>=Math.abs(event.deltaY)) return;
        event.preventDefault();
        tabs.scrollLeft += event.deltaY;
    },{passive:false});
    document.addEventListener('pointerdown',e=>{
        if(!e.target.closest('.pt-picker,.pt-list,.pt-context')) dismiss();
    },true);
    document.addEventListener('keydown',event=>{
        if(!current) return;
        if(event.key==='Escape'){
            if(document.querySelector('.pt-context:popover-open,dialog[open],.studio-dialog-overlay')) return;
            if(!picker.hidden){dismiss();list.focus()}
            else if(drawer) toggleDirectory();
        }
        if(event.key==='Enter' && !event.isComposing && (event.target===query || event.target===filter)){
            (event.target===query?projects:picker).querySelector('[data-open-id]')?.click();
        }
    });
    narrow.addEventListener('change',()=>{drawer=false;layout()});
    window.addEventListener('studio-lang-change',()=>{if(current) show(current,{rebuild:true})});
})();
