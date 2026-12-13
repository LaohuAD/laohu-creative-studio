/* 文章项目的预览、主题版本选择与复制；正文由后端/外部 Agent 维护。 */
(function(){
    'use strict';

    const params = new URLSearchParams(location.search);
    const articleId = String(params.get('id') || '').trim();
    const state = {
        article: null, selectedThemeId: '', selectedTitleVariantId: '', selectedCoverVariantId: '',
        revision: 0, loadSequence: 0, selectionSequence: 0, pendingSaves: 0,
        saveChain: Promise.resolve(), lastPreviewKey: '', status: null, syncTimer: 0, unsavedSelection: null,
        busyActions: new Set(), actionFeedback: {}, actionFeedbackTimers: {}, statusTimer: 0, bodyView: 'preview', coverPreviewOpener: null,
        compareTarget: 'left', compareInitialized: false,
        comparePanes: {
            left: {entry: null, sequence: 0, refreshSequence: 0, pending: false, error: '', reconciledManifest: null, reconciledEntryKey: ''},
            right: {entry: null, sequence: 0, refreshSequence: 0, pending: false, error: '', reconciledManifest: null, reconciledEntryKey: ''},
        },
        compareScrollLinked: false, compareScrollLastLane: '', compareScrollAnchorLane: '',
        compareScrollPendingLane: '', compareScrollScheduledLane: '', compareScrollSyncRaf: 0,
        compareScrollSavedProgress: {left: null, right: null},
        compareScrollBindings: {left: null, right: null},
        compareEditSessions: new Map(), compareEditSaveChains: new Map(), compareEditInFlight: new Map(),
        compareEditStatus: {left: null, right: null},
        compareEditDraftSuppressed: new Set(),
        compareEditDraftMemory: new Map(), compareEditDraftWrites: new Map(), compareEditDraftWriteSequence: new Map(),
        compareEditDraftDurabilityPending: new Set(), compareEditDraftDb: null,
        versionManifest: null, versionLoadSequence: 0, versionDetails: new Map(),
        versionLoadState: 'idle', versionRestoreBusy: false,
        layoutPreviewObserver: null, layoutPreviewQueue: [], layoutPreviewInFlight: 0,
        layoutPreviewCache: new Map(), layoutPreviewGeneration: 0, layoutPreviewResizeObservers: new Map(),
    };

    let writingKind='wechat', spokenMode='read';
    let spokenCoverRatio='3:4';
    let spokenTitleField='spokenTitle/douyin';
    const writingDrafts=new Map();

    const $ = selector => document.querySelector(selector);
    const isEnglish = () => String(window.StudioI18n?.lang?.() || document.documentElement.lang || 'zh').toLowerCase().startsWith('en');
    const L = (zh, en) => isEnglish() ? en : zh;
    const escapeHtml = value => String(value == null ? '' : value).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));

    async function api(path, options){
        const response = await fetch(path, options);
        let payload = null;
        try { payload = await response.json(); } catch(e) {}
        if(!response.ok){
            const detail = payload?.detail;
            const error = new Error(typeof detail === 'string' ? detail : detail?.message || `${response.status} ${response.statusText}`);
            error.status = response.status;
            error.detail = detail;
            error.payload = payload;
            throw error;
        }
        return payload;
    }

    function setStatus(zh, en, kind='', retry=false){
        if(state.statusTimer)clearTimeout(state.statusTimer);
        state.status = {zh, en, kind, retry};
        renderStatus();
        if(kind==='success'){
            const current=state.status;
            state.statusTimer=setTimeout(()=>{if(state.status===current){state.status=null;renderStatus();}},3500);
        }
    }

    function clearStatus(){
        if(state.statusTimer)clearTimeout(state.statusTimer);
        state.statusTimer=0;
        state.status=null;
        renderStatus();
    }

    function clearLoadingStatus(){
        if(state.status?.kind!=='loading')return;
        if(state.statusTimer)clearTimeout(state.statusTimer);
        state.statusTimer=0;
        state.status=null;
        renderStatus();
    }

    function setActionFeedback(id, zh='', en='', kind=''){
        if(state.actionFeedbackTimers[id])clearTimeout(state.actionFeedbackTimers[id]);
        state.actionFeedback[id]=zh||en?{zh,en,kind}:null;
        renderActionFeedback(id);
        if((zh||en)&&kind==='success'){
            const current=state.actionFeedback[id];
            state.actionFeedbackTimers[id]=setTimeout(()=>{if(state.actionFeedback[id]===current){state.actionFeedback[id]=null;renderActionFeedback(id);}},3500);
        }
    }

    function renderActionFeedback(id){
        const node=$(`#${id}`);
        const message=state.actionFeedback[id];
        if(!node)return;
        node.textContent=message?(isEnglish()?message.en:message.zh):'';
        node.dataset.state=message?.kind||'';
        node.hidden=!message;
        if(message?.kind==='pending')node.setAttribute('aria-busy','true');
        else node.removeAttribute('aria-busy');
    }

    function beginAction(key,buttonId,feedbackId,pendingZh,pendingEn){
        const button=$(`#${buttonId}`);
        if(state.busyActions.has(key)||!button||button.disabled)return false;
        state.busyActions.add(key);
        refreshActionButtons();
        button.setAttribute('aria-busy','true');
        setActionFeedback(feedbackId,pendingZh,pendingEn,'pending');
        return true;
    }

    function finishAction(key,buttonId,feedbackId,zh,en,kind){
        state.busyActions.delete(key);
        $(`#${buttonId}`)?.removeAttribute('aria-busy');
        refreshActionButtons();
        setActionFeedback(feedbackId,zh,en,kind);
    }

    function refreshActionButtons(){
        const titleButton=$('#articleCopyTitleButton');
        if(titleButton)titleButton.disabled=!currentTitle()||state.busyActions.has('copy-title');
        const coverAvailable=!!currentCover();
        const coverBusy=state.busyActions.has('copy-cover')||state.busyActions.has('download-cover');
        const copyCover=$('#articleCopyCoverButton');
        const downloadCover=$('#articleDownloadCoverButton');
        if(copyCover)copyCover.disabled=!coverAvailable||coverBusy;
        if(downloadCover)downloadCover.disabled=!coverAvailable||coverBusy;
        const content=articleClipboardContent();
        const bodyBusy=state.busyActions.has('copy-article')||state.busyActions.has('export-html');
        const copyButton=$('#articleCopyButton');
        const exportButton=$('#articleExportButton');
        if(copyButton)copyButton.disabled=!content?.html||!content?.text||bodyBusy;
        if(exportButton)exportButton.disabled=!content?.html||bodyBusy;
    }

    function renderStatus(){
        const node = $('[data-article-status]');
        if(!node) return;
        node.replaceChildren();
        if(state.status){
            const message=document.createElement('span');message.textContent=isEnglish()?state.status.en:state.status.zh;node.appendChild(message);
            if(state.status.retry){const button=document.createElement('button');button.id='articleRetrySelectionButton';button.className='article-inline-retry';button.type='button';button.textContent=L('重试保存','Retry save');node.appendChild(button);}
        }
        node.className = `article-status${state.status?.kind ? ` is-${state.status.kind}` : ''}`;
        if(!state.status) node.hidden = true; else node.hidden = false;
    }

    const THEME_LABELS = {
        'moyu-green': {zh:'摸鱼绿',en:'Moyu Green',color:'#6d9e76'},
        'red-white': {zh:'红白色系',en:'Red and White',color:'#ad3838'},
        'graphite-minimal': {zh:'石墨极简风',en:'Graphite Minimal',color:'#343434'},
        'zen-whitespace': {zh:'留白禅意风',en:'Zen Whitespace',color:'#d8d0be'},
        'moyu-ticket': {zh:'摸鱼票据风',en:'Moyu Ticket',color:'#d6a744'},
        'olive-journal': {zh:'橄榄手记',en:'Olive Journal',color:'#69734a'},
        'wedraft-plain-paper': {zh:'素笺',en:'Plain Paper',color:'#7C634E'},
        'wedraft-ink-journal': {zh:'墨刊',en:'Ink Journal',color:'#1A1A1A'},
        'wedraft-jade-notes': {zh:'青岚',en:'Jade Notes',color:'#1F6B5C'},
        'wedraft-blueprint': {zh:'蓝图',en:'Blueprint',color:'#2356B8'},
        'wedraft-cinnabar': {zh:'朱砂',en:'Cinnabar',color:'#A63D33'},
    };

    function themeLabel(id){
        const item=THEME_LABELS[id];
        return item?(isEnglish()?item.en:item.zh):String(id||'');
    }

    function isLayoutHistoryView(){return state.bodyView==='preview'||state.bodyView==='compare';}

    function themeColor(id){return THEME_LABELS[id]?.color||'var(--article-accent)';}

    function variantEntries(){
        const variants=state.article?.variants;
        return variants&&typeof variants==='object'&&!Array.isArray(variants)?Object.entries(variants):[];
    }

    function selectedVariant(){
        const article=state.article;
        if(!article||!state.selectedThemeId)return null;
        const variant=article.variants?.[state.selectedThemeId];
        if(!variant||typeof variant.body_html!=='string'||!variant.body_html.trim())return variant?{variant,current:false,previewable:false,unsafe:false}:null;
        // `valid` means the saved HTML belongs to this theme and passed its digest/safety checks.
        // The composite source hash is provenance only; title and Markdown have independent histories.
        const current=variant.valid===true;
        try{
            validateArticleHtml(variant.body_html);
            return {variant,current,previewable:true,unsafe:false};
        }catch(error){return {variant,current:false,previewable:false,unsafe:true,error};}
    }

    function currentVariant(){
        const selected=selectedVariant();
        return selected?.current&&selected.previewable?selected.variant:null;
    }

    function articlePreviewKey(themeId,variant){
        if(!themeId||!variant)return '';
        return `${themeId}:${variant.html_sha256||variant.body_html}`;
    }

    function currentTitle(){
        const article=state.article;
        if(!article) return null;
        const variant=article.title_variants?.[state.selectedTitleVariantId];
        // 标题是用户可主动复用的历史内容；与当前原文不匹配只表示来源不同，不应禁用历史标题。
        if(variant && variant.valid===true && typeof variant.title==='string' && variant.title.trim()) return variant.title.trim();
        return typeof article.title==='string'?article.title.trim():'';
    }

    function titleChoiceEntries(article){
        const entries=article?.title_variants&&typeof article.title_variants==='object'?Object.entries(article.title_variants):[];
        const groups=new Map();
        for(const [id,item] of entries){
            if(item?.valid!==true||typeof item.title!=='string'||!item.title.trim())continue;
            const title=item.title.trim();
            if(!groups.has(title))groups.set(title,[]);
            groups.get(title).push({id,item,title,ready:true});
        }
        const representatives=new Map();
        for(const [title,group] of groups){
            const selected=group.find(entry=>String(entry.id)===String(state.selectedTitleVariantId));
            const current=group.find(({item})=>item.source_matches===true||(
                item.source_matches!==false&&typeof item.source_sha256==='string'&&item.source_sha256===article?.source_sha256
            ));
            representatives.set(title,selected||current||group[0]);
        }
        const emitted=new Set();
        const choices=[];
        for(const [id,item] of entries){
            const ready=item?.valid===true&&typeof item.title==='string'&&!!item.title.trim();
            if(!ready){
                // Each invalid record remains independently visible; the localized “Unavailable” label is not a dedupe key.
                choices.push({id,item,ready:false,title:L('不可用','Unavailable')});
                continue;
            }
            const title=item.title.trim();
            if(emitted.has(title))continue;
            emitted.add(title);
            choices.push(representatives.get(title));
        }
        return choices;
    }

    function channelCovers(){
        return writingKind==='spoken'?(state.article?.spoken_cover_variants||[]).filter(c=>c.ratio===spokenCoverRatio):(state.article?.cover_variants||[]);
    }

    function currentCover(){
        const id=writingKind==='spoken'?state.article?.selected_spoken_covers?.[spokenCoverRatio]:state.selectedCoverVariantId;
        const item=channelCovers().find(cover=>cover.id===id);
        if(!item || item.valid!==true || !/^image\//i.test(String(item.mime||''))) return null;
        const url=sameOriginUrl(item.url);
        return url?{...item,url}:null;
    }

    function sameOriginUrl(value){
        try{const url=new URL(String(value||''),location.href);return url.origin===location.origin&&['http:','https:'].includes(url.protocol)?url.href:'';}catch(e){return '';}
    }

    function coverDisplayName(item,index){
        const name=String(item?.name||'').trim();
        const stem=name.replace(/\.[a-z0-9]{2,6}$/i,'');
        const opaque=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}(?:_(?:image|img|cover)_?\d*)?$/i.test(stem)||/^[a-f0-9]{20,}(?:[-_. ]*(?:image|img|cover)\d*)?$/i.test(stem)||/^[a-f0-9-]{32,}$/i.test(stem);
        return !name||opaque?`${L('封面','Cover')} ${index+1}`:name;
    }

    function spokenTitleVersions(field){
        const platform=field.split('/')[1];
        const history=state.article?.spoken_platform_title_history?.[platform]||[];
        const current=savedWritingValue(state.article,field).trim();
        return history.map((entry,i)=>{
            const title=typeof entry==='string'?entry:entry?.title;
            return {label:title,id:String(i+1),number:i+1,created_at:entry?.created_at,
                active:!!title&&title.trim()===current};
        }).filter(entry=>entry.label?.trim()).reverse();
    }

    function versionsFor(kind){
        if(writingKind==='spoken' && kind==='title')return spokenTitleVersions(spokenTitleField);
        if(writingKind==='spoken' && kind==='cover'){
            return channelCovers().map((cover,i)=>({...cover, number:i+1,
                public_media:{...cover,available:cover.valid}, active:cover.id===state.article.selected_spoken_covers?.[spokenCoverRatio],
            })).reverse();
        }
        const stream=state.versionManifest?.streams?.find(item=>item?.kind===kind);
        return Array.isArray(stream?.versions)?stream.versions:[];
    }

    function historyVersionsFor(kind){
        const entries=versionsFor(kind);
        if(kind!=='title')return entries;
        const output=[],indices=new Map();
        entries.forEach(item=>{
            const title=String(item?.label||'').trim();
            if(!title){output.push(item);return;}
            const existingIndex=indices.get(title);
            if(existingIndex===undefined){indices.set(title,output.length);output.push(item);return;}
            if(item?.active===true&&output[existingIndex]?.active!==true)output[existingIndex]=item;
        });
        return output;
    }

    function versionIsActive(kind,item){
        if(kind==='body')return typeof item?.layout_active==='boolean'?item.layout_active:item?.active===true;
        return item?.active===true;
    }

    function activeVersion(kind){return versionsFor(kind).find(item=>versionIsActive(kind,item))||null;}

    function versionNumberLabel(item){
        const number=Number(item?.number);
        return Number.isFinite(number)&&number>0?`V${number}`:L('版本','Version');
    }

    function versionDateLabel(item){
        const value=Number(item?.created_at);
        if(!Number.isFinite(value)||value<=0)return L('既有记录 · 时间未知','Legacy entry · time unknown');
        try{return new Intl.DateTimeFormat(isEnglish()?'en':'zh-TW',{year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(value));}
        catch(e){return L('已保存','Saved');}
    }

    function versionUnavailable(item){
        const value=item?.availability;
        return value===false||value==='unavailable'||value?.available===false||value?.status==='unavailable';
    }

    function versionRestoreUnavailable(kind,item){
        if(kind==='body'){
            return item?.layout_available!==true||!String(item?.preview_theme_id||'').trim();
        }
        if(kind==='cover'){
            const media=item?.public_media;
            return media?.available!==true||!sameOriginUrl(media?.url)||!/^image\//i.test(String(media?.mime||''));
        }
        return versionUnavailable(item);
    }

    function setHistoryPreviewCache(key,value){
        state.layoutPreviewCache.delete(key);
        state.layoutPreviewCache.set(key,value);
        while(state.layoutPreviewCache.size>5)state.layoutPreviewCache.delete(state.layoutPreviewCache.keys().next().value);
    }

    function invalidateHistoryLayoutPreviews(){
        state.layoutPreviewGeneration++;
        state.layoutPreviewQueue=[];
        state.layoutPreviewCache.clear();
        state.layoutPreviewObserver?.disconnect();
        state.layoutPreviewObserver=null;
        state.layoutPreviewResizeObservers.forEach(observer=>observer.disconnect());
        state.layoutPreviewResizeObservers.clear();
    }

    function fitHistoryLayoutFrame(card){
        const frame=card?.querySelector('[data-history-layout-frame]');
        const wrapper=frame?.parentElement;
        if(!frame||!wrapper)return;
        const width=wrapper.clientWidth||wrapper.getBoundingClientRect().width;
        const height=wrapper.clientHeight||wrapper.getBoundingClientRect().height;
        if(width<1||height<1)return;
        const virtualWidth=360;
        const scale=Math.min(1,width/virtualWidth);
        frame.style.width=`${virtualWidth}px`;
        frame.style.height=`${Math.max(1,height/scale)}px`;
        frame.style.transform=`scale(${scale})`;
        frame.style.transformOrigin='top left';
    }

    function renderLayoutPreview(card,cached){
        if(!card?.isConnected)return;
        const frame=card.querySelector('[data-history-layout-frame]');
        const placeholder=card.querySelector('[data-history-layout-excerpt]');
        const failure=card.querySelector('[data-history-layout-failure]');
        if(!frame||!cached?.document)return;
        fitHistoryLayoutFrame(card);
        if(typeof ResizeObserver!=='undefined'&&!state.layoutPreviewResizeObservers.has(card)){
            const observer=new ResizeObserver(()=>fitHistoryLayoutFrame(card));
            observer.observe(frame.parentElement);
            state.layoutPreviewResizeObservers.set(card,observer);
        }
        frame.onload=()=>{
            try{
                const documentBody=frame.contentDocument?.body;
                if(!documentBody||(!documentBody.textContent.trim()&&!documentBody.querySelector('img,svg,table,hr'))){
                    throw new Error('empty history preview');
                }
                card.dataset.previewState='ready';
                if(placeholder)placeholder.hidden=true;
                if(failure)failure.hidden=true;
            }catch(error){
                frame.hidden=true;
                card.dataset.previewState='error';
                if(failure){failure.hidden=false;failure.textContent=L('缩略预览暂不可用，点击此卡片仍可恢复该版本。','Thumbnail unavailable. Click this card to restore the saved version.');}
            }
        };
        frame.srcdoc=cached.document;
        frame.hidden=false;
    }

    function pumpLayoutPreviewQueue(){
        while(state.layoutPreviewInFlight<2&&state.layoutPreviewQueue.length){
            const job=state.layoutPreviewQueue.shift();
            if(!job.card?.isConnected||job.generation!==state.layoutPreviewGeneration||job.revision!==state.revision||!isLayoutHistoryView())continue;
            state.layoutPreviewInFlight++;
            (async()=>{
                const data=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/body/${encodeURIComponent(job.id)}`);
                if(data?.project_id!==articleId||data?.kind!=='body'||String(data?.id)!==job.id||Number(data?.current_revision)!==job.revision||!data?.snapshot||typeof data.snapshot!=='object'){
                    throw new Error('invalid history preview response');
                }
                const layout=(Array.isArray(data.snapshot.layouts)?data.snapshot.layouts:[]).find(item=>String(item?.theme_id||'')===job.themeId);
                if(layout?.available!==true||typeof layout.body_html!=='string'||!layout.body_html.trim())throw new Error('history layout unavailable');
                const safeHtml=validateArticleHtml(layout.body_html);
                return {document:previewDocument(safeHtml,{thumbnail:true})};
            })().then(cached=>{
                if(job.generation!==state.layoutPreviewGeneration||job.revision!==state.revision)return;
                setHistoryPreviewCache(job.key,cached);
                if(job.card.isConnected)renderLayoutPreview(job.card,cached);
            }).catch(error=>{
                if(job.generation!==state.layoutPreviewGeneration||job.revision!==state.revision||!job.card.isConnected)return;
                job.card.dataset.previewState='error';
                const failure=job.card.querySelector('[data-history-layout-failure]');
                if(failure){failure.hidden=false;failure.textContent=L('缩略预览读取失败；点击此卡片可直接恢复，或刷新文章后重试。','Could not load the preview. Click the card to restore, or reload the article and try again.');}
            }).finally(()=>{
                state.layoutPreviewInFlight=Math.max(0,state.layoutPreviewInFlight-1);
                pumpLayoutPreviewQueue();
            });
        }
    }

    function scheduleLayoutPreview(card){
        if(!card||!isLayoutHistoryView()||card.dataset.previewState==='loading'||card.dataset.previewState==='ready')return;
        const id=String(card.dataset.layoutPreviewVersion||'');
        const themeId=String(card.dataset.layoutPreviewTheme||'');
        if(!id||!themeId)return;
        const revision=Number(state.versionManifest?.revision);
        if(!Number.isFinite(revision)||revision!==Number(state.revision))return;
        const key=`${revision}:${id}:${themeId}`;
        const cached=state.layoutPreviewCache.get(key);
        if(cached){renderLayoutPreview(card,cached);return;}
        if(state.layoutPreviewQueue.some(job=>job.key===key)||card.dataset.previewState==='queued')return;
        card.dataset.previewState='queued';
        state.layoutPreviewQueue.push({card,id,themeId,key,revision,generation:state.layoutPreviewGeneration});
        pumpLayoutPreviewQueue();
    }

    function observeLayoutPreviews(root){
        state.layoutPreviewObserver?.disconnect();
        state.layoutPreviewObserver=null;
        for(const [card,observer] of state.layoutPreviewResizeObservers){
            if(!card.isConnected){observer.disconnect();state.layoutPreviewResizeObservers.delete(card);}
        }
        if(!isLayoutHistoryView()||!$('#articleBodyHistoryDetails')?.open||!root)return;
        if(typeof IntersectionObserver==='undefined'){
            root.querySelectorAll('[data-layout-preview-version]').forEach(scheduleLayoutPreview);
            return;
        }
        state.layoutPreviewObserver=new IntersectionObserver(entries=>{
            entries.forEach(entry=>{
                if(!entry.isIntersecting)return;
                state.layoutPreviewObserver?.unobserve(entry.target);
                scheduleLayoutPreview(entry.target);
            });
        },{root,rootMargin:'80px 0px',threshold:0.01});
        root.querySelectorAll('[data-layout-preview-version]').forEach(card=>{
            const cached=state.layoutPreviewCache.get(`${state.revision}:${card.dataset.layoutPreviewVersion}:${card.dataset.layoutPreviewTheme}`);
            if(cached)renderLayoutPreview(card,cached);
            else state.layoutPreviewObserver.observe(card);
        });
    }

    function versionHistoryRow(kind,item){
        const id=String(item?.id||'');
        const number=versionNumberLabel(item);
        const rawLabel=String(item?.label||'').trim();
        const label=kind==='title'?rawLabel:'';
        const active=versionIsActive(kind,item);
        const unavailable=versionRestoreUnavailable(kind,item);
        const details=[number,versionDateLabel(item)];
        if(label&&label!==number)details.unshift(label);
        let heading=details.join(' · '),preview='';
        if(kind==='body'){
            const themeId=String(item?.preview_theme_id||'');
            const excerpt=String(item?.layout_excerpt||'');
            heading=`${themeLabel(themeId)} · ${number} · ${versionDateLabel(item)}`;
            preview=`<div class="article-history-layout-preview" data-layout-preview-version="${escapeHtml(id)}" data-layout-preview-theme="${escapeHtml(themeId)}" data-preview-state="idle" aria-hidden="true"><p data-history-layout-excerpt>${escapeHtml(excerpt||L('正在载入排版预览…','Loading layout preview…'))}</p><iframe data-history-layout-frame title="" tabindex="-1" aria-hidden="true" inert sandbox="allow-same-origin" loading="lazy" hidden></iframe><small data-history-layout-failure hidden></small></div>`;
        }
        const media=item?.public_media;
        if(kind==='cover'&&media?.available===true&&sameOriginUrl(media.url)&&/^image\//i.test(String(media.mime||''))){
            preview=`<img class="article-history-cover-thumb" src="${escapeHtml(sameOriginUrl(media.url))}" alt="" aria-hidden="true" loading="lazy" draggable="false">`;
        }
        const currentLabel=active?L('当前版本','Current version'):'';
        const visibleLabel=kind==='title'&&label?label:heading;
        const compareSelection=kind==='body'&&state.bodyView==='compare';
        const actionVerb=kind==='body'?(compareSelection?L(`载入到${state.compareTarget==='left'?'左栏':'右栏'}`,`Load into ${state.compareTarget} pane`):L('恢复此排版','Restore this layout')):kind==='title'?L('恢复此标题','Restore this title'):L('采用此封面','Use this cover');
        const ariaLabel=compareSelection?`${actionVerb} · ${visibleLabel}`:active?`${L('当前版本','Current version')} · ${visibleLabel}`:`${actionVerb} · ${visibleLabel}`;
        const unavailableText=unavailable?`<small class="article-version-unavailable">${escapeHtml(L('内容暂不可用','Content unavailable'))}</small>`:'';
        const pressed=active?'true':'false';
        const disabled=unavailable||state.versionRestoreBusy||(!compareSelection&&(active||state.pendingSaves>0));
        const button=`<button class="article-version-card-action" type="button" data-restore-kind="${escapeHtml(kind)}" data-version-id="${escapeHtml(id)}" aria-label="${escapeHtml(ariaLabel)}" aria-pressed="${pressed}" ${active?'aria-current="true"':''} ${state.versionRestoreBusy?'aria-busy="true"':''} ${disabled?'disabled':''}></button>`;
        const titleMeta=kind==='title'?`<small class="article-version-title-meta">${escapeHtml(`${number} · ${versionDateLabel(item)}`)}</small>`:'';
        return `<article class="article-version-row article-version-card" data-version-kind="${escapeHtml(kind)}" data-version-id="${escapeHtml(id)}" data-active="${active?'true':'false'}"><div class="article-version-row-copy"><strong>${escapeHtml(visibleLabel)}</strong>${titleMeta}${currentLabel?`<small class="article-version-current-mark">${escapeHtml(currentLabel)}</small>`:''}${unavailableText}</div>${preview}${button}</article>`;
    }

    function syncVersionRestoreButtons(){
        document.querySelectorAll('button[data-restore-kind][data-version-id]').forEach(button=>{
            const kind=button.dataset.restoreKind;
            if(state.versionLoadState!=='ready'){
                button.disabled=true;
                return;
            }
            const item=versionsFor(kind).find(entry=>String(entry.id)===String(button.dataset.versionId));
            const unavailable=versionRestoreUnavailable(kind,item);
            const active=versionIsActive(kind,item);
            const compareSelection=kind==='body'&&state.bodyView==='compare';
            button.disabled=state.versionRestoreBusy||unavailable||(!compareSelection&&(state.pendingSaves>0||active));
            button.setAttribute('aria-pressed',active?'true':'false');
            if(compareSelection){
                const label=`${versionNumberLabel(item)} · ${themeLabel(item?.preview_theme_id||'')}`;
                button.setAttribute('aria-label',`${L(`载入到${state.compareTarget==='left'?'左栏':'右栏'}`,`Load into ${state.compareTarget} pane`)} · ${label}`);
            }
            if(active)button.setAttribute('aria-current','true');else button.removeAttribute('aria-current');
            if(state.versionRestoreBusy)button.setAttribute('aria-busy','true');else button.removeAttribute('aria-busy');
        });
    }

    function renderVersionLists(){
        const titleCurrent=$('#articleTitleVersionCurrent');
        const titleMeta=$('#articleTitleVersionCurrentMeta');
        const coverMeta=$('#articleCoverVersionCurrentMeta');
        const bodyCurrent=$('#articleBodyVersionCurrent');
        const titleHistory=$('#articleTitleHistory');
        const coverHistory=$('#articleCoverHistory');
        const bodyHistory=$('#articleBodyHistory');
        const titleCount=$('#articleTitleHistoryCount');
        const coverCount=$('#articleCoverHistoryCount');
        const bodyCount=$('#articleBodyHistoryCount');
        const streamsReady=state.versionLoadState==='ready';
        const loadingText=L('正在读取版本…','Loading versions…');
        const failureText=L('版本读取失败。','Could not load versions.');
        const titleActive=activeVersion('title');
        const coverActive=activeVersion('cover');
        const bodyActive=activeVersion('body');
        const titleLabel=document.querySelector(`[data-writing-field="${spokenTitleField}"]`)?.labels?.[0]?.textContent;
        $('#articleTitleVersionsHeading').textContent=writingKind==='spoken'&&titleLabel
            ? L(titleLabel+'标题',titleLabel+' title') : L('标题','Title');
        if(titleCurrent)titleCurrent.textContent=(writingKind==='spoken'?savedWritingValue(state.article,spokenTitleField):currentTitle())||L('暂无标题','No title');
        if(titleMeta)titleMeta.textContent=titleActive?`${L('当前','Current')} · ${versionNumberLabel(titleActive)}`:L('当前标题','Current title');
        if(coverMeta)coverMeta.textContent=coverActive?`${L('当前','Current')} · ${versionNumberLabel(coverActive)}`:L('当前封面','Current cover');
        if(bodyCurrent)bodyCurrent.textContent=bodyActive?`${versionNumberLabel(bodyActive)} · ${L('正文排版','Body layout')}`:L('当前正文','Current body');
        const setCount=(node,items)=>{if(node)node.textContent=streamsReady&&items.length?String(items.length):'';};
        const renderList=(node,kind)=>{
            if(!node)return;
            const context=[articleId,kind,kind==='body'?'shared':writingKind,kind==='title'&&writingKind==='spoken'?spokenTitleField:'',kind==='cover'&&writingKind==='spoken'?spokenCoverRatio:''].join('/');
            const sameList=node.dataset.historyContext===context;
            node.dataset.historyContext=context;
            node.setAttribute('aria-busy',String(state.versionLoadState==='loading'));
            if(state.versionLoadState==='loading'||state.versionLoadState==='idle'){
                if(sameList && node.querySelector('button[data-version-id]'))return;
                node.innerHTML=`<p class="article-version-empty">${escapeHtml(loadingText)}</p>`;return;
            }
            if(state.versionLoadState==='error'){
                node.innerHTML=`<div class="article-version-empty">${escapeHtml(failureText)} <button class="article-inline-retry" type="button" data-retry-versions>${escapeHtml(L('重试','Retry'))}</button></div>`;return;
            }
            const entries=historyVersionsFor(kind);
            if(!entries.length){node.innerHTML=`<p class="article-version-empty">${escapeHtml(L('暂无保存的版本。','No saved versions yet.'))}</p>`;return;}
            node.innerHTML=entries.map(item=>versionHistoryRow(kind,item)).join('');
        };
        const titleItems=historyVersionsFor('title'),coverItems=versionsFor('cover'),bodyItems=versionsFor('body');
        setCount(titleCount,titleItems);setCount(coverCount,coverItems);setCount(bodyCount,bodyItems);
        renderList(titleHistory,'title');
        renderList(coverHistory,'cover');
        renderList(bodyHistory,'body');
        observeLayoutPreviews(bodyHistory);
        syncVersionRestoreButtons();
        const titleHeading=$('#articleTitleHistoryHeading');
        if(titleHeading)titleHeading.textContent=L('标题历史','Title history');
        const bodyHeading=$('#articleBodyHistoryHeading');
        if(bodyHeading)bodyHeading.textContent=L('正文历史','Body history');
        const coverHeading=$('#articleCoverSectionHeading');
        if(coverHeading)coverHeading.textContent=L('封面历史','Cover history');
    }

    async function loadVersionManifest(){
        if(!articleId||!state.article)return false;
        const sequence=++state.versionLoadSequence;
        const expectedRevision=state.revision;
        state.versionLoadState='loading';
        renderVersionLists();
        try{
            const data=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions`);
            if(sequence!==state.versionLoadSequence)return false;
            if(data?.project_id!==articleId||!Array.isArray(data?.streams))throw new Error('invalid version manifest');
            if(Number(data.revision)!==Number(state.revision)||Number(data.revision)!==Number(expectedRevision)){
                state.versionLoadState='error';
                renderVersionLists();
                return false;
            }
            const allowed=['title','cover','body'];
            if(data.streams.length!==allowed.length||data.streams.some((stream,index)=>stream?.kind!==allowed[index])||
                data.streams.some(stream=>!Array.isArray(stream?.versions)))throw new Error('invalid version stream');
            state.versionManifest=data;
            state.versionLoadState='ready';
            renderVersionLists();
            if(state.bodyView==='compare'){
                reconcileInitializedComparePanes(data);
            }
            return true;
        }catch(error){
            if(sequence!==state.versionLoadSequence)return false;
            state.versionLoadState='error';
            renderVersionLists();
            return false;
        }
    }

    function reconcileInitializedComparePanes(manifest){
        if(state.bodyView!=='compare'||state.versionLoadState!=='ready'||state.versionManifest!==manifest
            ||Number(manifest?.revision)!==Number(state.revision))return;
        for(const lane of ['left','right']){
            const pane=state.comparePanes[lane],entry=pane?.entry;
            if(!entry)continue;
            if(pane.reconciledManifest===manifest&&pane.reconciledEntryKey===entry.key)continue;
            pane.reconciledManifest=manifest;
            pane.reconciledEntryKey=entry.key;
            void reconcileCompareEntryWithManifest(lane,manifest);
        }
    }

    async function reconcileCompareEntryWithManifest(lane,manifest){
        const pane=state.comparePanes[lane],entry=pane?.entry;
        if(!entry||state.bodyView!=='compare'||state.versionManifest!==manifest)return;
        const refreshSequence=++pane.refreshSequence;
        let identity=null,version=null;
        if(entry.id&&!entry.compareCurrent){
            version=versionsFor('body').find(item=>String(item?.id||'')===String(entry.id));
            if(version&&String(version.theme_id||'')===String(entry.themeId||'')){
                identity={id:String(entry.id),number:version.number??entry.number,themeId:String(entry.themeId),
                    htmlHash:String(version.html_sha256||'').toLowerCase(),contentRevision:Number(version.content_revision||0)};
            }
        }
        if(!identity){
            const active=manifest.active_body_version;
            if(!active||String(active.theme_id||'')!==String(entry.themeId||''))return;
            identity={id:String(active.id||''),number:active.number,themeId:String(active.theme_id||''),
                htmlHash:String(active.html_sha256||'').toLowerCase(),contentRevision:Number(active.content_revision||0)};
            version=versionsFor('body').find(item=>String(item?.id||'')===identity.id);
        }
        if(!identity.id||!/^([a-f0-9]{64})$/.test(identity.htmlHash)||!version)return;
        const key=compareEditStorageKey(identity);
        const draft=await readCompareEditDraft(key);
        if(refreshSequence!==pane.refreshSequence||state.versionManifest!==manifest||pane.entry!==entry)return;
        const sameContent=entry.htmlHash===identity.htmlHash
            &&(!Number.isFinite(Number(entry.contentRevision))||Number(entry.contentRevision)===identity.contentRevision);
        if(sameContent){
            if(!entry.id){entry.id=identity.id;entry.number=identity.number;entry.contentRevision=identity.contentRevision;}
            if(draft?.pending_payload&&!draft.conflicted){
                setCompareEditStatus(lane,L('有一笔未确认保存；可用同一操作恢复。','A save is unconfirmed; retry it with the same operation ID.'),'pending',true);
            }else if(draft?.conflicted){
                setCompareEditStatus(lane,L('版本冲突；本地草稿已保留。','Version conflict; local draft preserved.'),'error',false,['server','draft','apply']);
            }else if(draft&&String(draft.draft_html||'')!==String(entry.html||'')){
                setCompareEditStatus(lane,L('有未保存的本地草稿；可恢复后继续。','An unsaved local draft is available to restore.'),'error',false,['draft','apply']);
            }
            return;
        }
        if(state.compareEditSessions.has(lane)||draft){
            if(draft&&!draft.pending_payload){
                draft.conflicted=true;draft.server_html_sha256=identity.htmlHash;draft.server_revision=manifest.revision;
                await writeCompareEditDraft(key,draft);
            }
            setCompareEditStatus(lane,L('服务器正文已有更新；本地草稿保留，可查看服务器版或恢复草稿。','The server body changed. Your local draft is preserved; view the server version or restore your draft.'),'error',!!draft?.pending_payload,['server','draft','apply']);
            return;
        }
        try{
            const detail=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/body/${encodeURIComponent(identity.id)}`);
            if(refreshSequence!==pane.refreshSequence||state.versionManifest!==manifest||pane.entry!==entry)return;
            if(Number(detail?.current_revision)!==Number(manifest.revision)||Number(detail.current_revision)!==Number(state.revision))return;
            const layout=(Array.isArray(detail.snapshot?.layouts)?detail.snapshot.layouts:[]).find(item=>String(item?.theme_id||'')===identity.themeId);
            if(layout?.available!==true||typeof layout.body_html!=='string'||String(layout.html_sha256||'').toLowerCase()!==identity.htmlHash
                ||Number(layout.content_revision||0)!==identity.contentRevision)return;
            const digest=await sha256Hex(layout.body_html);
            if(digest!==identity.htmlHash||refreshSequence!==pane.refreshSequence||pane.entry!==entry
                ||state.versionManifest!==manifest||Number(state.revision)!==Number(detail.current_revision))return;
            const safeHtml=validateArticleHtml(layout.body_html);
            entry.id=identity.id;entry.number=identity.number;entry.themeId=identity.themeId;
            entry.html=safeHtml;entry.htmlHash=digest;entry.contentRevision=identity.contentRevision;
            const binding=state.compareScrollBindings[lane],root=binding?.document?.getElementById('articlePreviewContent');
            if(root&&compareScrollBindingIsCurrent(lane,binding)){
                const scrollTop=binding.scroller.scrollTop;
                root.innerHTML=safeHtml;binding.scroller.scrollTop=scrollTop;noteCompareScrollLayout(lane,binding);
            }
            renderComparePane(lane);
        }catch(error){}
    }

    async function readVersionDetail(kind,id){
        const key=`${kind}:${id}`;
        if(state.versionDetails.has(key)){
            const cached=state.versionDetails.get(key);
            if(Number(cached?.current_revision)===Number(state.revision))return cached;
            state.versionDetails.delete(key);
        }
        const readRevision=Number(state.revision);
        const data=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`);
        if(data?.project_id!==articleId||data?.kind!==kind||String(data?.id)!==String(id)||!data?.snapshot||typeof data.snapshot!=='object'){
            throw new Error(L('版本详情无法读取。','Version details could not be loaded.'));
        }
        if(Number(state.revision)!==readRevision||!Number.isFinite(Number(data.current_revision))
            ||Number(data.current_revision)!==readRevision){
            const error=new Error(L('文章版本已更新，正在读取当前状态。','The article changed while loading this version. Reloading current state.'));
            error.code='article-version-stale';
            throw error;
        }
        state.versionDetails.set(key,data);
        return data;
    }

    function makeCurrentCompareEntry(){
        const selected=selectedVariant();
        if(!selected?.current||!selected.previewable||!state.selectedThemeId)return null;
        const html=String(selected.variant.body_html||'');
        const hash=String(selected.variant.html_sha256||'');
        return {id:'',number:null,compareCurrent:true,themeId:state.selectedThemeId,html,htmlHash:hash,key:`current:${state.selectedThemeId}:${hash||html}`};
    }

    function ensureCompareInitialized(){
        if(state.compareInitialized)return;
        state.compareInitialized=true;
        state.comparePanes.left.entry=makeCurrentCompareEntry();
    }

    function renderComparePane(lane){
        const pane=state.comparePanes[lane];
        const root=$(`[data-compare-lane="${lane}"]`);
        const frame=$(`#articleCompare${lane==='left'?'Left':'Right'}Frame`);
        const empty=$(`[data-compare-empty="${lane}"]`);
        const status=$(`[data-compare-status="${lane}"]`);
        const label=root?.querySelector('[data-compare-version-label]');
        if(!pane||!root||!frame||!empty||!status)return;
        const entry=pane.entry;
        if(label)label.textContent=entry
            ?(entry.number?`${versionNumberLabel({number:entry.number})} · ${themeLabel(entry.themeId)}`:`${L('当前排版','Current layout')} · ${themeLabel(entry.themeId)}`)
            :lane==='right'?L('选择一个历史正文','Choose a saved body version'):L('当前排版不可用','Current layout unavailable');
        root.classList.toggle('is-target',state.compareTarget===lane);
        root.querySelector('[data-compare-select]')?.setAttribute('aria-pressed',state.compareTarget===lane?'true':'false');
        root.setAttribute('aria-label',lane==='left'?L('左栏正文对比','Left comparison pane'):L('右栏正文对比','Right comparison pane'));
        const showEmpty=!entry&&!pane.pending;
        empty.hidden=!showEmpty;
        if(showEmpty)empty.textContent=lane==='right'
            ?L('选中右栏，点“查看正文历史”，再选一个版本。','Select the right pane, then choose a version under Browse versions.')
            :L('当前没有可读取的正文排版。','The current saved layout is unavailable.');
        if(entry){
            frame.hidden=false;
            if(frame.dataset.compareKey!==entry.key){
                const activeEdit=state.compareEditSessions.get(lane);
                if(activeEdit){
                    void finishCompareEdit(lane).then(saved=>{
                        if(!saved)pane.entry=activeEdit.entry;
                        renderComparePane(lane);
                    });
                    return;
                }
                const previousBinding=state.compareScrollBindings[lane];
                if(previousBinding&&compareScrollBindingIsCurrent(lane,previousBinding)){
                    const previousGeometry=compareScrollGeometry(previousBinding);
                    state.compareScrollSavedProgress[lane]=previousGeometry.max>0?previousGeometry.top/previousGeometry.max:0;
                }
                cancelCompareScrollSync();
                clearCompareScrollBinding(lane);
                state.compareScrollPendingLane=lane;
                frame.dataset.compareKey=entry.key;
                frame.dataset.compareLoadedKey='';
                frame.title=lane==='left'?L('左栏正文对比预览','Left article comparison preview'):L('右栏正文对比预览','Right article comparison preview');
                try{frame.srcdoc=previewDocument(entry.html);}catch(error){
                    pane.error=L('此排版无法安全预览。','This layout cannot be previewed safely.');
                    frame.hidden=true;
                }
            }
        }else{
            frame.hidden=true;
            if(!pane.pending){
                const activeEdit=state.compareEditSessions.get(lane);
                if(activeEdit){
                    void finishCompareEdit(lane).then(saved=>{
                        if(!saved)pane.entry=activeEdit.entry;
                        renderComparePane(lane);
                    });
                    frame.hidden=false;
                    return;
                }
                cancelCompareScrollSync();
                clearCompareScrollBinding(lane);
                if(state.compareScrollPendingLane===lane)state.compareScrollPendingLane='';
                frame.removeAttribute('srcdoc');frame.dataset.compareKey='';frame.dataset.compareLoadedKey='';
            }
        }
        status.hidden=!pane.pending&&!pane.error;
        status.dataset.state=pane.error?'error':pane.pending?'pending':'';
        status.textContent=pane.error||(pane.pending?L('正在读取历史排版…','Loading saved layout…'):'');
        root.querySelector(`[data-compare-content="${lane}"]`)?.setAttribute('aria-busy',pane.pending?'true':'false');
        renderCompareScrollControl();
    }

    function comparePaneFrame(lane){
        return $(`#articleCompare${lane==='left'?'Left':'Right'}Frame`);
    }

    function comparePaneIsLoaded(lane){
        const pane=state.comparePanes[lane];
        const frame=comparePaneFrame(lane);
        if(!pane?.entry||pane.pending||pane.error||!frame||frame.hidden)return false;
        if(frame.dataset.compareKey!==pane.entry.key||frame.dataset.compareLoadedKey!==pane.entry.key)return false;
        try{return !!frame.contentDocument?.getElementById('articlePreviewContent')&&!!frame.contentDocument.scrollingElement;}
        catch(error){return false;}
    }

    function comparePanesAreLoaded(){return comparePaneIsLoaded('left')&&comparePaneIsLoaded('right');}

    function renderCompareScrollControl(){
        const button=$('#articleCompareScrollToggle');
        if(!button)return;
        const label=$('#articleCompareScrollToggleLabel');
        const hint=$('#articleCompareScrollHint');
        const linked=state.compareScrollLinked;
        const ready=comparePanesAreLoaded();
        const action=linked?L('关闭左右滚动联动','Stop linking pane scroll'):L('开启左右滚动联动','Link pane scrolling');
        button.disabled=!ready&&!linked;
        button.setAttribute('aria-pressed',linked?'true':'false');
        button.setAttribute('aria-label',action);
        button.title=ready?action:L('两栏都成功加载正文后可开启联动','Available after both panes load valid article layouts');
        if(label)label.textContent=linked?L('关闭联动','Unlink'):L('开启联动','Link');
        if(hint)hint.textContent=L('左右两栏都成功加载有效正文后，可开启按滚动进度联动。对比以外暂停同步。','Enable after both panes load valid article layouts. Sync pauses outside comparison view.');
        $('.article-compare-link-slot')?.setAttribute('aria-label',L('滚动联动控制','Scroll linking control'));
    }

    function cancelCompareScrollSync(){
        if(state.compareScrollSyncRaf)window.cancelAnimationFrame(state.compareScrollSyncRaf);
        state.compareScrollSyncRaf=0;
        state.compareScrollScheduledLane='';
    }

    function clearCompareScrollBinding(lane){
        const binding=state.compareScrollBindings[lane];
        if(!binding)return;
        binding.window?.removeEventListener('scroll',binding.onScroll);
        binding.document?.removeEventListener('wheel',binding.onIntent,true);
        binding.document?.removeEventListener('touchstart',binding.onIntent,true);
        binding.document?.removeEventListener('pointerdown',binding.onIntent,true);
        binding.document?.removeEventListener('mousedown',binding.onIntent,true);
        binding.document?.removeEventListener('keydown',binding.onKeydown,true);
        binding.document?.removeEventListener('load',binding.onResourceLoad,true);
        binding.document?.removeEventListener('pointerdown',binding.onSelect);
        binding.document?.removeEventListener('focusin',binding.onSelect);
        binding.document?.removeEventListener('click',binding.onClick,true);
        binding.document?.removeEventListener('dblclick',binding.onDoubleClick);
        binding.document?.removeEventListener('input',binding.onInput);
        binding.document?.removeEventListener('compositionstart',binding.onCompositionStart);
        binding.document?.removeEventListener('compositionend',binding.onCompositionEnd);
        binding.document?.removeEventListener('focusout',binding.onFocusOut);
        binding.document?.removeEventListener('beforeinput',binding.onBeforeInput);
        binding.document?.removeEventListener('paste',binding.onPaste,true);
        binding.document?.removeEventListener('drop',binding.onDrop,true);
        binding.window?.removeEventListener('blur',binding.onWindowBlur);
        binding.document?.fonts?.removeEventListener?.('loadingdone',binding.onLayout);
        binding.resizeObserver?.disconnect();
        binding.window?.cancelAnimationFrame?.(binding.layoutRaf);
        if(state.compareScrollBindings[lane]===binding)state.compareScrollBindings[lane]=null;
    }

    function compareScrollBindingIsCurrent(lane,binding){
        if(!binding||state.compareScrollBindings[lane]!==binding)return false;
        const pane=state.comparePanes[lane];
        return !!pane?.entry&&pane.entry.key===binding.key&&binding.frame?.contentDocument===binding.document
            &&binding.frame.dataset.compareKey===binding.key&&binding.frame.dataset.compareLoadedKey===binding.key;
    }

    function compareScrollGeometry(binding){
        const scroller=binding?.scroller;
        if(!scroller)return {top:0,max:0};
        const clientHeight=Number(scroller.clientHeight||binding.window?.innerHeight||0);
        const max=Math.max(0,Number(scroller.scrollHeight||0)-clientHeight);
        const top=Math.max(0,Math.min(max,Number(scroller.scrollTop||0)));
        return {top,max};
    }

    function scheduleCompareScrollSync(lane){
        if(!['left','right'].includes(lane)||!state.compareScrollLinked||state.bodyView!=='compare'||!comparePanesAreLoaded())return;
        state.compareScrollScheduledLane=lane;
        if(state.compareScrollSyncRaf)return;
        state.compareScrollSyncRaf=window.requestAnimationFrame(()=>{
            state.compareScrollSyncRaf=0;
            const sourceLane=state.compareScrollScheduledLane;
            state.compareScrollScheduledLane='';
            if(!sourceLane||!state.compareScrollLinked||state.bodyView!=='compare'||!comparePanesAreLoaded())return;
            const source=state.compareScrollBindings[sourceLane];
            const targetLane=sourceLane==='left'?'right':'left';
            const target=state.compareScrollBindings[targetLane];
            if(!source||!target||!compareScrollBindingIsCurrent(sourceLane,source)||!compareScrollBindingIsCurrent(targetLane,target))return;
            const sourceGeometry=compareScrollGeometry(source);
            const targetGeometry=compareScrollGeometry(target);
            const progress=sourceGeometry.max>0?sourceGeometry.top/sourceGeometry.max:0;
            const targetTop=Math.round(progress*targetGeometry.max);
            if(Math.abs(targetGeometry.top-targetTop)<=1){target.expectedScrollTop=null;return;}
            target.expectedScrollTop=targetTop;
            target.expectedIntentSequence=target.userIntentSequence;
            target.scroller.scrollTop=targetTop;
        });
    }

    function noteCompareScrollLayout(lane,binding){
        if(!compareScrollBindingIsCurrent(lane,binding))return;
        binding.layoutChangedUntil=performance.now()+120;
        if(state.compareScrollLinked&&state.bodyView==='compare'){
            const sourceLane=state.compareScrollAnchorLane||state.compareScrollLastLane||state.compareScrollPendingLane||state.compareTarget;
            scheduleCompareScrollSync(sourceLane);
        }
    }

    function bindCompareScrollDocument(lane,frame,key){
        const doc=frame?.contentDocument;
        const win=frame?.contentWindow;
        const scroller=doc?.scrollingElement;
        if(!doc||!win||!scroller||!doc.getElementById('articlePreviewContent'))return null;
        const existing=state.compareScrollBindings[lane];
        if(existing?.document===doc&&existing.key===key){
            frame.dataset.compareLoadedKey=key;
            renderCompareScrollControl();
            return existing;
        }
        cancelCompareScrollSync();
        clearCompareScrollBinding(lane);
        const binding={lane,frame,key,document:doc,window:win,scroller,expectedScrollTop:null,expectedIntentSequence:0,userIntentSequence:0,layoutChangedUntil:0,resizeObserver:null,layoutRaf:0};
        binding.onIntent=()=>{binding.userIntentSequence+=1;};
        binding.onKeydown=event=>{
            const session=state.compareEditSessions.get(lane);
            if(session&&session.leaf.contains(event.target)){
                if(event.key==='Escape'){event.preventDefault();session.leaf.blur();return;}
                if((event.metaKey||event.ctrlKey)&&['b','i','u'].includes(String(event.key).toLowerCase()))event.preventDefault();
            }
            if(['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '].includes(event.key))binding.onIntent();
        };
        binding.onResourceLoad=event=>{if(event.target?.tagName==='IMG')noteCompareScrollLayout(lane,binding);};
        binding.onLayout=()=>noteCompareScrollLayout(lane,binding);
        binding.onScroll=()=>{
            if(!compareScrollBindingIsCurrent(lane,binding))return;
            const position=compareScrollGeometry(binding).top;
            const now=performance.now();
            const hasFreshUserIntent=binding.userIntentSequence>binding.expectedIntentSequence;
            if(hasFreshUserIntent){
                binding.expectedScrollTop=null;
                binding.expectedIntentSequence=binding.userIntentSequence;
            }else if(binding.expectedScrollTop!==null&&Math.abs(position-binding.expectedScrollTop)<=2){
                binding.expectedScrollTop=null;
                return;
            }else{
                binding.expectedScrollTop=null;
                if(binding.layoutChangedUntil>=now){
                    const sourceLane=state.compareScrollAnchorLane||state.compareScrollLastLane||state.compareScrollPendingLane||state.compareTarget;
                    scheduleCompareScrollSync(sourceLane);
                    return;
                }
            }
            state.compareScrollLastLane=lane;
            state.compareScrollAnchorLane=lane;
            if(state.compareScrollLinked&&state.bodyView==='compare')scheduleCompareScrollSync(lane);
        };
        state.compareScrollBindings[lane]=binding;
        frame.dataset.compareLoadedKey=key;
        win.addEventListener('scroll',binding.onScroll,{passive:true});
        doc.addEventListener('wheel',binding.onIntent,{passive:true,capture:true});
        doc.addEventListener('touchstart',binding.onIntent,{passive:true,capture:true});
        doc.addEventListener('pointerdown',binding.onIntent,{passive:true,capture:true});
        doc.addEventListener('mousedown',binding.onIntent,{passive:true,capture:true});
        doc.addEventListener('keydown',binding.onKeydown,true);
        doc.addEventListener('load',binding.onResourceLoad,true);
        doc.fonts?.addEventListener?.('loadingdone',binding.onLayout);
        if(typeof win.ResizeObserver==='function'){
            binding.resizeObserver=new win.ResizeObserver(()=>noteCompareScrollLayout(lane,binding));
            const content=doc.getElementById('articlePreviewContent');
            [content,doc.documentElement,doc.body].filter(Boolean).forEach(node=>binding.resizeObserver.observe(node));
        }
        if(doc.fonts?.ready?.then)doc.fonts.ready.then(binding.onLayout).catch(()=>{});
        binding.onSelect=()=>selectCompareTarget(lane);
        doc.addEventListener('pointerdown',binding.onSelect,{passive:true});
        doc.addEventListener('focusin',binding.onSelect);
        binding.onDoubleClick=event=>{
            const leaf=event.target?.closest?.('span[leaf]');
            const content=doc.getElementById('articlePreviewContent');
            if(leaf&&content?.contains(leaf))void beginCompareLeafEdit(lane,leaf);
        };
        binding.onInput=event=>{
            const session=state.compareEditSessions.get(lane);
            if(!session||!session.leaf.contains(event.target))return;
            session.dirty=true;
            let persist=Promise.resolve(false);
            try{
                const html=cleanCompareEditHtml(session.root);
                const prior=peekCompareEditDraft(session.key)||{project_id:articleId,version_id:session.identity.id,theme_id:session.identity.themeId,
                    base_html_sha256:session.baseHash,base_revision:state.revision};
                prior.draft_html=html;prior.updated_at=Date.now();persist=writeCompareEditDraft(session.key,prior);
            }catch(error){persist=Promise.resolve(false);}
            setCompareEditStatus(lane,L('编辑中；离开文字后自动保存。','Editing; changes save when you leave the text.'),'editing');
            void persist.then(saved=>{
                if(!saved&&state.compareEditSessions.get(lane)===session)setCompareEditStatus(lane,L('恢复草稿暂不可写入；文字仍留在当前页面。','The recovery draft could not be stored; text remains in this page.'),'error');
            });
        };
        binding.onCompositionStart=event=>{
            const session=state.compareEditSessions.get(lane);
            if(session&&session.leaf.contains(event.target))session.composing=true;
        };
        binding.onCompositionEnd=event=>{
            const session=state.compareEditSessions.get(lane);
            if(!session||!session.leaf.contains(event.target))return;
            session.composing=false;
            if(session.deferredSave){
                session.deferredSave=false;
                void finishCompareEdit(lane).then(result=>session.resolveDeferredFinish?.(result));
            }
        };
        binding.onFocusOut=event=>{
            const session=state.compareEditSessions.get(lane);
            if(!session||!session.leaf.contains(event.target))return;
            win.setTimeout(()=>{
                const current=state.compareEditSessions.get(lane);
                if(current===session&&(!doc.activeElement||!session.leaf.contains(doc.activeElement)))void finishCompareEdit(lane);
            },0);
        };
        binding.onBeforeInput=event=>{
            const session=state.compareEditSessions.get(lane);
            if(!session||!session.leaf.contains(event.target))return;
            if(event.inputType==='insertParagraph'||event.inputType==='insertLineBreak'){
                event.preventDefault();insertPlainText(doc,'\n');return;
            }
            if(/^format|^insertOrderedList|^insertUnorderedList|^insertHorizontalRule/i.test(String(event.inputType||'')))event.preventDefault();
        };
        binding.onPaste=event=>{
            const session=state.compareEditSessions.get(lane);
            if(!session||!session.leaf.contains(event.target))return;
            event.preventDefault();insertPlainText(doc,event.clipboardData?.getData('text/plain')||'');
        };
        binding.onDrop=event=>{if(state.compareEditSessions.get(lane)?.leaf.contains(event.target))event.preventDefault();};
        binding.onWindowBlur=()=>{if(state.compareEditSessions.has(lane))void finishCompareEdit(lane);};
        doc.addEventListener('dblclick',binding.onDoubleClick);
        doc.addEventListener('input',binding.onInput);
        doc.addEventListener('compositionstart',binding.onCompositionStart);
        doc.addEventListener('compositionend',binding.onCompositionEnd);
        doc.addEventListener('focusout',binding.onFocusOut);
        doc.addEventListener('beforeinput',binding.onBeforeInput);
        doc.addEventListener('paste',binding.onPaste,true);
        doc.addEventListener('drop',binding.onDrop,true);
        win.addEventListener('blur',binding.onWindowBlur);
        const savedProgress=state.compareScrollSavedProgress[lane];
        if(Number.isFinite(savedProgress)){
            const geometry=compareScrollGeometry(binding);
            const restoredTop=Math.round(Math.max(0,Math.min(1,savedProgress))*geometry.max);
            binding.expectedScrollTop=restoredTop;binding.expectedIntentSequence=binding.userIntentSequence;
            binding.scroller.scrollTop=restoredTop;
            state.compareScrollSavedProgress[lane]=null;
        }
        binding.onClick=event=>{
            const link=event.target?.closest?.('a[href]');
            if(link){event.preventDefault();event.stopPropagation();}
        };
        doc.addEventListener('click',binding.onClick,true);
        renderCompareScrollControl();
        const bothLoaded=comparePanesAreLoaded();
        const changedLane=state.compareScrollPendingLane;
        if(bothLoaded){
            state.compareScrollPendingLane='';
            const otherLane=changedLane?(changedLane==='left'?'right':'left'):'';
            const sourceLane=otherLane&&compareScrollBindingIsCurrent(otherLane,state.compareScrollBindings[otherLane])
                ?otherLane:state.compareScrollLastLane||state.compareScrollAnchorLane||state.compareTarget;
            state.compareScrollAnchorLane=sourceLane;
            if(state.compareScrollLinked&&state.bodyView==='compare')scheduleCompareScrollSync(sourceLane);
        }
        return binding;
    }

    function toggleCompareScrollLink(){
        if(state.compareScrollLinked){
            state.compareScrollLinked=false;
            renderCompareScrollControl();
            return;
        }
        if(!comparePanesAreLoaded())return;
        state.compareScrollLinked=true;
        const sourceLane=state.compareScrollLastLane||state.compareScrollAnchorLane||state.compareTarget;
        state.compareScrollAnchorLane=sourceLane;
        renderCompareScrollControl();
        scheduleCompareScrollSync(sourceLane);
    }

    function renderComparePanel(){
        renderComparePane('left');
        renderComparePane('right');
        renderCompareScrollControl();
        renderCompareEditStatus('left');renderCompareEditStatus('right');
        const hint=$('#articleCompareActionHint');
        if(hint)hint.textContent=L('双击任一正文文字可编辑，离开文字后自动保存到原版本；滚动联动可随时开关。','Double-click text to edit. Changes save to the existing version when you leave the text; scroll linking can be toggled at any time.');
    }

    function selectCompareTarget(lane){
        if(!['left','right'].includes(lane))return;
        state.compareTarget=lane;
        renderComparePanel();
        syncVersionRestoreButtons();
    }

    async function compareBodyVersion(id){
        const lane=state.compareTarget;
        const pane=state.comparePanes[lane];
        const preferred=String(state.selectedThemeId||'');
        if(!await finishCompareEdit(lane))return;
        const sequence=++pane.sequence;
        pane.pending=true;
        pane.error='';
        renderComparePane(lane);
        try{
            let detail=null,picked=null;
            for(let attempt=0;attempt<3;attempt++){
                detail=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/body/${encodeURIComponent(id)}`);
                if(sequence!==pane.sequence)return;
                if(detail?.project_id!==articleId||detail?.kind!=='body'||String(detail?.id)!==String(id)||!detail?.snapshot||typeof detail.snapshot!=='object'){
                    throw new Error(L('正文历史详情无法确认。','The saved body details could not be verified.'));
                }
                const detailRevision=Number(detail.current_revision);
                if(!Number.isFinite(detailRevision)||detailRevision!==Number(state.revision)){
                    if(detailRevision>Number(state.revision)){
                        await loadArticle({background:true,allowPending:true});
                        await loadVersionManifest();
                    }else if(!state.versionManifest||Number(state.versionManifest.revision)!==Number(state.revision)){
                        await loadVersionManifest();
                    }
                    if(sequence!==pane.sequence)return;
                    continue;
                }
                const layouts=Array.isArray(detail.snapshot.layouts)?detail.snapshot.layouts:[];
                const ordered=[...layouts].sort((a,b)=>Number(String(b?.theme_id||'')===preferred)-Number(String(a?.theme_id||'')===preferred));
                for(const layout of ordered){
                    if(layout?.available!==true||typeof layout.body_html!=='string'||!layout.body_html.trim())continue;
                    const digest=String(layout.html_sha256||'').toLowerCase();
                    if(!/^[a-f0-9]{64}$/.test(digest))continue;
                    const actual=await sha256Hex(layout.body_html);
                    if(sequence!==pane.sequence)return;
                    if(actual!==digest)continue;
                    if(Number(detail.current_revision)!==Number(state.revision)){
                        const error=new Error(L('正文在读取期间更新；请重新选择当前版本。','The body changed while loading. Select the current version again.'));
                        error.code='article-version-stale';throw error;
                    }
                    if(!state.versionManifest||Number(state.versionManifest.revision)!==Number(state.revision))await loadVersionManifest();
                    if(sequence!==pane.sequence)return;
                    if(Number(detail.current_revision)!==Number(state.revision)
                        ||Number(state.versionManifest?.revision)!==Number(state.revision)){
                        const error=new Error(L('正文版本身份已更新；请重新选择。','The saved body identity changed. Select the version again.'));
                        error.code='article-version-stale';throw error;
                    }
                    const manifestVersion=versionsFor('body').find(item=>String(item?.id||'')===String(id));
                    if(!manifestVersion||String(manifestVersion.theme_id||'')!==String(layout.theme_id||'')
                        ||String(manifestVersion.html_sha256||'').toLowerCase()!==digest
                        ||Number(manifestVersion.content_revision)!==Number(layout.content_revision)){
                        const error=new Error(L('正文已更新，当前读取结果已作废。','The body changed; this read is out of date.'));
                        error.code='article-version-stale';throw error;
                    }
                    try{
                        const safeHtml=validateArticleHtml(layout.body_html);
                        picked={themeId:String(layout.theme_id||''),html:safeHtml,htmlHash:digest,contentRevision:Number(layout.content_revision||0)};
                        break;
                    }catch(error){}
                }
                if(picked)break;
            }
            if(sequence!==pane.sequence)return;
            if(!picked)throw new Error(L('此正文历史刚被更新或未通过完整性检查，请重新选择。','This body version changed or failed integrity checks. Select it again.'));
            if(Number(detail?.current_revision)!==Number(state.revision)
                ||Number(state.versionManifest?.revision)!==Number(state.revision)){
                throw new Error(L('正文版本已更新，当前读取结果未采用。','The body changed; the loaded result was not applied.'));
            }
            pane.entry={id:String(id),number:detail.number,themeId:picked.themeId,html:picked.html,htmlHash:picked.htmlHash,contentRevision:picked.contentRevision,key:`history:${id}:${picked.themeId}:${picked.htmlHash}:${picked.contentRevision}`};
            pane.error='';
        }catch(error){
            if(sequence!==pane.sequence)return;
            pane.error=error?.message||L('历史排版读取失败，请重试。','Could not load the saved layout. Try again.');
        }finally{
            if(sequence===pane.sequence){pane.pending=false;renderComparePane(lane);}
        }
    }

    function normalizedArticleFragment(html){
        const parsed=new DOMParser().parseFromString(String(html||''),'text/html');
        return parsed.body.innerHTML.trim();
    }

    function cleanCompareEditHtml(root){
        if(!root)throw new Error(L('正文编辑内容不可读取。','The edited article body could not be read.'));
        const clone=root.cloneNode(true);
        const session=[...state.compareEditSessions.values()].find(item=>item.root===root);
        if(session){
            const index=[...root.querySelectorAll('span[leaf]')].indexOf(session.leaf);
            const clonedLeaf=clone.querySelectorAll('span[leaf]')[index];
            restoreCompareEditAttributes(clonedLeaf,session);
        }
        const html=validateEditedArticleHtml(normalizedArticleFragment(clone.innerHTML));
        return html;
    }

    function restoreCompareEditAttributes(node,session){
        if(!node||!session?.originalAttributes)return;
        for(const [name,value] of Object.entries(session.originalAttributes)){
            if(value===null)node.removeAttribute(name);else node.setAttribute(name,value);
        }
    }

    function validateEditedArticleHtml(value){
        const html=validateArticleHtml(value);
        const parsed=new DOMParser().parseFromString(html,'text/html');
        if(parsed.body.querySelector('[leaf]:not(span)'))throw new Error(L('文字叶片标记位置错误。','The text-leaf marker is on an unsupported element.'));
        const roots=[...parsed.body.childNodes].filter(node=>node.nodeType===1||String(node.textContent||'').trim());
        if(roots.length!==1||roots[0].nodeType!==1||roots[0].tagName!=='SECTION')throw new Error(L('正文结构不符合已保存排版契约。','The body structure does not match the saved-layout contract.'));
        const visit=(node,inLeaf=false)=>{
            const isLeaf=inLeaf||(node.nodeType===1&&node.tagName==='SPAN'&&node.hasAttribute('leaf'));
            if(node.nodeType===3&&node.nodeValue.trim()&&!isLeaf)throw new Error(L('正文文字必须保留在原有文字片段中。','Body text must remain inside its original text leaf.'));
            for(const child of node.childNodes)visit(child,isLeaf);
        };
        visit(roots[0]);
        return html;
    }

    function compareEditStorageKey(identity){
        return `studio.article.body-edit.v1:${encodeURIComponent(articleId)}:${encodeURIComponent(identity.id)}:${encodeURIComponent(identity.themeId)}`;
    }

    function peekCompareEditDraft(key){
        if(state.compareEditDraftMemory.has(key)){
            const memory=state.compareEditDraftMemory.get(key);
            return memory&&!memory.deleted?memory:null;
        }
        try{
            const value=JSON.parse(window.localStorage.getItem(key)||'null');
            if(value&&typeof value==='object'&&value.project_id===articleId){state.compareEditDraftMemory.set(key,value);return value.deleted?null:value;}
        }catch(error){}
        return null;
    }

    function compareEditDraftDatabase(){
        if(state.compareEditDraftDb)return state.compareEditDraftDb;
        if(!window.indexedDB)return Promise.resolve(null);
        state.compareEditDraftDb=new Promise(resolve=>{
            let request;
            try{request=window.indexedDB.open('studio-article-edit-drafts',1);}catch(error){resolve(null);return;}
            request.onupgradeneeded=()=>{
                const db=request.result;
                if(!db.objectStoreNames.contains('drafts'))db.createObjectStore('drafts',{keyPath:'key'});
            };
            request.onsuccess=()=>resolve(request.result);
            request.onerror=()=>resolve(null);
            request.onblocked=()=>resolve(null);
        });
        return state.compareEditDraftDb;
    }

    function readCompareEditDraft(key){
        if(state.compareEditDraftMemory.has(key)){
            const memory=state.compareEditDraftMemory.get(key);
            return Promise.resolve(memory&&!memory.deleted?memory:null);
        }
        return compareEditDraftDatabase().then(db=>new Promise(resolve=>{
            let dbValue=null;
            const finish=()=>{
                let localValue=null;
                try{localValue=JSON.parse(window.localStorage.getItem(key)||'null');}catch(error){}
                if(!localValue||typeof localValue!=='object'||localValue.project_id!==articleId)localValue=null;
                if(!dbValue||typeof dbValue!=='object'||dbValue.project_id!==articleId)dbValue=null;
                const dbTime=Number(dbValue?.updated_at||0),localTime=Number(localValue?.updated_at||0);
                const value=localTime>dbTime?localValue:dbValue||localValue;
                if(value&&typeof value==='object'&&value.project_id===articleId){
                    state.compareEditDraftMemory.set(key,value);resolve(value.deleted?null:value);return;
                }
                resolve(null);
            };
            if(!db){finish();return;}
            try{
                const request=db.transaction('drafts','readonly').objectStore('drafts').get(key);
                request.onsuccess=()=>{dbValue=request.result?.value||null;finish();};
                request.onerror=()=>finish();
            }catch(error){finish();}
        }));
    }

    function writeCompareEditDraft(key,value){
        const snapshot=JSON.parse(JSON.stringify(value));
        const previousTimestamp=Number(state.compareEditDraftMemory.get(key)?.updated_at||0);
        snapshot.updated_at=Math.max(Date.now(),previousTimestamp+1);
        state.compareEditDraftMemory.set(key,snapshot);
        const sequence=Number(state.compareEditDraftWriteSequence.get(key)||0)+1;
        state.compareEditDraftWriteSequence.set(key,sequence);
        let localSaved=false;
        try{window.localStorage.setItem(key,JSON.stringify(snapshot));localSaved=true;}catch(error){}
        if(localSaved)state.compareEditDraftDurabilityPending.delete(key);
        else state.compareEditDraftDurabilityPending.add(key);
        const previous=state.compareEditDraftWrites.get(key)||Promise.resolve(false);
        const pending=previous.catch(()=>false).then(async()=>{
            const db=await compareEditDraftDatabase();
            let indexedSaved=false;
            if(db){
                indexedSaved=await new Promise(resolve=>{
                    try{
                        const transaction=db.transaction('drafts','readwrite');
                        transaction.objectStore('drafts').put({key,value:snapshot});
                        transaction.oncomplete=()=>resolve(true);
                        transaction.onerror=()=>resolve(false);
                        transaction.onabort=()=>resolve(false);
                    }catch(error){resolve(false);}
                });
            }
            if(state.compareEditDraftWriteSequence.get(key)===sequence){
                if(indexedSaved||localSaved)state.compareEditDraftDurabilityPending.delete(key);
                else state.compareEditDraftDurabilityPending.add(key);
            }
            return indexedSaved||localSaved;
        });
        state.compareEditDraftWrites.set(key,pending);
        return pending;
    }

    function removeCompareEditDraft(key){
        return writeCompareEditDraft(key,{project_id:articleId,deleted:true});
    }

    function setCompareEditStatus(lane,text,stateName='',retry=false,actions=[]){
        const pairs=[
            ['正在确认正文版本…','Checking the saved body version…'],
            ['已恢复本地草稿，编辑后离开文字即保存。','Local draft restored. Leave the text to save your edits.'],
            ['编辑中；离开文字后自动保存。','Editing; changes save when you leave the text.'],
            ['有一笔未确认保存；离开文字后将以同一操作恢复。','A save is unconfirmed; leaving the text will retry the same operation.'],
            ['正在保存正文…','Saving body…'],
            ['已保存到原正文版本。','Saved to the existing body version.'],
            ['没有未保存的修改。','No unsaved changes.'],
            ['版本已被其他修改更新；本地草稿仍保留，请先查看当前版本。','This version changed elsewhere. Your local draft is preserved; review the current version first.'],
            ['保存未确认；本地草稿与操作编号均已保留。','Save is unconfirmed; the local draft and operation ID are preserved.'],
            ['版本冲突；本地草稿已保留。','Version conflict; local draft preserved.'],
            ['服务器正文已有更新；本地草稿保留，可查看服务器版或恢复草稿。','The server body changed. Your local draft is preserved; view the server version or restore your draft.'],
            ['当前显示服务器版本；本地草稿仍保留。','Showing the server version. The local draft is still preserved.'],
            ['本地草稿已载入；核对后可明确保存到当前版本。','Local draft restored. Review it before explicitly saving it to the current version.'],
            ['无法编辑此正文。','This body cannot be edited.'],
        ];
        const pair=pairs.find(item=>item.includes(text));
        state.compareEditStatus[lane]={zh:pair?.[0]||text,en:pair?.[1]||text,stateName,retry,actions};
        const node=$(`[data-compare-edit-status="${lane}"]`);
        if(!node)return;
        text=isEnglish()?state.compareEditStatus[lane].en:state.compareEditStatus[lane].zh;
        node.replaceChildren();
        node.dataset.state=stateName;
        node.appendChild(document.createTextNode(text));
        if(retry){
            const button=document.createElement('button');
            button.type='button';button.dataset.compareEditRetry=lane;
            button.textContent=L('重试同一保存','Retry same save');
            node.appendChild(button);
        }
        const actionLabels={
            server:L('查看服务器版','View server'),
            draft:L('恢复本地草稿','Restore draft'),
            apply:L('以当前版本保存草稿','Apply draft to current version'),
        };
        for(const action of actions){
            const button=document.createElement('button');button.type='button';
            button.dataset.compareEditAction=action;button.dataset.compareEditLane=lane;
            button.textContent=actionLabels[action]||action;node.appendChild(button);
        }
    }

    function renderCompareEditStatus(lane){
        const status=state.compareEditStatus[lane];
        if(status)setCompareEditStatus(lane,isEnglish()?status.en:status.zh,status.stateName,status.retry,status.actions||[]);
        else setCompareEditStatus(lane,L('双击正文文字可编辑。','Double-click body text to edit.'),'');
    }

    function compareEditIdentityKey(identity){return `${articleId}:${identity.id}:${identity.themeId}`;}

    function bindCurrentCompareAlias(entry,identity){
        if(!entry||entry.id||entry.themeId!==identity.themeId||String(entry.htmlHash||'').toLowerCase()!==identity.htmlHash)return false;
        const active=state.versionManifest?.active_body_version;
        if(!active||String(active.id||'')!==identity.id||String(active.theme_id||'')!==identity.themeId
            ||String(active.html_sha256||'').toLowerCase()!==identity.htmlHash)return false;
        entry.id=identity.id;entry.number=active.number??identity.number;entry.contentRevision=active.content_revision;
        return true;
    }

    async function resolveCompareEditIdentity(entry){
        if(!entry)throw new Error(L('当前没有可编辑的正文。','There is no body layout to edit.'));
        const actualHash=await sha256Hex(entry.html);
        if(actualHash!==String(entry.htmlHash||'').toLowerCase())throw new Error(L('正文摘要校验失败，无法编辑。','The body integrity check failed. Editing is unavailable.'));
        let id=String(entry.id||'');
        let number=entry.number;
        let contentRevision=null;
        if(!id){
            if(!state.versionManifest||Number(state.versionManifest.revision)!==Number(state.revision)){
                if(!await loadVersionManifest())throw new Error(L('正文版本身份暂不可读取，请重试。','The saved body identity is unavailable. Try again.'));
            }
            const active=state.versionManifest?.active_body_version;
            const manifestItem=active&&versionsFor('body').find(item=>String(item?.id||'')===String(active.id||''));
            if(!active||!active.id||String(active.theme_id||'')!==String(entry.themeId||'')
                ||String(active.html_sha256||'').toLowerCase()!==actualHash
                ||!manifestItem||manifestItem.layout_active!==true){
                throw new Error(L('当前排版尚未对应到可编辑的已保存正文版本。','The current layout has no exact saved body version to edit.'));
            }
            id=String(active.id);number=active.number;contentRevision=active.content_revision;
        }else{
            const item=versionsFor('body').find(candidate=>String(candidate?.id||'')===id);
            if(item&&item.layout_available!==true)throw new Error(L('此正文版本当前不可编辑。','This saved body version cannot be edited right now.'));
            if(item&&String(item.theme_id||'')===String(entry.themeId||'')
                &&(String(item.html_sha256||'').toLowerCase()!==actualHash
                    ||(Number.isFinite(Number(entry.contentRevision))&&Number(item.content_revision)!==Number(entry.contentRevision)))){
                throw new Error(L('此正文版本已被更新；请重新载入后编辑。','This body version changed. Reload it before editing.'));
            }
        }
        return {id,number,themeId:String(entry.themeId||''),htmlHash:actualHash,contentRevision};
    }

    function compareLaneForDocument(doc){
        for(const lane of ['left','right'])if(state.compareScrollBindings[lane]?.document===doc)return lane;
        return '';
    }

    function insertPlainText(doc,text){
        const selection=doc.getSelection();
        let range=selection?.rangeCount?selection.getRangeAt(0):null;
        if(!range)return;
        range.deleteContents();
        const lines=String(text||'').replace(/\r\n?/g,'\n').split('\n');
        lines.forEach((line,index)=>{
            if(index){const br=doc.createElement('br');range.insertNode(br);range.setStartAfter(br);}
            if(line){const node=doc.createTextNode(line);range.insertNode(node);range.setStartAfter(node);}
        });
        range.collapse(true);selection.removeAllRanges();selection.addRange(range);
    }

    async function beginCompareLeafEdit(lane,leaf){
        const pane=state.comparePanes[lane];
        const binding=state.compareScrollBindings[lane];
        const root=binding?.document?.getElementById('articlePreviewContent');
        if(!pane?.entry||!binding||!root||!leaf?.isConnected||!root.contains(leaf)||leaf.tagName!=='SPAN'||!leaf.hasAttribute('leaf'))return;
        if(state.compareEditSessions.has(lane)){
            state.compareEditSessions.get(lane).leaf.focus({preventScroll:true});
            return;
        }
        if(state.bodyView!=='compare')return;
        const entry=pane.entry,entryKey=entry.key,sequence=pane.sequence,doc=binding.document;
        const leafIndex=[...root.querySelectorAll('span[leaf]')].indexOf(leaf);
        const selection=doc.getSelection();
        const savedRange=selection?.rangeCount?selection.getRangeAt(0).cloneRange():null;
        setCompareEditStatus(lane,L('正在确认正文版本…','Checking the saved body version…'),'pending');
        try{
            const identity=await resolveCompareEditIdentity(entry);
            if(state.comparePanes[lane].entry?.key!==entryKey||state.comparePanes[lane].sequence!==sequence||binding.document!==doc||!compareScrollBindingIsCurrent(lane,binding))return;
            if(!doc.hasFocus()||!leaf.isConnected)return;
            const key=compareEditStorageKey(identity);
            const stored=await readCompareEditDraft(key);
            if(state.comparePanes[lane].entry!==entry||state.comparePanes[lane].sequence!==sequence
                ||state.bodyView!=='compare'||!compareScrollBindingIsCurrent(lane,binding))return;
            entry.id=identity.id;entry.number=identity.number??entry.number;entry.contentRevision=identity.contentRevision;
            const suppressDraft=state.compareEditDraftSuppressed.has(key);
            if(stored?.conflicted&&suppressDraft){
                setCompareEditStatus(lane,L('当前显示服务器版本；本地草稿仍保留。','Showing the server version. The local draft is still preserved.'),'error',false,['draft','apply']);
                return;
            }
            let targetLeaf=leaf;
            let restored=false;
            if(stored&&!suppressDraft&&typeof stored.draft_html==='string'){
                const draftHtml=validateEditedArticleHtml(stored.draft_html);
                if(normalizedArticleFragment(entry.html)!==draftHtml){
                    const scrollTop=binding.scroller.scrollTop;
                    root.innerHTML=draftHtml;
                    binding.scroller.scrollTop=scrollTop;
                    targetLeaf=root.querySelectorAll('span[leaf]')[Math.max(0,leafIndex)]||root.querySelector('span[leaf]');
                    restored=true;
                    noteCompareScrollLayout(lane,binding);
                }
                if(stored.base_html_sha256!==identity.htmlHash&&!stored.pending_payload){
                    stored.conflicted=true;void writeCompareEditDraft(key,stored);
                }
            }
            if(!targetLeaf?.isConnected)throw new Error(L('找不到可编辑的文字片段。','The editable text fragment could not be found.'));
            const attributeNames=['contenteditable','tabindex','data-article-editing','spellcheck'];
            const originalAttributes=Object.fromEntries(attributeNames.map(name=>[name,targetLeaf.hasAttribute(name)?targetLeaf.getAttribute(name):null]));
            const session={lane,identity,key,entry,entryKey,document:doc,binding,root,leaf:targetLeaf,baseHtml:normalizedArticleFragment(entry.html),baseHash:identity.htmlHash,dirty:restored,composing:false,deferredSave:false,restored,paneSequence:sequence,originalAttributes};
            state.compareEditSessions.set(lane,session);
            targetLeaf.setAttribute('contenteditable','true');targetLeaf.setAttribute('tabindex','0');targetLeaf.setAttribute('data-article-editing','true');targetLeaf.spellcheck=true;
            targetLeaf.focus({preventScroll:true});
            if(!restored&&savedRange&&savedRange.startContainer.isConnected){
                try{selection.removeAllRanges();selection.addRange(savedRange);}catch(error){}
            }else if(restored){
                try{const range=doc.createRange();range.selectNodeContents(targetLeaf);range.collapse(false);selection.removeAllRanges();selection.addRange(range);}catch(error){}
            }
            setCompareEditStatus(lane,stored?.conflicted?L('本地草稿基线已变化；草稿仍保留，请先核对。','The local draft is based on an older version; it is preserved for review.'):
                restored?L('已恢复本地草稿，编辑后离开文字即保存。','Local draft restored. Leave the text to save your edits.'):L('编辑中；离开文字后自动保存。','Editing; changes save when you leave the text.'),stored?.conflicted?'error':'editing');
            if(stored?.pending_payload&&!stored.conflicted)setCompareEditStatus(lane,L('有一笔未确认保存；离开文字后将以同一操作恢复。','A save is unconfirmed; leaving the text will retry the same operation.'),'pending');
        }catch(error){
            setCompareEditStatus(lane,error?.message||L('无法编辑此正文。','This body cannot be edited.'),'error');
        }
    }

    function operationId(){
        try{if(window.crypto?.randomUUID)return window.crypto.randomUUID();}catch(error){}
        return `article-edit-${Date.now()}-${Math.random().toString(36).slice(2,14)}`;
    }

    function applySavedCompareBody(identity,html,htmlHash,contentRevision){
        for(const lane of ['left','right']){
            const pane=state.comparePanes[lane],entry=pane?.entry;
            if(!entry||String(entry.themeId||'')!==identity.themeId)continue;
            if(!entry.id)bindCurrentCompareAlias(entry,identity);
            if(String(entry.id||'')!==identity.id)continue;
            const session=state.compareEditSessions.get(lane);
            if(session)continue;
            entry.html=html;entry.htmlHash=htmlHash;entry.number=identity.number??entry.number;entry.contentRevision=contentRevision??entry.contentRevision;
            const binding=state.compareScrollBindings[lane],root=binding?.document?.getElementById('articlePreviewContent');
            if(root&&compareScrollBindingIsCurrent(lane,binding)){
                const scrollTop=binding.scroller.scrollTop;
                root.innerHTML=html;
                binding.scroller.scrollTop=scrollTop;
                noteCompareScrollLayout(lane,binding);
            }
            renderComparePane(lane);
        }
    }

    async function sendCompareEditOperation(identity,key,lane){
        const inflight=state.compareEditInFlight.get(key);
        if(inflight)return inflight;
        const promise=(async()=>{
            const record=await readCompareEditDraft(key);
            if(!record||record.conflicted)return false;
            let payload=record.pending_payload;
            if(!payload){
                if(typeof record.draft_html!=='string'||!record.draft_html.trim())throw new Error(L('编辑后的正文不能为空。','The edited article body cannot be empty.'));
                const html=validateEditedArticleHtml(record.draft_html);
                if(await sha256Hex(html)===identity.htmlHash){await removeCompareEditDraft(key);return true;}
                payload={expected_revision:Number(state.revision),theme_id:identity.themeId,expected_html_sha256:record.base_html_sha256,
                    body_html:html,client_operation_id:operationId()};
                record.pending_payload=payload;record.draft_html=html;
                if(!await writeCompareEditDraft(key,record))throw new Error(L('浏览器无法保存恢复草稿，正文没有提交。','The browser could not preserve a recovery draft, so the body was not submitted.'));
            }
            state.pendingSaves++;
            setCompareEditStatus(lane,L('正在保存正文…','Saving body…'),'saving');
            try{
                const response=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/body/${encodeURIComponent(identity.id)}`,{
                    method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),
                });
                const version=response?.version;
                const operation=response?.operation;
                if(!response?.article||response.article.project_id!==articleId||String(version?.id||'')!==identity.id
                    ||String(version?.theme_id||'')!==identity.themeId||typeof version?.body_html!=='string'
                    ||operation?.client_operation_id!==payload.client_operation_id
                    ||!Number.isFinite(Number(response.revision))||Number(response.article.revision)!==Number(response.revision)){
                    throw new Error(L('正文保存回执无法确认；草稿已保留。','The body save could not be confirmed. The draft is preserved.'));
                }
                const serverHtml=validateArticleHtml(version.body_html);
                const serverHash=await sha256Hex(serverHtml);
                if(serverHash!==String(version.html_sha256||'').toLowerCase())throw new Error(L('保存回执摘要不匹配；草稿已保留。','The saved body digest did not match. The draft is preserved.'));
                const submittedHash=await sha256Hex(payload.body_html);
                const committedHash=String(operation.committed_html_sha256||'').toLowerCase();
                const committedRevision=Number(operation.committed_revision);
                if(committedHash!==submittedHash||!Number.isFinite(committedRevision)||committedRevision<1
                    ||(operation.replayed!==true&&committedRevision!==Number(response.revision))){
                    throw new Error(L('保存回执未能确认原操作提交内容；草稿已保留。','The receipt could not verify the original operation. The draft is preserved.'));
                }
                const responseRevision=Number(response.revision);
                const newerRevisionAlreadySeen=Number(state.revision)>responseRevision;
                const replayedVersionChanged=operation.replayed===true&&serverHash!==committedHash;
                if(!newerRevisionAlreadySeen){
                    state.revision=responseRevision;
                    state.article=response.article;
                    state.article.revision=state.revision;
                }
                state.versionDetails.clear();
                const latest=await readCompareEditDraft(key);
                if(latest?.pending_payload?.client_operation_id===payload.client_operation_id){
                    if(newerRevisionAlreadySeen||replayedVersionChanged){
                        latest.conflict_payload=payload;latest.pending_payload=null;latest.conflicted=true;
                        latest.server_html_sha256=serverHash;latest.server_revision=responseRevision;
                        await writeCompareEditDraft(key,latest);
                    }else{
                        latest.pending_payload=null;latest.base_html_sha256=serverHash;latest.base_revision=responseRevision;latest.conflicted=false;
                        if(String(latest.draft_html||'')===String(payload.body_html||''))await removeCompareEditDraft(key);
                        else await writeCompareEditDraft(key,latest);
                    }
                }
                if(!newerRevisionAlreadySeen)applySavedCompareBody({...identity,number:version.number??identity.number},serverHtml,serverHash,version.content_revision);
                const session=state.compareEditSessions.get(lane);
                if(session?.identity.id===identity.id&&session?.identity.themeId===identity.themeId&&!session.dirty){
                    session.baseHtml=serverHtml;session.baseHash=serverHash;
                }
                if(newerRevisionAlreadySeen||replayedVersionChanged){
                    setCompareEditStatus(lane,L('保存已确认，但服务器版本随后又更新；本地草稿保留。','Your save was confirmed, but the server version changed afterward. The local draft is preserved.'),'error',false,['server','draft','apply']);
                }else setCompareEditStatus(lane,L('已保存到原正文版本。','Saved to the existing body version.'),'saved');
                state.versionManifest=null;state.versionLoadState='loading';
                void loadVersionManifest();
                if(latest&&String(latest.draft_html||'')!==String(payload.body_html||'')&&!latest.conflicted&&!newerRevisionAlreadySeen&&!replayedVersionChanged){
                    window.setTimeout(()=>{if(!state.compareEditSessions.get(lane)?.dirty)void sendCompareEditOperation(identity,key,lane);},0);
                }
                return true;
            }catch(error){
                const current=await readCompareEditDraft(key);
                if(current&&error?.status===409){current.conflicted=true;await writeCompareEditDraft(key,current);}
                const message=error?.status===409
                    ?L('版本已被其他修改更新；本地草稿仍保留，请先查看当前版本。','This version changed elsewhere. Your local draft is preserved; review the current version first.')
                    :L('保存未确认；本地草稿与操作编号均已保留。','Save is unconfirmed; the local draft and operation ID are preserved.');
                setCompareEditStatus(lane,message,'error',error?.status!==409,error?.status===409?['server','draft','apply']:[]);
                if(error?.status===409&&error.detail?.article&&String(error.detail.article.project_id)===articleId){
                    state.article=error.detail.article;state.revision=Number(error.detail.revision||error.detail.article.revision||state.revision);
                    void loadVersionManifest();
                }
                return false;
            }finally{
                state.pendingSaves=Math.max(0,state.pendingSaves-1);
                syncVersionRestoreButtons();
            }
        })();
        state.compareEditInFlight.set(key,promise);
        try{return await promise;}finally{if(state.compareEditInFlight.get(key)===promise)state.compareEditInFlight.delete(key);}
    }

    function queueCompareEditSave(session){
        const identity=session.identity,key=session.key,lane=session.lane;
        const html=cleanCompareEditHtml(session.root);
        const existing=peekCompareEditDraft(key);
        if(html===session.baseHtml&&!existing?.pending_payload){
            setCompareEditStatus(lane,L('没有未保存的修改。','No unsaved changes.'),'saved');
            restoreCompareEditAttributes(session.leaf,session);state.compareEditSessions.delete(lane);
            return removeCompareEditDraft(key).then(()=>true);
        }
        const record=existing||{project_id:articleId,version_id:identity.id,theme_id:identity.themeId,
            base_html_sha256:session.baseHash,base_revision:state.revision};
        record.draft_html=html;record.updated_at=Date.now();record.conflicted=record.conflicted===true;
        if(!record.pending_payload){record.base_html_sha256=session.baseHash;record.base_revision=state.revision;}
        return writeCompareEditDraft(key,record).then(async saved=>{
            if(!saved)throw new Error(L('浏览器无法保留本地草稿，正文没有提交。','The browser could not preserve the local draft, so the body was not submitted.'));
            restoreCompareEditAttributes(session.leaf,session);
            state.compareEditSessions.delete(lane);
            noteCompareScrollLayout(lane,session.binding);
            if(record.conflicted){
                setCompareEditStatus(lane,L('版本冲突；本地草稿已保留。','Version conflict; local draft preserved.'),'error');
                return true;
            }
            const previous=state.saveChain.catch(()=>{});
            const pending=previous.then(()=>sendCompareEditOperation(identity,key,lane)).catch(error=>{
                setCompareEditStatus(lane,error?.message||L('保存失败；本地草稿仍保留。','Save failed; the local draft is preserved.'),'error');
                return false;
            });
            state.saveChain=pending.catch(()=>{});
            await pending;
            return true;
        });
    }

    function finishCompareEdit(lane){
        const session=state.compareEditSessions.get(lane);
        if(!session)return Promise.resolve(true);
        if(session.finishPromise)return session.finishPromise;
        if(session.composing){
            session.deferredSave=true;
            if(!session.deferredFinish)session.deferredFinish=new Promise(resolve=>{session.resolveDeferredFinish=resolve;});
            return session.deferredFinish;
        }
        session.finishPromise=Promise.resolve().then(()=>queueCompareEditSave(session)).catch(error=>{
            session.finishPromise=null;
            setCompareEditStatus(lane,error?.message||L('正文草稿仍在编辑区域；存储可用后再切换。','The draft remains in the editor. Wait for storage before switching views.'),'error');
            return false;
        });
        return session.finishPromise;
    }

    function finishAllCompareEdits(){return Promise.all(['left','right'].map(finishCompareEdit));}

    function retryCompareEdit(lane){
        const pane=state.comparePanes[lane];
        const entry=pane?.entry;
        if(!entry)return;
        void (async()=>{
            let identity=null,key='',record=null;
            if(entry.id){
                key=compareEditStorageKey({id:String(entry.id),themeId:String(entry.themeId||'')});
                record=await readCompareEditDraft(key);
            }
            if(record?.pending_payload&&!record.conflicted){
                const payload=record.pending_payload;
                const themeId=String(record.theme_id||payload.theme_id||'');
                if(themeId!==String(payload.theme_id||'')||themeId!==String(entry.themeId||'')){
                    throw new Error(L('待恢复保存与当前正文身份不一致。','The pending save does not match this saved body version.'));
                }
                identity={id:String(record.version_id||entry.id),number:entry.number,themeId,
                    htmlHash:String(record.base_html_sha256||payload.expected_html_sha256||'').toLowerCase(),
                    contentRevision:entry.contentRevision};
            }else{
                identity=await resolveCompareEditIdentity(entry);
                key=compareEditStorageKey(identity);record=await readCompareEditDraft(key);
                if(!record?.pending_payload||record.conflicted)return;
            }
            const pending=state.saveChain.catch(()=>{}).then(()=>sendCompareEditOperation(identity,key,lane));
            state.saveChain=pending.catch(()=>{});
            await pending;
        })().catch(error=>setCompareEditStatus(lane,error?.message||L('无法恢复保存操作。','The save operation could not be resumed.'),'error'));
    }

    async function fetchLatestCompareBody(identity){
        for(let attempt=0;attempt<3;attempt++){
            const detail=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/body/${encodeURIComponent(identity.id)}`);
            if(detail?.project_id!==articleId||detail?.kind!=='body'||String(detail?.id||'')!==identity.id||!detail?.snapshot){
                throw new Error(L('服务器正文无法读取。','The server body could not be loaded.'));
            }
            const revision=Number(detail.current_revision);
            if(!Number.isFinite(revision))throw new Error(L('服务器版本修订无法确认。','The server version revision could not be verified.'));
            if(revision>Number(state.revision)){
                await loadArticle({background:true,allowPending:true});
                await loadVersionManifest();
                continue;
            }
            if(revision<Number(state.revision)){
                await loadVersionManifest();
                continue;
            }
            const layout=(Array.isArray(detail.snapshot.layouts)?detail.snapshot.layouts:[]).find(item=>String(item?.theme_id||'')===identity.themeId);
            if(layout?.available!==true||typeof layout.body_html!=='string'||!layout.body_html.trim())throw new Error(L('服务器主题排版暂不可用。','The server layout for this theme is unavailable.'));
            const html=validateArticleHtml(layout.body_html);
            const digest=await sha256Hex(html);
            if(digest!==String(layout.html_sha256||'').toLowerCase())throw new Error(L('服务器正文摘要校验失败。','The server body digest did not match.'));
            const version=versionsFor('body').find(item=>String(item?.id||'')===identity.id);
            if(version&&String(version.theme_id||'')===identity.themeId
                &&(String(version.html_sha256||'').toLowerCase()!==digest||Number(version.content_revision)!==Number(layout.content_revision||0))){
                await loadVersionManifest();continue;
            }
            return {id:identity.id,number:detail.number,themeId:identity.themeId,html,htmlHash:digest,
                contentRevision:Number(layout.content_revision||0),revision};
        }
        throw new Error(L('正文仍在更新；请刷新版本后再操作。','The body is still changing. Reload the version and try again.'));
    }

    function updateComparePanesWithServerBody(identity,body){
        for(const lane of ['left','right']){
            const pane=state.comparePanes[lane],entry=pane?.entry;
            if(!entry||String(entry.themeId||'')!==identity.themeId)continue;
            if(!entry.id)bindCurrentCompareAlias(entry,identity);
            if(String(entry.id||'')!==identity.id)continue;
            if(state.compareEditSessions.has(lane))continue;
            entry.id=identity.id;entry.number=body.number;entry.themeId=body.themeId;
            entry.html=body.html;entry.htmlHash=body.htmlHash;entry.contentRevision=body.contentRevision;
            const binding=state.compareScrollBindings[lane],root=binding?.document?.getElementById('articlePreviewContent');
            if(root&&compareScrollBindingIsCurrent(lane,binding)){
                const scrollTop=binding.scroller.scrollTop;root.innerHTML=body.html;binding.scroller.scrollTop=scrollTop;
                noteCompareScrollLayout(lane,binding);
            }
            renderComparePane(lane);
        }
    }

    async function viewServerCompareBody(lane){
        const entry=state.comparePanes[lane]?.entry;
        if(!entry?.id)return;
        try{
            const identity={id:String(entry.id),number:entry.number,themeId:String(entry.themeId),htmlHash:String(entry.htmlHash||'').toLowerCase(),contentRevision:entry.contentRevision};
            const body=await fetchLatestCompareBody(identity);
            state.compareEditDraftSuppressed.add(compareEditStorageKey(identity));
            updateComparePanesWithServerBody(identity,body);
            setCompareEditStatus(lane,L('当前显示服务器版本；本地草稿仍保留。','Showing the server version. The local draft is still preserved.'),'error',false,['draft','apply']);
        }catch(error){setCompareEditStatus(lane,error?.message||L('服务器正文读取失败。','Could not load the server body.'),'error');}
    }

    async function restoreLocalCompareDraft(lane){
        const pane=state.comparePanes[lane],entry=pane?.entry,sequence=pane?.sequence;
        if(!entry?.id)return;
        try{
            const identity={id:String(entry.id),number:entry.number,themeId:String(entry.themeId),htmlHash:String(entry.htmlHash||'').toLowerCase(),contentRevision:entry.contentRevision};
            const key=compareEditStorageKey(identity),record=await readCompareEditDraft(key);
            if(state.comparePanes[lane]!==pane||pane.entry!==entry||pane.sequence!==sequence
                ||state.bodyView!=='compare')return;
            if(!record||typeof record.draft_html!=='string')throw new Error(L('没有可恢复的本地正文草稿。','There is no local body draft to restore.'));
            const html=validateEditedArticleHtml(record.draft_html);
            const binding=state.compareScrollBindings[lane],root=binding?.document?.getElementById('articlePreviewContent');
            if(!root||!compareScrollBindingIsCurrent(lane,binding))throw new Error(L('此正文栏尚未加载。','This comparison pane is not loaded yet.'));
            const scrollTop=binding.scroller.scrollTop;root.innerHTML=html;binding.scroller.scrollTop=scrollTop;
            state.compareEditDraftSuppressed.delete(key);noteCompareScrollLayout(lane,binding);
            setCompareEditStatus(lane,L('本地草稿已载入；核对后可明确保存到当前版本。','Local draft restored. Review it before explicitly saving it to the current version.'),'error',false,['server','apply']);
        }catch(error){setCompareEditStatus(lane,error?.message||L('本地草稿无法恢复。','The local draft could not be restored.'),'error');}
    }

    async function applyLocalCompareDraft(lane){
        const entry=state.comparePanes[lane]?.entry;
        if(!entry?.id)return;
        if(!window.StudioDialog?.confirm){setCompareEditStatus(lane,L('确认窗口不可用；本地草稿仍保留。','Confirmation is unavailable; the local draft is still preserved.'),'error',false,['server','draft','apply']);return;}
        const confirmed=await window.StudioDialog.confirm(
            L('将用本地草稿原位替换服务器上此正文版本的当前内容。保留原版本 ID 和 V 编号，不创建新版本。','Replace this saved version’s current body in place with the local draft. Its ID and V number stay the same; no new version is created.'),
            {title:L('保存到原正文版本','Save to the existing body version'),confirmText:L('保存到同一版本','Save to this version'),cancelText:L('继续对照','Keep comparing'),type:'danger'}
        );
        if(!confirmed)return;
        try{
            const identity={id:String(entry.id),number:entry.number,themeId:String(entry.themeId),htmlHash:String(entry.htmlHash||'').toLowerCase(),contentRevision:entry.contentRevision};
            const key=compareEditStorageKey(identity),record=await readCompareEditDraft(key);
            if(!record||typeof record.draft_html!=='string')throw new Error(L('没有可应用的本地正文草稿。','There is no local body draft to apply.'));
            const server=await fetchLatestCompareBody(identity);
            const localHtml=validateEditedArticleHtml(record.draft_html);
            const previousPayload=record.pending_payload||record.conflict_payload||null;
            record.conflict_payload=previousPayload;
            record.conflicted=false;record.base_html_sha256=server.htmlHash;record.base_revision=server.revision;
            record.pending_payload={expected_revision:server.revision,theme_id:identity.themeId,expected_html_sha256:server.htmlHash,
                body_html:localHtml,client_operation_id:operationId()};
            record.draft_html=localHtml;
            if(!await writeCompareEditDraft(key,record))throw new Error(L('浏览器无法保存恢复草稿，未提交服务器。','The browser could not persist the recovery draft, so nothing was submitted.'));
            updateComparePanesWithServerBody(identity,server);
            const pending=state.saveChain.catch(()=>{}).then(()=>sendCompareEditOperation({...identity,htmlHash:server.htmlHash,number:server.number},key,lane));
            state.saveChain=pending.catch(()=>{});
            await pending;
        }catch(error){setCompareEditStatus(lane,error?.message||L('本地草稿未能应用；草稿仍保留。','The local draft was not applied; it remains preserved.'),'error',false,['server','draft','apply']);}
    }

    async function sha256Hex(value){
        if(!window.crypto?.subtle)throw new Error(L('当前环境无法校验正文摘要。','This browser cannot verify the saved layout digest.'));
        const digest=await window.crypto.subtle.digest('SHA-256',new TextEncoder().encode(String(value)));
        return [...new Uint8Array(digest)].map(byte=>byte.toString(16).padStart(2,'0')).join('');
    }

    async function viewCoverVersion(id,opener){
        try{
            const detail=await readVersionDetail('cover',id);
            const media=detail.snapshot?.public_media;
            const url=media?.available===true?sameOriginUrl(media.url):'';
            if(!url||!/^image\//i.test(String(media?.mime||'')))throw new Error(L('这张封面暂不可预览。','This cover cannot be previewed.'));
            openCoverLightbox({id:detail.snapshot.cover_variant_id||id,url,name:media.name||'',mime:media.mime,valid:true},opener);
        }catch(error){
            if(error?.code==='article-version-stale')void loadArticle({background:true,allowPending:true});
            setStatus(error?.message||L('封面历史暂不可读取。','This cover history is unavailable.'),error?.message||'This cover history is unavailable.','error');
        }
    }

    async function restoreArticleVersion(kind,id){
        if(writingKind==='spoken'){
            const item=versionsFor(kind).find(entry=>entry.id===id);
            const field=kind==='title'?spokenTitleField:'spokenCover/'+spokenCoverRatio;
            for(const pending of writingDrafts.keys())if(!await saveWritingField(pending))return;
            if(kind==='title'||kind==='cover'){
                if(!item||versionRestoreUnavailable(kind,item))return;
                changeWritingField(field,kind==='title'?item.label:id);
                await saveWritingField(field);
                return;
            }
        }
        if(!['title','cover','body'].includes(kind)||!id||!state.article||state.versionRestoreBusy||state.pendingSaves)return;
        const restoreBodyView=kind==='body'?'preview':'';
        const item=versionsFor(kind).find(entry=>String(entry.id)===String(id));
        if(versionIsActive(kind,item)||versionRestoreUnavailable(kind,item))return;
        invalidateHistoryLayoutPreviews();
        state.versionRestoreBusy=true;
        syncVersionRestoreButtons();
        const button=document.querySelector(`[data-restore-kind="${CSS.escape(kind)}"][data-version-id="${CSS.escape(String(id))}"]`);
        button?.setAttribute('aria-busy','true');
        try{
            const restoreBody={expected_revision:state.revision};
            if(kind==='body')restoreBody.body_view=restoreBodyView;
            const response=await api(`/api/studio/articles/${encodeURIComponent(articleId)}/versions/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/restore`,{
                method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(restoreBody),
            });
            const article=response?.article;
            if(!article||article.project_id!==articleId||!Number.isFinite(Number(article.revision))||response?.restored?.kind!==kind||String(response?.restored?.id)!==String(id)||(kind==='body'&&response?.restored?.body_view!==restoreBodyView)){
                throw new Error(L('版本采用响应无法确认，请重新读取。','The version response could not be confirmed. Reload to check.'));
            }
            state.versionDetails.clear();
            state.versionManifest=null;
            state.versionLoadState='loading';
            invalidateHistoryLayoutPreviews();
            state.article=article;state.revision=Number(article.revision);
            state.selectedThemeId=article.selected_theme_id||state.selectedThemeId;
            state.selectedTitleVariantId=article.selected_title_variant_id||'';
            state.selectedCoverVariantId=article.selected_cover_variant_id||'';
            if(kind==='body'){
                state.bodyView=restoreBodyView;
                setArticleBodyView(restoreBodyView,false);
            }
            setActionFeedback('articleVersionPreviewFeedback');
            renderArticle();
            clearStatus();
            await loadVersionManifest();
        }catch(error){
            if(error?.status===409){
                await loadArticle({background:true,allowPending:true});
                const zh='文章已更新，未采用此历史版本。请检查当前内容后再选择。';
                const en='The article changed, so this history entry was not applied. Review the current content before selecting again.';
                setActionFeedback('articleVersionPreviewFeedback',zh,en,'error');
                setStatus(zh,en,'error');
            }else{
                const message=error?.message||L('版本采用失败；当前内容未更改。','Could not apply the saved version. The current article was not changed.');
                setActionFeedback('articleVersionPreviewFeedback',message,message,'error');
                setStatus(message,message,'error');
            }
        }finally{
            state.versionRestoreBusy=false;
            renderArticle();
        }
    }

    function validateArticleHtml(value){
        const parsed = new DOMParser().parseFromString(String(value || ''), 'text/html');
        const blocked = parsed.querySelector('script,iframe,frame,frameset,form,button,input,select,textarea,object,embed,base,meta[http-equiv],link[rel="import"]');
        if(blocked) throw new Error(L('文章包含不允许的交互内容，已停止预览和复制。','The article contains active content that is not allowed. Preview and copy are blocked.'));
        parsed.querySelectorAll('*').forEach(node => {
            for(const attribute of [...node.attributes]){
                const key = attribute.name.toLowerCase();
                const val = attribute.value.trim();
                if(key.startsWith('on') || key === 'srcdoc' || ((key === 'href' || key === 'src' || key === 'xlink:href') && /^\s*javascript:/i.test(val))) throw new Error(L('文章包含不安全链接或事件，已停止预览和复制。','The article contains an unsafe link or event handler. Preview and copy are blocked.'));
                if(key === 'style' && /url\s*\(|expression\s*\(/i.test(val)) throw new Error(L('文章样式包含外部资源或表达式，已停止预览和复制。','The article styles contain an external resource or expression. Preview and copy are blocked.'));
            }
        });
        return String(value || '').trim();
    }

    function previewDocument(bodyHtml,options={}){
        const content = validateArticleHtml(bodyHtml);
        const baseAppearance = document.documentElement.dataset.studioAppearance === 'dark' ? 'dark' : 'light';
        const thumbnail=options.thumbnail===true;
        return `<!doctype html><html lang="${isEnglish()?'en':'zh-CN'}" data-appearance="${baseAppearance}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
            *{box-sizing:border-box}html,body{margin:0;min-height:100%;background:#fff;color:#28252a;font:16px/1.8 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}body{padding:${thumbnail?'8px':'clamp(22px,5vw,68px)'}}#articlePreviewContent{max-width:${thumbnail?'340px':'760px'};margin:0 auto;overflow-wrap:anywhere}img{max-width:100%;height:auto}pre{max-width:100%;overflow:auto;padding:${thumbnail?'7px':'14px'};background:#f4f1ed;border-radius:8px;white-space:pre-wrap}code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}table{max-width:100%;border-collapse:collapse}blockquote{margin-inline:0;padding-inline:16px;border-inline-start:3px solid #c8bdd3;color:#595260}span[leaf][data-article-editing="true"]{outline:2px solid #795b9b;outline-offset:2px;border-radius:2px;background:rgba(121,91,155,.08);cursor:text}${thumbnail?'html,body{font-size:14px;line-height:1.4}h1{font-size:19px!important;margin-block:0 6px!important}h2{font-size:16px!important;margin-block:0 5px!important}p{margin-block:0 5px!important}ul,ol{margin-block:3px!important;padding-inline-start:20px!important}#articlePreviewContent>*:first-child{margin-top:0!important}':''}
        </style></head><body><main id="articlePreviewContent">${content}</main></body></html>`;
    }

    function renderThemeChoices(){
        const root = $('#articleThemeChoices');
        if(!root) return;
        const entries=variantEntries();
        if(!entries.length){
            root.innerHTML=`<p class="article-theme-empty">${escapeHtml(L('暂无已保存的正文排版。新文章未指定主题时默认使用摸鱼绿。','No saved article layouts yet. New articles default to Moyu Green unless you choose a theme.'))}</p>`;
            return;
        }
        root.innerHTML = entries.map(([id,variant]) => {
            const usable=variant?.valid===true&&typeof variant?.body_html==='string'&&!!variant.body_html.trim();
            const current=String(state.selectedThemeId)===String(id)&&usable;
            const status=current?L('当前排版','Current layout'):usable?L('已保存排版','Saved layout'):L('无法预览','Unavailable');
            return `<button class="article-theme-choice" type="button" data-theme-id="${escapeHtml(id)}" data-ready="${usable?'true':'false'}" aria-pressed="${state.selectedThemeId===id?'true':'false'}" style="--article-theme-color:${escapeHtml(themeColor(id))}"><span class="article-theme-choice-swatch" aria-hidden="true"></span><span class="article-theme-choice-copy"><strong>${escapeHtml(themeLabel(id))}</strong><small>${escapeHtml(status)}</small></span><span class="article-theme-choice-state">${state.selectedThemeId===id?escapeHtml(L('已选','Selected')):''}</span></button>`;
        }).join('');
    }

    function renderArticle(){
        const article=state.article;
        const title=$('#articleTitle');
        const compareTab=$('#articleCompareTab');
        const themeNameNode=$('#articlePreviewThemeName');
        const meta=$('#articlePreviewMeta');
        const badge=$('#articlePreviewBadge');
        const historyNote=$('#articlePreviewHistoryNote');
        const frame=$('#articlePreviewFrame');
        const empty=$('#articlePreviewEmpty');
        const copyButton=$('#articleCopyButton');
        const exportButton=$('#articleExportButton');
        const selected=selectedVariant();
        const variant=selected?.variant||null;
        const html=variant?.body_html||'';
        if(title)title.textContent=L('文章创作','Article Writing');
        if(compareTab)compareTab.disabled=!article;
        document.title=L('文章创作','Article Writing');
        const titleText=currentTitle();
        const titleCopy=$('#articleCopyTitleButton');
        const titleChoices=$('#articleTitleChoices');
        const titleVariants=titleChoiceEntries(article);
        renderWritingFields();
        const titleSummary=$('#articleTitleSummaryValue');
        if(titleSummary)titleSummary.textContent=titleText||L('暂无标题','No title');
        if(titleCopy)titleCopy.disabled=!titleText||state.busyActions.has('copy-title');
        if(titleChoices)titleChoices.innerHTML=titleVariants.map(({id,item,ready,title})=>{
            const sourceNote=ready&&item.source_matches===false?L('历史标题','Historical title'):'';
            return `<button class="article-title-choice" type="button" data-title-variant-id="${escapeHtml(id)}" aria-pressed="${state.selectedTitleVariantId===id?'true':'false'}" ${ready?'':'disabled'}><span>${escapeHtml(title)}</span>${sourceNote?`<small>${escapeHtml(sourceNote)}</small>`:''}</button>`;
        }).join('');
        const titlePickerSummary=$('#articleTitleDetails > summary');
        if(titlePickerSummary)titlePickerSummary.setAttribute('aria-label',titleText?L(`当前标题：${titleText}。展开选择标题版本。`,`Current title: ${titleText}. Expand to choose a title version.`):L('暂无标题。展开选择标题版本。','No title is selected. Expand to choose a title version.'));
        renderCoverHistory();
        if(themeNameNode)themeNameNode.textContent=state.selectedThemeId?themeLabel(state.selectedThemeId):'—';
        if(meta)meta.textContent=article?`${L(`文章修订 ${article.revision}`,`Article revision ${article.revision}`)}${selected?.previewable&&!selected.current?` · ${L('排版未通过校验','Layout integrity check failed')}`:''}`:'';
        const previewable=!!selected?.previewable;
        if(badge){badge.textContent=selected?.previewable?(selected.current?L('当前排版','Current layout'):L('已保存排版','Saved layout')):L('尚无可用排版','No available layout');badge.dataset.ready=selected?.current&&selected.previewable?'true':'false';}
        if(historyNote){
            historyNote.hidden=!(selected?.previewable&&!selected.current);
            historyNote.textContent=L('此排版未通过完整性校验；可以查看，但不能复制或导出。请重新读取或选择其他已保存排版。','This layout did not pass its integrity check. You can view it, but cannot copy or export it. Reload or choose another saved layout.');
        }
        const previewKey=selected?.previewable?articlePreviewKey(state.selectedThemeId,selected.variant):'';
        if(selected?.unsafe){const message=selected.error?.message||L('此排版无法安全预览。','This layout cannot be previewed safely.');setStatus(message,message,'error');}
        if(frame){
            if(variant&&html&&previewKey){
                if(previewKey!==state.lastPreviewKey){frame.dataset.previewKey=previewKey;frame.dataset.loadedPreviewKey='';frame.dataset.previewKind=selected.current?'current':'historical';frame.srcdoc=previewDocument(html);state.lastPreviewKey=previewKey;}
                frame.hidden=false;
            }else{frame.removeAttribute('srcdoc');frame.hidden=true;frame.dataset.previewKey='';frame.dataset.loadedPreviewKey='';frame.dataset.previewKind='';state.lastPreviewKey='';}
        }
        if(empty){
            empty.hidden=!!(previewable&&previewKey);
            empty.textContent=selected?.error?.message||(selected?.unsafe?L('此排版包含不安全内容，已停止预览。可重新读取文章以确认最新版本。','This layout contains unsafe content, so its preview is blocked. Reload the article to check its status.'):
                selected?L('当前主题的已保存排版不可读取。可重新读取文章以确认状态。','The saved layout for this theme is unavailable. Reload the article to check its status.'):
                !variantEntries().length?L('当前文章还没有已保存的正文排版。','This article has no saved body layout yet.'):
                L('当前主题没有可读取的已保存排版。','No readable saved layout is available for this theme.'));
        }
        const currentPreviewReady=!!(selected?.current&&selected.previewable&&previewKey&&frame?.dataset.loadedPreviewKey===previewKey);
        const anyPreviewReady=!!(previewable&&previewKey&&frame?.dataset.loadedPreviewKey===previewKey);
        const compareMode=state.bodyView==='compare';
        const bodyBusy=state.busyActions.has('copy-article')||state.busyActions.has('export-html');
        if(copyButton){
            copyButton.hidden=compareMode;
            copyButton.disabled=compareMode||!currentPreviewReady||bodyBusy;
            copyButton.title=compareMode?L('切回单篇正文视图后可复制','Return to a single article view to copy'):L('复制当前文章正文','Copy the current article');
            copyButton.setAttribute('aria-label',copyButton.title);
            copyButton.removeAttribute('aria-describedby');
        }
        if(exportButton){
            exportButton.hidden=compareMode;
            exportButton.disabled=compareMode||!currentPreviewReady||bodyBusy;
            exportButton.title=compareMode?L('切回单篇正文视图后可导出','Return to a single article view to export'):L('导出当前文章正文','Export the current article');
            exportButton.setAttribute('aria-label',exportButton.title);
            exportButton.removeAttribute('aria-describedby');
        }
        const fullPreviewButton=$('#articleFullPreviewButton');
        if(fullPreviewButton){fullPreviewButton.hidden=compareMode;fullPreviewButton.disabled=compareMode||!anyPreviewReady;fullPreviewButton.title=compareMode?L('对比视图不支持完整预览','Full preview is unavailable in comparison view'):L('完整预览','Full preview');}
        renderThemeChoices();
        renderVersionLists();
        renderComparePanel();
    }

    function renderCoverHistory(){
        const root=$('#articleCoverHistory');
        const copyButton=$('#articleCopyCoverButton');
        const downloadButton=$('#articleDownloadCoverButton');
        const covers=channelCovers();
        const selected=currentCover();
        const currentPreview=$('#articleCurrentCoverPreview');
        const summaryImage=$('#articleCoverSummaryImage');
        const summaryEmpty=$('#articleCoverSummaryEmpty');
        const selectedIndex=selected?Math.max(0,covers.findIndex(cover=>String(cover.id)===String(selected.id))):-1;
        const selectedName=selected?coverDisplayName(selected,selectedIndex):'';
        if(currentPreview){
            currentPreview.hidden=!selected;
            currentPreview.dataset.coverPreviewId=selected?String(selected.id):'';
            currentPreview.title=selectedName?L(`放大预览：${selectedName}`,`Preview: ${selectedName}`):L('放大预览当前封面','Preview current cover');
            currentPreview.setAttribute('aria-label',currentPreview.title);
        }
        if(summaryImage){summaryImage.hidden=!selected;summaryImage.src=selected?.url||'';summaryImage.alt=selected?selectedName:'';}
        if(summaryEmpty){summaryEmpty.hidden=!!selected;summaryEmpty.textContent=L('暂未选择封面','No cover selected');}
        const active=activeVersion('cover');
        const coverMeta=$('#articleCoverVersionCurrentMeta');
        if(coverMeta)coverMeta.textContent=active?`${L('当前','Current')} · ${versionNumberLabel(active)}`:'';
        if(root&&state.versionLoadState==='ready'&&!versionsFor('cover').length)root.innerHTML=`<div class="article-version-empty">${escapeHtml(L('暂无保存的封面版本。','No saved cover versions yet.'))}</div>`;
        const coverBusy=state.busyActions.has('copy-cover')||state.busyActions.has('download-cover');
        if(copyButton)copyButton.disabled=!selected||coverBusy;
        if(downloadButton)downloadButton.disabled=!selected||coverBusy;
    }

    function openCoverLightbox(item,opener=null){
        const url=sameOriginUrl(item?.url);
        const dialog=$('#articleCoverLightbox');
        const image=$('#articleCoverLightboxImage');
        if(!dialog||!image||!url)return;
        state.coverPreviewOpener=opener||document.activeElement;
        dialog.dataset.coverId=String(item.id||'');
        image.src=url;
        const usable=channelCovers().filter(cover=>cover&&cover.valid===true&&/^image\//i.test(String(cover.mime||''))&&sameOriginUrl(cover.url));
        const index=usable.findIndex(cover=>String(cover.id)===String(item.id));
        const label=coverDisplayName(item,Math.max(0,index));
        image.alt=label;
        $('#articleCoverLightboxCaption').textContent=label;
        if(!dialog.open)dialog.showModal();
        $('#articleCoverLightboxClose')?.focus();
    }

    async function loadArticle({background=false,preserveSelection=false,allowPending=false}={}){
        if(!articleId){setStatus('文章项目 ID 缺失。','Article project ID is missing.','error');return false;}
        if(state.pendingSaves&&!background&&!allowPending){setStatus('正在保存当前选择，请稍后再读取。','Saving the current selection. Reload in a moment.');return false;}
        const sequence=++state.loadSequence;
        const selectionSequenceAtStart=state.selectionSequence;
        if(!background)setStatus('正在读取文章…','Loading article…','loading');
        try{
            const data=await api(`/api/studio/articles/${encodeURIComponent(articleId)}`);
            if(sequence!==state.loadSequence)return false;
            const article=data?.article;
            if(!article||String(article.project_id)!==articleId)throw new Error(L('文章项目不存在或无法读取。','This article project does not exist or could not be loaded.'));
            if(background&&state.pendingSaves){clearLoadingStatus();return false;}
            if(Number(article.revision||0)<state.revision){clearLoadingStatus();return false;}
            if(background&&state.article&&Number(article.revision||0)<=Number(state.article.revision||0)&&article.source_sha256===state.article.source_sha256){clearLoadingStatus();return false;}
            const keepLocal=preserveSelection||selectionSequenceAtStart!==state.selectionSequence;
            const local={theme:state.selectedThemeId,title:state.selectedTitleVariantId,cover:state.selectedCoverVariantId};
            const previousRevision=state.revision;
            state.article=article;state.revision=Number(article.revision||0);
            if(previousRevision!==state.revision){
                state.versionManifest=null;
                state.versionDetails.clear();
                state.versionLoadState='loading';
                invalidateHistoryLayoutPreviews();
            }
            if(!keepLocal){
                const savedThemes=variantEntries();
                state.selectedThemeId=article.selected_theme_id||(
                    savedThemes.some(([id])=>id==='moyu-green')?'moyu-green':savedThemes[0]?.[0]||'moyu-green'
                );
                state.selectedTitleVariantId=article.selected_title_variant_id||'';
                state.selectedCoverVariantId=article.selected_cover_variant_id||'';
                state.unsavedSelection=null;
            }else{
                state.selectedThemeId=local.theme;state.selectedTitleVariantId=local.title;state.selectedCoverVariantId=local.cover;
            }
            clearLoadingStatus();
            if(!background){if(state.statusTimer)clearTimeout(state.statusTimer);state.status=null;renderStatus();}
            else if(state.status?.kind==='success'){state.status=null;renderStatus();}
            renderArticle();
            void loadVersionManifest();
            return true;
        }catch(error){
            if(sequence!==state.loadSequence)return false;
            const message=error?.message||L('文章读取失败，请重试。','Could not load the article. Try again.');
            setStatus(message,message,'error');
            return false;
        }
    }

    function persistSelection(field,value,{force=false}={}){
        const definition={
            theme:{local:'selectedThemeId',localKey:'theme',payload:'selected_theme_id',zh:'排版选择已保存。',en:'Layout selection saved.'},
            title:{local:'selectedTitleVariantId',localKey:'title',payload:'selected_title_variant_id',zh:'标题版本已保存。',en:'Title selection saved.'},
            cover:{local:'selectedCoverVariantId',localKey:'cover',payload:'selected_cover_variant_id',zh:'封面选择已保存。',en:'Cover selection saved.'},
        }[field];
        if(!definition||!state.article||(!force&&state[definition.local]===value))return;
        state[definition.local]=value;
        const sequence=++state.selectionSequence;
        state.unsavedSelection={field,value};
        renderArticle();
        state.pendingSaves++;
        state.saveChain=state.saveChain.catch(()=>{}).then(async()=>{
            const response=await api(`/api/studio/articles/${encodeURIComponent(articleId)}`,{
                method:'PUT',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({expected_revision:state.revision,[definition.payload]:value}),
            });
            const updated=response?.article;
            if(updated?.project_id!==articleId||!Number.isFinite(Number(updated?.revision)))throw new Error(L('文章保存响应无效。','The article save response was invalid.'));
            const local={theme:state.selectedThemeId,title:state.selectedTitleVariantId,cover:state.selectedCoverVariantId};
            state.revision=Number(updated.revision);
            state.article={...state.article,...updated,revision:state.revision};
            state.article.selected_theme_id=local.theme;
            state.article.selected_title_variant_id=local.title;
            state.article.selected_cover_variant_id=local.cover;
            if(sequence===state.selectionSequence){
                const returned=updated[definition.payload];
                const canonical=Object.prototype.hasOwnProperty.call(updated,definition.payload)?String(returned||''):local[definition.localKey];
                state[definition.local]=canonical;
                state.article[definition.payload]=returned===undefined?canonical:(returned??null);
                state.unsavedSelection=null;
                invalidateHistoryLayoutPreviews();
                state.versionManifest=null;state.versionLoadState='loading';
                clearStatus();renderArticle();
                await loadVersionManifest();
            }
        }).catch(async error=>{
            if(sequence!==state.selectionSequence)return;
            if(error?.status===409){
                setStatus(L('文章已被更新。正在读取最新内容；当前选择仍是未保存草稿。','The article changed elsewhere. Loading the latest content; your selection remains an unsaved draft.'),'The article changed elsewhere. Loading the latest content; your selection remains an unsaved draft.','error',true);
                const reloaded=await loadArticle({preserveSelection:true,allowPending:true});
                if(sequence!==state.selectionSequence)return;
                const zh=reloaded?'文章已更新，当前选择仍是未保存草稿。':'文章已更新，但最新内容读取失败；当前选择仍是未保存草稿。';
                const en=reloaded?'The article was updated. Your selection remains an unsaved draft.':'The article was updated, but the latest content could not be loaded. Your selection remains an unsaved draft.';
                setStatus(zh,en,'error',true);
                return;
            }
            const message=error?.message||L('选择未保存，请重试。','The selection was not saved. Try again.');
            setStatus(message,message,'error',true);
        }).finally(()=>{
            state.pendingSaves=Math.max(0,state.pendingSaves-1);
            syncVersionRestoreButtons();
        });
    }

    async function selectTheme(id){
        for(const field of writingDrafts.keys())if(!await saveWritingField(field))return;
        if(Object.prototype.hasOwnProperty.call(state.article?.variants||{},id))persistSelection('theme',id);
    }
    function selectTitleVariant(id){
        const item=state.article?.title_variants?.[id];
        if(item?.valid===true&&typeof item.title==='string'&&item.title.trim()){
            const picker=$('#articleTitleDetails');if(picker)picker.open=false;
            persistSelection('title',id);
            $('#articleTitleDetails > summary')?.focus({preventScroll:true});
        }
    }
    function selectCoverVariant(id){
        const item=state.article?.cover_variants?.find(cover=>String(cover.id)===String(id));
        if(item?.valid===true&&sameOriginUrl(item.url))persistSelection('cover',id);
    }
    function retrySelection(){if(state.unsavedSelection)persistSelection(state.unsavedSelection.field,state.unsavedSelection.value,{force:true});}

    function textFromArticleRoot(root){
        if(!root) return '';
        return String(root.innerText || root.textContent || '').replace(/\u00a0/g,' ').trim();
    }

    function articleClipboardContent(){
        if(writingKind==='spoken'||state.bodyView==='compare')return null;
        const variant=currentVariant();
        const key=articlePreviewKey(state.selectedThemeId,variant);
        const doc = $('#articlePreviewFrame')?.contentDocument;
        const root = doc?.getElementById('articlePreviewContent');
        const frame=$('#articlePreviewFrame');
        if(!root||!variant||!key||frame?.dataset.previewKey!==key||frame?.dataset.loadedPreviewKey!==key)return null;
        try{validateArticleHtml(variant.body_html);}catch(e){return null;}
        return {html:variant.body_html.trim(),text:textFromArticleRoot(root),key};
    }

    function portableSnapshot(content){
        return {articleId:String(state.article?.project_id||articleId),themeId:state.selectedThemeId,key:content?.key||'',html:content?.html||''};
    }

    function assertPortableSnapshot(snapshot){
        const current=articleClipboardContent();
        if(!current||!snapshot||String(state.article?.project_id||articleId)!==snapshot.articleId
            ||state.selectedThemeId!==snapshot.themeId||current.key!==snapshot.key||current.html!==snapshot.html){
            const error=new Error('article version changed while preparing portable content');
            error.code='article-changed';
            throw error;
        }
        return current;
    }

    function portableImageSource(value){
        const raw=String(value||'').trim();
        if(/^data:image\//i.test(raw))return {kind:'embedded',value:raw};
        let url;
        try{url=new URL(raw,location.href);}catch(e){return {kind:'unsupported'};}
        if(url.username||url.password)return {kind:'unsupported'};
        if(url.protocol==='https:'&&url.origin!==location.origin)return {kind:'remote',value:url.href};
        if(url.origin!==location.origin||!['http:','https:'].includes(url.protocol))return {kind:'unsupported'};
        if(url.search||url.hash)return {kind:'unsupported'};
        const match=url.pathname.match(/^\/api\/(results|materials)\/([^/]+)$/i);
        if(!match)return {kind:'unsupported'};
        let id='';
        try{id=decodeURIComponent(match[2]);}catch(e){return {kind:'unsupported'};}
        if(!id||id==='.'||id==='..'||/[\\/\u0000]/.test(id))return {kind:'unsupported'};
        return {kind:'managed',value:url.href};
    }

    function readBlobAsDataUrl(blob,mime){
        return new Promise((resolve,reject)=>{
            const reader=new FileReader();
            reader.onerror=()=>reject(new Error('image data could not be encoded'));
            reader.onload=()=>typeof reader.result==='string'?resolve(reader.result):reject(new Error('image data could not be encoded'));
            reader.readAsDataURL(new Blob([blob],{type:mime}));
        });
    }

    function verifyEmbeddedImage(dataUrl){
        return new Promise((resolve,reject)=>{
            const image=new Image();
            const timer=setTimeout(()=>{image.onload=image.onerror=null;reject(new Error('image decode timed out'));},10000);
            image.onload=()=>{clearTimeout(timer);image.onload=image.onerror=null;image.naturalWidth>0&&image.naturalHeight>0?resolve(image):reject(new Error('image has no visible pixels'));};
            image.onerror=()=>{clearTimeout(timer);image.onload=image.onerror=null;reject(new Error('image could not be decoded'));};
            image.src=dataUrl;
        });
    }

    async function fetchPortableImage(url){
        const controller=new AbortController();
        const timeout=setTimeout(()=>controller.abort(),30000);
        let response,headerMime,blob;
        try{
            response=await fetch(url,{credentials:'same-origin',redirect:'error',signal:controller.signal});
            const finalSource=portableImageSource(response.url||url);
            if(!response.ok||finalSource.kind!=='managed'){
                const error=new Error('managed article image could not be read');error.code='article-image-fetch';throw error;
            }
            headerMime=String(response.headers.get('content-type')||'').split(';')[0].trim().toLowerCase();
            if(!/^image\/[a-z0-9.+-]+$/i.test(headerMime)){
                const error=new Error('managed article image response is not an image');error.code='article-image-invalid';throw error;
            }
            blob=await response.blob();
        }catch(e){
            if(e?.code)throw e;
            const error=new Error('managed article image could not be read');error.code='article-image-fetch';throw error;
        }finally{clearTimeout(timeout);}
        if(!blob.size){const error=new Error('managed article image is empty');error.code='article-image-invalid';throw error;}
        return readBlobAsDataUrl(blob,headerMime);
    }

    const COPY_IMAGE_BYTES = 1024 * 1024;

    // Read PNG chunks up to the first frame, so APNG animation is never flattened.
    function staticCopyFormat(bytes){
        if(bytes.startsWith('\xff\xd8\xff'))return 'image/jpeg';
        if(!bytes.startsWith('\x89PNG\r\n\x1a\n'))return null;
        for(let offset=8;offset+12<=bytes.length;){
            const type=bytes.slice(offset+4,offset+8);
            if(type==='acTL')return null;
            if(type==='IDAT')return 'image/png';
            const size=bytes.charCodeAt(offset)*0x1000000+(bytes.charCodeAt(offset+1)<<16)
                +(bytes.charCodeAt(offset+2)<<8)+bytes.charCodeAt(offset+3);
            offset+=12+size;
        }
        return null;
    }

    async function fitClipboardImage(dataUrl,image){
        const comma=dataUrl.indexOf(',');
        if(!/;base64$/i.test(dataUrl.slice(0,comma)))return dataUrl;
        const encoded=dataUrl.slice(comma+1);
        const padding=encoded.endsWith('==')?2:encoded.endsWith('=')?1:0;
        const byteLength=encoded.length*3/4-padding;
        if(byteLength<=COPY_IMAGE_BYTES)return dataUrl;
        const format=staticCopyFormat(atob(encoded));
        if(!format)return dataUrl;
        const canvas=document.createElement('canvas');
        const context=canvas.getContext('2d',{willReadFrequently:true});
        const encode=mime=>new Promise((resolve,reject)=>canvas.toBlob(
            blob=>blob?resolve(blob):reject(new Error('image encoding failed')),mime,0.9));
        const width=image.naturalWidth,height=image.naturalHeight;
        let scale=Math.min(1,8192/Math.max(width,height),Math.sqrt(8000000/(width*height)));
        let outputFormat=format;
        try{
            for(let pass=0;pass<12;pass++){
                canvas.width=Math.max(1,Math.round(width*scale));
                canvas.height=Math.max(1,Math.round(height*scale));
                context.imageSmoothingQuality='high';
                context.drawImage(image,0,0,canvas.width,canvas.height);
                let blob=await encode(outputFormat);
                if(pass===0 && format==='image/png' && blob.size>COPY_IMAGE_BYTES){
                    const pixels=context.getImageData(0,0,canvas.width,canvas.height).data;
                    let opaque=true;
                    for(let i=3;i<pixels.length;i+=4){
                        if(pixels[i]!==255){opaque=false;break;}
                    }
                    if(opaque){
                        outputFormat='image/jpeg';
                        blob=await encode(outputFormat);
                    }
                }
                if(blob.size<=COPY_IMAGE_BYTES)return readBlobAsDataUrl(blob,blob.type);
                scale*=Math.min(0.85,Math.sqrt(COPY_IMAGE_BYTES/blob.size)*0.95);
            }
            throw new Error('image exceeds clipboard size target');
        }finally{canvas.width=canvas.height=1;}
    }

    async function preparePortableContent(content,snapshot,action,onProgress){
        const parsed=new DOMParser().parseFromString(content.html,'text/html');
        try{validateArticleHtml(parsed.body.innerHTML);}catch(e){const error=new Error('article markup could not be validated for export');error.code='portable-markup';throw error;}
        const images=[...parsed.body.querySelectorAll('img')];
        const pictureSources=[...parsed.body.querySelectorAll('picture source[srcset]')];
        pictureSources.forEach(source=>source.remove());
        let prepared=0,optimized=0;
        for(let index=0;index<images.length;index++){
            assertPortableSnapshot(snapshot);
            const image=images[index];
            image.removeAttribute('srcset');
            image.removeAttribute('sizes');
            for(const attribute of [...image.attributes]){
                if(attribute.name.toLowerCase().startsWith('data-')&&/src/i.test(attribute.name))image.removeAttribute(attribute.name);
            }
            const source=portableImageSource(image.getAttribute('src'));
            if(!source.value){const error=new Error('article image does not have a portable source');error.code='portable-source';throw error;}
            if(source.kind==='managed'||source.kind==='embedded'){
                try{
                    const original=source.kind==='managed'?await fetchPortableImage(source.value):source.value;
                    const decoded=await verifyEmbeddedImage(original);
                    const portable=action==='copy'?await fitClipboardImage(original,decoded):original;
                    if(portable!==original)optimized++;
                    image.setAttribute('src',portable);
                }catch(cause){
                    const error=cause?.code==='article-image-fetch'||cause?.code==='article-image-invalid'
                        ?cause:new Error('article image could not be prepared');
                    if(!error.code)error.code='article-image-invalid';
                    error.imageLabel=image.getAttribute('alt')?.trim()||`#${index+1}`;
                    throw error;
                }
            }
            prepared++;
            onProgress?.(prepared,images.length);
        }
        assertPortableSnapshot(snapshot);
        return {...content,html:parsed.body.innerHTML,optimized};
    }

    function portableFailureMessage(error,action){
        const imageLabel=error?.imageLabel?`「${error.imageLabel}」`:(error?.imageIndex?` #${error.imageIndex}`:'');
        if(error?.code==='article-changed')return ['准备期间文章版本已变化，请重新复制或导出当前正文。','The article changed while it was being prepared. Copy or export the current version again.'];
        if(error?.code==='article-image-fetch'||error?.code==='article-image-invalid')return [`正文图片${imageLabel}读取或校验失败，未${action==='copy'?'复制':'导出'}；请检查素材是否仍可读取后重试。`,`Article image${imageLabel} could not be read or verified. Nothing was ${action==='copy'?'copied':'exported'}; check the media and try again.`];
        if(error?.code==='portable-source')return [`正文图片${imageLabel}含有无法安全携带的地址，未${action==='copy'?'复制':'导出'}；请确认图片引用的是文章共享素材或 HTTPS 图片。`,`Article image${imageLabel} uses an unsupported source. Nothing was ${action==='copy'?'copied':'exported'}; use a shared article asset or an HTTPS image.`];
        return ['正文内容准备失败，未'+(action==='copy'?'复制':'导出')+'；请重试。','The article could not be prepared. Nothing was '+(action==='copy'?'copied':'exported')+'; try again.'];
    }

    async function fallbackRichCopy(content){
        let holder = null;
        const onCopy = event => {
            try {
                event.clipboardData?.setData('text/html', content.html);
                event.clipboardData?.setData('text/plain', content.text);
                event.preventDefault();
            } catch(e) {}
        };
        try {
            holder = document.createElement('div');
            holder.contentEditable = 'true'; holder.tabIndex = -1; holder.setAttribute('aria-hidden','true');
            holder.innerHTML = content.html;
            Object.assign(holder.style,{position:'fixed',left:'-10000px',top:'0',width:'1px',height:'1px',overflow:'hidden'});
            document.body.appendChild(holder);
            document.addEventListener('copy', onCopy, true);
            const range=document.createRange();range.selectNodeContents(holder);
            const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
            holder.focus();
            return document.execCommand('copy');
        } catch(e){ return false; }
        finally {
            document.removeEventListener('copy', onCopy, true);
            window.getSelection()?.removeAllRanges();
            holder?.remove();
        }
    }

    async function copyCurrentArticle(){
        const content=articleClipboardContent();
        if(!content?.html || !content.text){setActionFeedback('articleCopyFeedback','当前排版没有可复制的正文。','The current layout has no article content to copy.','error');return;}
        if(!beginAction('copy-article','articleCopyButton','articleCopyFeedback','正在复制正文…','Copying article…'))return;
        const snapshot=portableSnapshot(content);
        let copied=false;
        try {
            const totalImages=(new DOMParser().parseFromString(content.html,'text/html')).querySelectorAll('img').length;
            if(totalImages)setActionFeedback('articleCopyFeedback',`正在准备图片 0/${totalImages}…`,`Preparing images 0/${totalImages}…`,'pending');
            const preparedPromise=preparePortableContent(content,snapshot,'copy',(done,total)=>setActionFeedback('articleCopyFeedback',`正在准备图片 ${done}/${total}…`,`Preparing images ${done}/${total}…`,'pending'));
            if(navigator.clipboard?.write && window.ClipboardItem){
                const htmlBlob=preparedPromise.then(prepared=>new Blob([prepared.html],{type:'text/html'}));
                htmlBlob.catch(()=>{});
                try{
                    const item=new ClipboardItem({
                        'text/html':htmlBlob,
                        'text/plain':new Blob([content.text],{type:'text/plain'}),
                    });
                    await navigator.clipboard.write([item]);copied=true;
                }catch(e){}
            }
            const prepared=await preparedPromise;
            assertPortableSnapshot(snapshot);
            if(!copied)copied=await fallbackRichCopy(prepared);
            if(copied){
                const zh=prepared.optimized?`正文已复制，已为粘贴压缩 ${prepared.optimized} 张大图。请在公众号中确认图片并保存草稿。`:'正文已复制。粘贴到公众号编辑器后，请检查图片显示与排版。';
                const en=prepared.optimized?`Article copied with ${prepared.optimized} large image(s) optimized. Check the images and save the draft in WeChat.`:'Article copied. Check image rendering and layout after pasting into the WeChat editor.';
                finishAction('copy-article','articleCopyButton','articleCopyFeedback',zh,en,'success');
            }else{
                finishAction('copy-article','articleCopyButton','articleCopyFeedback','正文复制失败，未写入剪贴板；请重试或导出 HTML。','Article copy failed; nothing was written to the clipboard. Try again or export HTML.','error');
            }
        }catch(error){
            const [zh,en]=portableFailureMessage(error,'copy');
            finishAction('copy-article','articleCopyButton','articleCopyFeedback',zh,en,'error');
        }
    }

    async function copyPlainText(text){
        const value=String(text??'');
        if(!value.trim())return false;
        let copied=false;
        try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(value);copied=true;}}catch(e){}
        if(!copied){
            let area=null;
            try{area=document.createElement('textarea');area.value=value;area.readOnly=true;area.style.position='fixed';area.style.left='-10000px';document.body.appendChild(area);area.select();copied=document.execCommand('copy');}
            catch(e){}
            finally{area?.remove();}
        }
        return copied;
    }

    function renderTitleCopyButton(button){
        const value=document.getElementById(button.dataset.copyTitle).value;
        button.disabled=!value.trim();
        const feedback=button.dataset.feedback;
        button.textContent=feedback==='copied'?L('已复制','Copied'):
            feedback==='failed'?L('复制失败，重试','Copy failed, retry'):L('复制标题','Copy title');
    }

    function selectElementForManualCopy(selector){
        try{
            const element=$(selector);
            if(!element)return false;
            const range=element.ownerDocument.createRange();range.selectNodeContents(element);
            const selection=element.ownerDocument.getSelection();selection.removeAllRanges();selection.addRange(range);
            return true;
        }catch(e){return false;}
    }

    async function copyCurrentTitle(){
        const title=currentTitle();
        if(!title){setActionFeedback('articleTitleFeedback','没有可复制的标题。','There is no title to copy.','error');return;}
        if(!beginAction('copy-title','articleCopyTitleButton','articleTitleFeedback','正在复制标题…','Copying title…'))return;
        let copied=false;
        try{copied=await copyPlainText(title);}catch(e){}
        if(copied)finishAction('copy-title','articleCopyTitleButton','articleTitleFeedback','标题已复制。','Title copied.','success');
        else{
            selectElementForManualCopy('#articleSelectedTitle');
            finishAction('copy-title','articleCopyTitleButton','articleTitleFeedback','标题复制失败，标题已选中，请手动复制。','Title copy failed. The title is selected; copy it manually.','error');
        }
    }

    async function copyCurrentCover(){
        const cover=currentCover();
        if(!cover){setActionFeedback('articleCoverStatus','没有可复制的封面图片。','There is no cover image to copy.','error');return;}
        if(!navigator.clipboard?.write||!window.ClipboardItem){
            setActionFeedback('articleCoverStatus','浏览器不支持直接复制图片，请使用“下载图片”。','This browser cannot copy images directly. Use Download image instead.','error');
            return;
        }
        if(!beginAction('copy-cover','articleCopyCoverButton','articleCoverStatus','正在准备复制封面…','Preparing cover image…'))return;
        let message=['无法复制此封面图片，请尝试下载。','Could not copy this cover image. Try downloading it.','error'];
        try{
            const response=await fetch(cover.url);
            if(!response.ok)throw new Error('image unavailable');
            const blob=await response.blob();
            const mime=String(cover.mime||blob.type||'').split(';')[0].toLowerCase();
            if(!mime.startsWith('image/')||!blob.type.startsWith('image/'))throw new Error('unsupported image');
            await navigator.clipboard.write([new ClipboardItem({[mime]:blob})]);
            message=['封面图片已复制。','Cover image copied.','success'];
        }catch(e){}
        finishAction('copy-cover','articleCopyCoverButton','articleCoverStatus',...message);
    }

    function downloadCurrentCover(){
        const cover=currentCover();
        if(!cover){setActionFeedback('articleCoverStatus','没有可下载的封面图片。','There is no cover image to download.','error');return;}
        if(!beginAction('download-cover','articleDownloadCoverButton','articleCoverStatus','正在启动下载…','Starting download…'))return;
        const filename=String(cover.name||`cover-${cover.id}`).replace(/[\\/:*?"<>|]+/g,'_').slice(0,100)||'cover';
        let link=null;
        try{
            link=document.createElement('a');link.href=cover.url;link.download=filename;link.rel='noopener';document.body.appendChild(link);link.click();
            finishAction('download-cover','articleDownloadCoverButton','articleCoverStatus',`已开始下载：${filename}`,`Download started: ${filename}`,'success');
        }catch(e){
            finishAction('download-cover','articleDownloadCoverButton','articleCoverStatus','下载未能启动，请重试。','The download could not be started. Try again.','error');
        }finally{link?.remove();}
    }

    function setFullPreview(open){
        const region=$('.article-preview-region');
        const button=$('#articleFullPreviewButton');
        const close=$('#articleFullPreviewClose');
        if(!region)return;
        region.classList.toggle('is-full-preview',!!open);
        button?.setAttribute('aria-pressed',open?'true':'false');
        if(close)close.hidden=!open;
        document.body.classList.toggle('article-full-preview-open',!!open);
        if(open)close?.focus();else button?.focus();
    }

    async function setArticleBodyView(view,focus=true){
        const next=view==='compare'?'compare':'preview';
        if(next==='compare'&&!state.article)return;
        if(next==='compare'&&$('.article-preview-region.is-full-preview'))setFullPreview(false);
        if(next!=='compare'&&state.bodyView==='compare'){
            const finished=await finishAllCompareEdits();
            if(finished.some(result=>result===false))return false;
        }
        if(next==='compare')ensureCompareInitialized();
        state.bodyView=next;
        const preview=next==='preview';
        const compare=next==='compare';
        const previewTab=$('#articlePreviewTab');
        const compareTab=$('#articleCompareTab');
        const previewPanel=$('#articlePreviewPanel');
        const comparePanel=$('#articleComparePanel');
        if(previewTab)previewTab.setAttribute('aria-selected',preview?'true':'false');
        if(compareTab)compareTab.setAttribute('aria-selected',compare?'true':'false');
        if(previewPanel)previewPanel.hidden=!preview;
        if(comparePanel)comparePanel.hidden=!compare;
        renderArticle();
        if(compare&&state.versionLoadState==='ready'&&state.versionManifest){
            reconcileInitializedComparePanes(state.versionManifest);
        }
        if(focus)(preview?previewTab:compareTab)?.focus();
        return true;
    }

    let railExpanded = false;
    function syncManagementDrawer(){
        const drawer=$('#articleManagementDrawer');
        if(!drawer)return;
        drawer.open=railExpanded && !window.matchMedia('(max-width: 850px)').matches;
        $('#articleRailToggle').setAttribute('aria-expanded',String(drawer.open));
    }

    async function exportHtml(){
        const content=articleClipboardContent();
        if(!content?.html){setActionFeedback('articleCopyFeedback','当前排版不可用，不能导出。','The current layout is unavailable and cannot be exported.','error');return;}
        if(!beginAction('export-html','articleExportButton','articleCopyFeedback','正在准备 HTML 下载…','Preparing HTML download…'))return;
        const snapshot=portableSnapshot(content);
        let url='',link=null;
        try{
            const totalImages=(new DOMParser().parseFromString(content.html,'text/html')).querySelectorAll('img').length;
            if(totalImages)setActionFeedback('articleCopyFeedback',`正在准备图片 0/${totalImages}…`,`Preparing images 0/${totalImages}…`,'pending');
            const prepared=await preparePortableContent(content,snapshot,'export',(done,total)=>setActionFeedback('articleCopyFeedback',`正在准备图片 ${done}/${total}…`,`Preparing images ${done}/${total}…`,'pending'));
            assertPortableSnapshot(snapshot);
            const name=(themeLabel(state.selectedThemeId)||state.article?.title||'article').replace(/[\\/:*?"<>|]+/g,'_').slice(0,80);
            const html=`<!doctype html><html lang="${isEnglish()?'en':'zh-CN'}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escapeHtml(state.article?.title||'')}</title></head><body>${prepared.html}</body></html>`;
            url=URL.createObjectURL(new Blob([html],{type:'text/html;charset=utf-8'}));
            link=document.createElement('a');link.href=url;link.download=`${name}.html`;document.body.appendChild(link);link.click();
            setTimeout(()=>URL.revokeObjectURL(url),1200);
            finishAction('export-html','articleExportButton','articleCopyFeedback',`已开始下载：${name}.html`,`Download started: ${name}.html`,'success');
        }catch(e){
            if(url)URL.revokeObjectURL(url);
            const [zh,en]=portableFailureMessage(e,'export');
            finishAction('export-html','articleExportButton','articleCopyFeedback',e?.code==='article-image-fetch'||e?.code==='article-image-invalid'||e?.code==='portable-source'||e?.code==='article-changed'?zh:'HTML 导出未能启动，请重试。',e?.code==='article-image-fetch'||e?.code==='article-image-invalid'||e?.code==='portable-source'||e?.code==='article-changed'?en:'The HTML export could not be started. Try again.','error');
        }finally{link?.remove();}
    }

    function applyLanguage(){
        const en=isEnglish();
        document.documentElement.lang=en?'en':'zh-CN';
        $('#articleTitle').textContent=en?'Article Writing':'文章创作';
        $('#wechatKind').textContent=L('公众号文章','WeChat article');
        $('#spokenKind').textContent=L('口播稿子','Narration script');
        $('#spokenRead').textContent=L('朗读模式','Reading mode');
        $('#spokenVoice').textContent=L('配音模式','Voice-over mode');
        $('#spokenFromFile').textContent=L('导入文本','Import text file');
        for(const label of document.querySelectorAll('[data-title-label]')){
            label.textContent=L(label.dataset.zh,label.dataset.en);
        }
        $('#articleSelectedTitle').setAttribute('aria-label',L('公众号文章标题','WeChat article title'));
        $('#spokenText').setAttribute('aria-label',L('朗读原稿','Reading manuscript'));
        $('#spokenText').placeholder=L('在这里写或粘贴口播稿，可保留朗读标注。','Write or paste the narration script with its reading cues.');
        $('#spokenVoiceText').setAttribute('aria-label',L('配音净稿','Voice-over text'));
        $('#spokenVoiceText').placeholder=L('在这里编辑配音文字，修改会同步到朗读稿。','Edit the voice-over text here. Changes also update the reading manuscript.');
        $('[data-writing-discard]').textContent=L('采用已保存内容','Use saved text');
        $('#articleLayoutsTitle').textContent=en?'Theme':'主题';
        $('#articleLayoutHint').textContent=en?'Select a layout to preview, copy or export.':'选中排版后，可预览、复制或导出正文。';
        $('#articlePreviewFrame').title=en?'Article preview':'文章正文预览';
        $('#articleCopyButton span').textContent=en?'Copy article':'复制正文';
        $('#articleExportButton span').textContent=en?'Export':'导出';
        $('#articleRefreshButton').title=en?'Reload article':'重新读取文章';
        $('#articleRefreshButton').setAttribute('aria-label',$('#articleRefreshButton').title);
        $('#articleLanguageButton').textContent=en?'EN':'中';
        $('#articleLanguageButton').title=en?'Switch language':'切换语言';
        $('#articleLanguageButton').setAttribute('aria-label',$('#articleLanguageButton').title);
        $('#articleThemeButton').title=en?'Switch theme':'切换主题';
        $('#articleThemeButton').setAttribute('aria-label',$('#articleThemeButton').title);
        $('#articlePreviewTab').textContent=en?'Layout preview':'排版预览';
        $('#articleCompareTab').textContent=en?'Compare body':'正文对比';
        $('#articleManagementSummary').textContent=en?'Article management and history':'文章管理与历史';
        const railButton=$('#articleRailToggle');
        railButton.title=en?'Toggle management sidebar':'收起或展开管理栏';
        railButton.setAttribute('aria-label',railButton.title);
        $('.article-jumps').setAttribute('aria-label',en?'Manage sections':'管理内容');
        $('#articleAllSections').textContent=en?'All':'全部';
        const labels=en?['Title','Cover','Body','Layout']:['标题','封面','正文','排版'];
        const dock=$('.article-dock');
        dock.setAttribute('aria-label',$('#articleManagementSummary').textContent);
        document.querySelectorAll('[data-jump]').forEach((button,index)=>{
            button.textContent=labels[index];
            dock.children[index].querySelector('span').textContent=labels[index];
            dock.children[index].title=labels[index];
        });
        $('#articlePhoneWidth span').textContent=en?'Phone width':'手机宽度';
        $('#articlePhoneWidth').title=en?'Limit preview to 390 px. Export is unchanged.':'仅将预览收至 390 像素宽，不改变导出内容';
        $('#articleRevisionSummary').textContent=en?'Details':'详情';
        $('#articleTitleHistoryHeading').textContent=en?'Title history':'标题历史';
        $('#articleCoverCurrentHeading').textContent=en?'Cover':'封面';
        $('#articleCoverSectionHeading').textContent=en?'Cover history':'封面历史';
        $('#articleBodyVersionsHeading').textContent=en?'Body':'正文';
        $('#articleBodyHistoryHeading').textContent=en?'Body history':'正文历史';
        $('#articleTitleHistory').setAttribute('aria-label',en?'Title history':'标题历史');
        $('#articleCoverHistory').setAttribute('aria-label',en?'Cover history':'封面历史');
        $('#articleBodyHistory').setAttribute('aria-label',en?'Body history':'正文历史');
        $('#articleImageNote').textContent=en?'After pasting, check how images and layout appear in the WeChat editor.':'复制后请在公众号编辑器中检查图片显示与样式。';
        $('#articleBodySectionHeading').textContent=en?'Body':'正文';
        $('#articleCompareHistory span').textContent=en?'Browse versions':'查看正文历史';
        $('#spokenPublishHeading').textContent=en?'Platform titles and synopsis':'平台标题与简介';
        $('#articleCopyTitleButton span').textContent=en?'Copy title':'复制标题';
        $('#articleCopyCoverButton span').textContent=en?'Copy image':'复制图片';
        $('#articleDownloadCoverButton span').textContent=en?'Download image':'下载图片';
        $('#articleFullPreviewButton span').textContent=en?'Full preview':'完整预览';
        $('#articleFullPreviewClose').title=en?'Close full preview':'关闭完整预览';
        $('#articleFullPreviewClose').setAttribute('aria-label',$('#articleFullPreviewClose').title);
        $('#articleCoverHint').textContent=en?'Click the image to preview. Copy or download the selected cover.':'点击图片可放大预览；当前选择的封面可复制或下载。';
        $('#articleCoverLightboxClose').setAttribute('aria-label',en?'Close image preview':'关闭图片预览');
        $('#articleCoverLightboxTitle').textContent=en?'Cover preview':'封面预览';
        $('#articleCoverLightboxHint').textContent=en?'Click outside or press Escape to close.':'点击空白处或按 Esc 关闭。';
        setArticleBodyView(state.bodyView,false);
        renderStatus();
        ['articleTitleFeedback','articleCoverStatus','articleCopyFeedback'].forEach(renderActionFeedback);
        renderArticle();
    }

    function savedWritingValue(article,field){
        if(field.startsWith('spokenTitle/'))return article?.spoken_platform_titles?.[field.split('/')[1]]??'';
        if(field.startsWith('spokenCover/'))return article?.selected_spoken_covers?.[field.split('/')[1]]||'';
        if(field==='title'){
            const selected=article?.title_variants?.[article.selected_title_variant_id];
            return selected?.valid && selected.title?.trim() || article?.title || '';
        }
        return article?.[field]??'';
    }

    function renderSpokenTitlePicker(picker){
        const platform=picker.dataset.titlePlatform, field='spokenTitle/'+platform;
        const current=savedWritingValue(state.article,field);
        const entries=new Map();
        for(const {label} of spokenTitleVersions(field)){
            if(!entries.has(label.trim()))entries.set(label.trim(),label);
        }
        if(current.trim()&&!entries.has(current.trim()))entries.set(current.trim(),current);
        const summary=picker.querySelector('summary'), platformLabel=$('#label-'+platform).textContent;
        summary.setAttribute('aria-label',L(`选择${platformLabel}标题`,`Choose a title for ${platformLabel}`));
        const choices=picker.querySelector('.article-title-choices');
        const markup=[...entries.values()].map(title=>
            `<button type="button" class="article-title-choice" value="${escapeHtml(title)}">${escapeHtml(title)}</button>`
        ).join('')||`<p>${L('暂无标题候选','No title options yet')}</p>`;
        if(choices.dataset.rendered!==markup){
            const panel=choices.parentElement, scrollTop=panel.scrollTop;
            const focused=choices.contains(document.activeElement)?document.activeElement.value:null;
            choices.innerHTML=markup;
            choices.dataset.rendered=markup;
            if(focused!==null){
                const replacement=[...choices.querySelectorAll('button')].find(button=>button.value===focused);
                (replacement||summary).focus({preventScroll:true});
            }
            panel.scrollTop=scrollTop;
        }
        for(const button of choices.querySelectorAll('button')){
            button.setAttribute('aria-pressed',String(button.value.trim()===current.trim()));
        }
    }

    function renderWritingFields(){
        const spoken=writingKind==='spoken', voice=spokenMode==='voice';
        $('.article-body-section').hidden=spoken;
        $('#spokenPanel').hidden=!spoken;
        $('#spokenCoverRatios').hidden=!spoken;
        $('#wechatCoverRatio').hidden=spoken;
        $('#legacySpokenDownload').hidden=!state.article?.legacy_spoken_text;
        $('#legacySpokenDownload').textContent=L('下载原独立口播稿','Download earlier standalone script');
        $('#spokenCoverRatios').setAttribute('aria-label',L('口播封面尺寸','Narration cover ratio'));
        $('#articleCurrentCoverPreview').style.setProperty('--article-cover-ratio',(spoken?spokenCoverRatio:'21:9').replace(':',' / '));
        for(const button of document.querySelectorAll('[data-cover-ratio]'))button.setAttribute('aria-pressed',String(button.dataset.coverRatio===spokenCoverRatio));
        for(const [id,active] of [['wechatKind',!spoken],['spokenKind',spoken],['spokenRead',!voice],['spokenVoice',voice]]){
            $('#'+id).setAttribute('aria-pressed',String(active));
        }
        for(const el of document.querySelectorAll('[data-writing-field]')){
            const field=el.dataset.writingField;
            const value=writingDrafts.get(field)?.value??(field==='title'?currentTitle()||'':savedWritingValue(state.article,field));
            const prop=field==='title'?'textContent':'value';
            if(el[prop]!==value)el[prop]=value;
            if(field==='title'){
                const editable=state.article?'plaintext-only':'false';
                if(el.contentEditable!==editable)el.contentEditable=editable;
            }
            else el.disabled=!state.article;
        }
        for(const picker of document.querySelectorAll('.spoken-title-picker')){
            if(spoken)renderSpokenTitlePicker(picker);
            else picker.open=false;
        }
        for(const button of document.querySelectorAll('[data-copy-title]'))renderTitleCopyButton(button);
        $('#spokenText').hidden=voice;
        $('#spokenVoiceText').hidden=!voice;
        $('#spokenImports').hidden=voice||Boolean($('#spokenText').value);
        $('#spokenFromFile').disabled=!state.article;
        const issue=[...writingDrafts.values()].find(d=>d.message);
        const box=$('#writingIssue');
        box.hidden=!issue;
        if(issue){
            box.querySelector('span').textContent=issue.message;
            box.dataset.field=issue.field;
            box.querySelector('[data-writing-discard]').hidden=issue.remote===undefined;
            box.querySelector('[data-writing-retry]').textContent=issue.remote===undefined?L('重试保存','Retry save'):L('保存我的修改','Save my edit');
        }
    }

    function changeWritingField(field,value){
        const existing=writingDrafts.get(field);
        if(existing){existing.value=value;return;}
        writingDrafts.set(field,{field,value,base:savedWritingValue(state.article,field),bodyId:state.article?.body_version_id});
    }

    async function saveWritingField(field){
        const draft=writingDrafts.get(field);
        if(!draft)return true;
        if(draft.pending)return draft.pending;
        if(draft.remote!==undefined)return false;
        state.pendingSaves++;
        const run=async()=>{
            while(writingDrafts.get(field)===draft){
                const value=draft.value;
                const [group,key]=field.split('/');
                let patch={[field]:value};
                if(group==='spokenTitle')patch={spoken_platform_titles:{[key]:value}};
                if(group==='spokenCover')patch={selected_spoken_covers:{[key]:value}};
                if(field==='spoken_voice_text' && draft.edges){
                    const {prefix,suffix}=draft.edges;
                    const codePoints=end=>Array.from(draft.base.slice(0,end)).length;
                    patch.spoken_edit_span=[codePoints(prefix),codePoints(draft.base.length-suffix)];
                }
                if(field==='title' && (!value.trim()||value.length>240))throw new Error(L('标题须为 1 至 240 个字符。','Enter a title of 1 to 240 characters.'));
                const path='/api/studio/articles/'+encodeURIComponent(articleId);
                const {article:latest}=await api(path);
                const remote=savedWritingValue(latest,field);
                const versionChanged=['spoken_text','spoken_voice_text'].includes(field) && draft.bodyId!==latest.body_version_id;
                if(versionChanged || (remote!==draft.base && remote!==value)){
                    draft.remote=remote;
                    draft.remoteBodyId=latest.body_version_id;
                    throw new Error((versionChanged?L('已采用另一正文版本。保存本页修改将应用到当前版本，其文字为','The adopted version changed. Saving your edit will apply it to the currently selected version, whose text is'):L('同一处内容已有更新。本页草稿保留。已保存的内容为','This field changed. Your draft is retained. The saved value is'))+'\n'+remote);
                }
                let result=latest;
                if(remote!==value){
                    try{
                        result=(await api(path,{method:'PUT',headers:{'Content-Type':'application/json'},
                            body:JSON.stringify({expected_revision:latest.revision,...patch})})).article;
                    }catch(error){
                        if(error.status===409 && error.detail?.article?.revision>latest.revision)continue;
                        throw error;
                    }
                }
                draft.base=savedWritingValue(result,field);
                draft.bodyId=result.body_version_id;
                draft.edges=null;
                if(draft.value===value)writingDrafts.delete(field);
                if(result.revision>=state.revision){
                    state.article=result;state.revision=result.revision;
                    if(!state.unsavedSelection){
                        state.selectedTitleVariantId=result.selected_title_variant_id||'';
                        state.selectedCoverVariantId=result.selected_cover_variant_id||'';
                        state.selectedThemeId=result.selected_theme_id||state.selectedThemeId;
                    }
                    state.loadSequence++;
                    state.versionDetails.clear();
                    renderArticle();
                    await loadVersionManifest();
                }
            }
            return true;
        };
        draft.pending=state.saveChain.catch(()=>{}).then(run).catch(error=>{
            draft.message=error.message||L('保存失败，草稿保留在本页。','Save failed. Your draft is on this page.');
            return false;
        }).finally(()=>{
            draft.pending=null;
            state.pendingSaves--;
            renderWritingFields();
            syncVersionRestoreButtons();
        });
        state.saveChain=draft.pending;
        return draft.pending;
    }

    async function switchWritingView(kind,mode){
        for(const field of writingDrafts.keys())if(!await saveWritingField(field))return;
        if(kind==='spoken' && state.bodyView==='compare' && !await setArticleBodyView('preview',false))return;
        writingKind=kind;spokenMode=mode;
        renderArticle();
    }

    function focusSpokenTitle(field){
        if(spokenTitleField===field)return;
        spokenTitleField=field;
        renderVersionLists();
    }

    function bindWritingFields(){
        $('#spokenCoverRatios').onclick=event=>{
            const button=event.target.closest('[data-cover-ratio]');
            if(button){spokenCoverRatio=button.dataset.coverRatio;renderArticle();}
        };
        $('#legacySpokenDownload').onclick=()=>{
            const url=URL.createObjectURL(new Blob([state.article.legacy_spoken_text],{type:'text/plain;charset=utf-8'}));
            const link=document.createElement('a');link.href=url;link.download='原独立口播稿.txt';link.click();
            setTimeout(()=>URL.revokeObjectURL(url),1000);
        };
        $('#wechatKind').onclick=()=>switchWritingView('wechat','read');
        $('#spokenKind').onclick=()=>switchWritingView('spoken','read');
        $('#spokenRead').onclick=()=>switchWritingView('spoken','read');
        $('#spokenVoice').onclick=()=>switchWritingView('spoken','voice');
        for(const picker of document.querySelectorAll('.spoken-title-picker')){
            const platform=picker.dataset.titlePlatform, field='spokenTitle/'+platform;
            const summary=picker.querySelector('summary'), input=$('#title-'+platform);
            summary.addEventListener('focus',()=>focusSpokenTitle(field));
            picker.addEventListener('keydown',event=>{
                if(event.key!=='Escape'||!picker.open)return;
                event.preventDefault();
                picker.open=false;
                summary.focus({preventScroll:true});
            });
            picker.addEventListener('click',async event=>{
                const option=event.target.closest('.article-title-choice');
                if(!option)return;
                picker.open=false;
                summary.focus({preventScroll:true});
                const current=input.value, title=option.value;
                if(current===title||!await saveWritingField(field)||input.value!==current)return;
                input.value=title;
                input.dispatchEvent(new Event('input'));
                await saveWritingField(field);
            });
        }
        document.addEventListener('pointerdown',event=>{
            const picker=$('.spoken-title-picker[open]');
            if(picker&&!picker.contains(event.target))picker.open=false;
        });
        for(const button of document.querySelectorAll('[data-copy-title]')){
            const input=document.getElementById(button.dataset.copyTitle);
            let sequence=0;
            let timer;
            input.addEventListener('input',()=>{
                sequence++;
                clearTimeout(timer);
                delete button.dataset.feedback;
                renderTitleCopyButton(button);
            });
            button.addEventListener('click',async()=>{
                const attempt=++sequence;
                clearTimeout(timer);
                const copied=await copyPlainText(input.value);
                if(sequence!==attempt)return;
                button.dataset.feedback=copied?'copied':'failed';
                renderTitleCopyButton(button);
                timer=setTimeout(()=>{
                    delete button.dataset.feedback;
                    renderTitleCopyButton(button);
                },2000);
            });
        }
        for(const el of document.querySelectorAll('[data-writing-field]')){
            const field=el.dataset.writingField;
            const isSpokenTitle=field.startsWith('spokenTitle/');
            if(isSpokenTitle)el.addEventListener('focus',()=>focusSpokenTitle(field));
            let selection;
            if(field==='spoken_voice_text')el.addEventListener('beforeinput',()=>{
                selection={text:el.value,start:el.selectionStart,end:el.selectionEnd};
            });
            el.addEventListener('input',()=>{
                const previous=writingDrafts.get(field);
                const before=previous?.value??savedWritingValue(state.article,field);
                changeWritingField(field,field==='title'?el.textContent:el.value);
                if(field!=='spoken_voice_text')return;
                const draft=writingDrafts.get(field);
                if(selection && selection.text===before && (!previous || draft.edges)){
                    // Preserve which occurrence was edited when identical words have different cues.
                    const prefix=Math.min(selection.start,el.selectionStart);
                    const suffix=Math.min(before.length-selection.end,el.value.length-el.selectionEnd);
                    const valid=el.value.startsWith(before.slice(0,prefix)) && el.value.endsWith(before.slice(before.length-suffix));
                    draft.edges=valid?{prefix:Math.min(prefix,draft.edges?.prefix??prefix),suffix:Math.min(suffix,draft.edges?.suffix??suffix)}:null;
                }else draft.edges=null;
                selection=null;
            });
            el.addEventListener('blur',()=>{void saveWritingField(field);});
            if(field==='title'||isSpokenTitle)el.addEventListener('keydown',event=>{
                if(event.key==='Enter'&&!event.isComposing){event.preventDefault();el.blur();}
            });
        }
        $('#writingIssue').addEventListener('click',async event=>{
            const field=$('#writingIssue').dataset.field,draft=writingDrafts.get(field);
            if(!draft)return;
            if(event.target.closest('[data-writing-retry]')){
                if(draft.remote!==undefined){draft.base=draft.remote;draft.bodyId=draft.remoteBodyId;draft.edges=null;delete draft.remote;}
                draft.message='';await saveWritingField(field);
            }else if(event.target.closest('[data-writing-discard]')){
                if(await loadArticle({allowPending:true})){writingDrafts.delete(field);renderWritingFields();}
            }
        });
        async function importText(value){
            if(!value||$('#spokenText').value||writingKind!=='spoken'||spokenMode!=='read')return;
            changeWritingField('spoken_text',value);renderWritingFields();
            await saveWritingField('spoken_text');
        }
        $('#spokenFromFile').onclick=()=>$('#spokenFile').click();
        $('#spokenFile').onchange=async event=>{
            const file=event.target.files[0];
            event.target.value='';
            if(!file)return;
            if(file.size>2*1024*1024){setStatus('口播文本文件上限为 2 MiB。','The narration file limit is 2 MiB.','error');return;}
            const base=state.revision;
            try{
                const value=await file.text();
                if(state.revision===base)await importText(value);
                else setStatus('文章在读取文件期间已更新，请重新选择文本。','The project changed while reading the file. Please select it again.','error');
            }catch(error){setStatus(error.message,error.message,'error');}
        };
    }

    function bindEvents(){
        bindWritingFields();
        $('#articleThemeChoices')?.addEventListener('click',event=>{
            const button=event.target.closest('[data-theme-id]');
            if(button) selectTheme(button.dataset.themeId);
        });
        $('#articleTitleChoices')?.addEventListener('click',event=>{
            const button=event.target.closest('[data-title-variant-id]');if(button)selectTitleVariant(button.dataset.titleVariantId);
        });
        $('.article-workspace')?.addEventListener('click',event=>{
            const editAction=event.target.closest('[data-compare-edit-action]');
            if(editAction){
                const lane=editAction.dataset.compareEditLane;
                if(editAction.dataset.compareEditAction==='server')void viewServerCompareBody(lane);
                else if(editAction.dataset.compareEditAction==='draft')void restoreLocalCompareDraft(lane);
                else if(editAction.dataset.compareEditAction==='apply')void applyLocalCompareDraft(lane);
                return;
            }
            const editRetry=event.target.closest('[data-compare-edit-retry]');
            if(editRetry){retryCompareEdit(editRetry.dataset.compareEditRetry);return;}
            const retry=event.target.closest('[data-retry-versions]');
            if(retry){void loadVersionManifest();return;}
            const compareSelect=event.target.closest('[data-compare-select]');
            if(compareSelect){selectCompareTarget(compareSelect.dataset.compareSelect);return;}
            const compareLane=event.target.closest('[data-compare-lane]');
            if(compareLane){selectCompareTarget(compareLane.dataset.compareLane);return;}
            const restore=event.target.closest('[data-restore-kind][data-version-id]');
            if(restore){
                if(!restore.disabled){
                    if(restore.dataset.restoreKind==='body'&&state.bodyView==='compare')void compareBodyVersion(restore.dataset.versionId);
                    else void restoreArticleVersion(restore.dataset.restoreKind,restore.dataset.versionId);
                }
                return;
            }
        });
        $('#articleCurrentCoverPreview')?.addEventListener('click',event=>{const item=currentCover();if(item)openCoverLightbox(item,event.currentTarget);});
        $('[data-article-status]')?.addEventListener('click',event=>{if(event.target.closest('#articleRetrySelectionButton'))retrySelection();});
        $('#articleCopyButton')?.addEventListener('click',copyCurrentArticle);
        $('#articleCopyTitleButton')?.addEventListener('click',copyCurrentTitle);
        $('#articleCopyCoverButton')?.addEventListener('click',copyCurrentCover);
        $('#articleDownloadCoverButton')?.addEventListener('click',downloadCurrentCover);
        $('#articleExportButton')?.addEventListener('click',exportHtml);
        $('#articleFullPreviewButton')?.addEventListener('click',()=>{setArticleBodyView('preview',false);setFullPreview(true);});
        $('#articleFullPreviewClose')?.addEventListener('click',()=>setFullPreview(false));
        $('#articleBodyViewTabs')?.addEventListener('click',event=>{
            const tab=event.target.closest('[role="tab"]');
            if(tab?.id==='articlePreviewTab')setArticleBodyView('preview',false);
            if(tab?.id==='articleCompareTab'){
                if($('.article-preview-region.is-full-preview'))setFullPreview(false);
                setArticleBodyView('compare',true);
            }
        });
        $('#articleBodyViewTabs')?.addEventListener('keydown',event=>{
            if(event.key!=='ArrowLeft'&&event.key!=='ArrowRight')return;
            const views=['preview','compare'];
            const current=views.indexOf(state.bodyView);
            const delta=event.key==='ArrowRight'?1:-1;
            const next=views[(Math.max(0,current)+delta+views.length)%views.length];
            event.preventDefault();setArticleBodyView(next,true);
        });
        $('#articleBodyHistoryDetails')?.addEventListener('toggle',()=>{
            const history=$('#articleBodyHistory');
            if($('#articleBodyHistoryDetails')?.open&&isLayoutHistoryView())observeLayoutPreviews(history);
            else{state.layoutPreviewObserver?.disconnect();state.layoutPreviewObserver=null;}
        });
        $('#articleCoverLightboxClose')?.addEventListener('click',()=>$('#articleCoverLightbox')?.close());
        $('#articleCoverLightbox')?.addEventListener('click',event=>{if(event.target===event.currentTarget)event.currentTarget.close();});
        $('#articleCoverLightbox')?.addEventListener('close',()=>{
            const opener=state.coverPreviewOpener;
            state.coverPreviewOpener=null;
            if(opener?.isConnected){opener.focus();return;}
            const coverId=$('#articleCoverLightbox')?.dataset.coverId||'';
            [...document.querySelectorAll('[data-cover-preview-id]')].find(button=>String(button.dataset.coverPreviewId)===coverId)?.focus();
        });
        $('#articleRefreshButton')?.addEventListener('click',()=>loadArticle());
        $('#articleCompareScrollToggle')?.addEventListener('click',toggleCompareScrollLink);
        $('#articleLanguageButton')?.addEventListener('click',()=>window.StudioI18n?.toggle?.());
        $('#articleThemeButton')?.addEventListener('click',()=>{
            const appearance=window.StudioTheme?.get?.()||'light';
            window.StudioTheme?.set?.(appearance==='dark'?'light':'dark');
        });
        $('#articlePreviewFrame')?.addEventListener('load',()=>{
            const frame=$('#articlePreviewFrame');
            const key=frame?.dataset.previewKey||'';
            if(!key)return;
            try{if(frame.contentDocument?.getElementById('articlePreviewContent')){frame.dataset.loadedPreviewKey=key;renderArticle();}}catch(e){}
        });
        [['left','#articleCompareLeftFrame'],['right','#articleCompareRightFrame']].forEach(([lane,selector])=>{
            $(selector)?.addEventListener('load',()=>{
                const frame=$(selector);
                const entry=state.comparePanes[lane].entry;
                const key=frame?.dataset.compareKey||'';
                if(!frame||!key||entry?.key!==key)return;
                try{
                    const binding=bindCompareScrollDocument(lane,frame,key);
                    if(!binding)return;
                }catch(error){
                    state.comparePanes[lane].error=L('此排版无法在安全预览中打开。','This layout could not be opened in the safe preview.');
                    clearCompareScrollBinding(lane);
                    renderComparePane(lane);
                }
            });
        });
        document.addEventListener('keydown',event=>{if(event.key==='Escape'&&$('.article-preview-region.is-full-preview')){event.preventDefault();setFullPreview(false);}});
        window.addEventListener('studio-lang-change',applyLanguage);

        window.addEventListener('message',event=>{
            if(event.origin!==location.origin||event.source!==window.parent)return;
            if(event.data?.type==='studio-lang'&&event.data.lang)window.StudioI18n?.set?.(event.data.lang);
            if(event.data?.type==='studio-theme')window.StudioTheme?.applyPreference?.(event.data.preference);
        });
        window.addEventListener('focus',()=>loadArticle({background:true}));
        window.addEventListener('beforeunload',event=>{
            if(!state.compareEditDraftDurabilityPending.size&&!writingDrafts.size)return;
            event.preventDefault();event.returnValue='';
        });
        document.addEventListener('visibilitychange',()=>{if(document.hidden)void finishAllCompareEdits();else loadArticle({background:true});});
        window.addEventListener('blur',()=>{
            void finishAllCompareEdits();
            for(const field of writingDrafts.keys())void saveWritingField(field);
        });
        window.addEventListener('pagehide',()=>{void finishAllCompareEdits();});
        const managementMedia=window.matchMedia('(max-width: 850px)');
        $('#articleRailToggle').addEventListener('click',()=>{
            railExpanded=!railExpanded;
            syncManagementDrawer();
        });
        const dock=$('.article-dock');
        const icons=['type','image','file-text','palette'];
        document.querySelectorAll('.article-jumps [data-jump]').forEach((jump,index)=>{
            const button=document.createElement('button');
            button.type='button';
            button.setAttribute('aria-controls','articleManagementDrawer');
            button.innerHTML='<i aria-hidden="true" data-lucide="'+icons[index]+'"></i><span></span>';
            button.addEventListener('click',()=>{
                railExpanded=true;
                syncManagementDrawer();
                jump.click();
            });
            dock.append(button);
        });
        const rail=$('.article-layout-rail');
        const sectionScroll=new Map();
        $('.article-jumps').addEventListener('click',event=>{
            const button=event.target.closest('button');
            if(!button)return;
            const key=button.dataset.jump||'';
            const target=key && document.getElementById(key);
            const previous=rail.dataset.section||'';
            if(previous!==key){
                sectionScroll.set(previous,rail.scrollTop);
                rail.dataset.section=key;
                for(const tab of button.parentElement.children)tab.setAttribute('aria-pressed',String(tab===button));
                for(const section of rail.querySelectorAll('.article-management-section')){
                    const heading=section.id==='articleCoverDetails'?'articleCoverCurrentHeading':section.getAttribute('aria-labelledby');
                    section.hidden=Boolean(key && key!==heading);
                }
                rail.scrollTop=sectionScroll.get(key)||0;
            }
            if(target){
                target.tabIndex=-1;
                target.focus({preventScroll:true});
            }
        });
        $('#articleCompareHistory').addEventListener('click',()=>{
            if(managementMedia.matches)$('#articleManagementDrawer').open=true;
            else {
                railExpanded=true;
                syncManagementDrawer();
            }
            $('#articleBodyHistoryDetails').open=true;
            $('.article-jumps [data-jump="articleBodyVersionsHeading"]').click();
        });
        $('#articlePhoneWidth').addEventListener('click',event=>{
            const narrow=$('#articlePreviewPanel').classList.toggle('phone-width');
            event.currentTarget.setAttribute('aria-pressed',String(narrow));
        });
        document.addEventListener('keydown',event=>{
            if(event.key!=='Escape'||event.defaultPrevented)return;
            const drawer=$('#articleManagementDrawer');
            if(!drawer.open||document.querySelector('dialog[open],.is-full-preview')||event.target.closest('details[open]')!==drawer)return;
            if(managementMedia.matches){
                drawer.open=false;
                $('#articleManagementSummary').focus();
            }else{
                railExpanded=false;
                syncManagementDrawer();
                $('#articleRailToggle').focus({preventScroll:true});
            }
        });
        syncManagementDrawer();
        managementMedia.addEventListener?.('change',syncManagementDrawer);
    }

    async function initialize(){
        bindEvents();
        if(window.lucide?.createIcons)window.lucide.createIcons();
        applyLanguage();
        await loadArticle();
        state.syncTimer=window.setInterval(()=>{if(!document.hidden&&!state.pendingSaves)loadArticle({background:true});},20000);
    }

    initialize();
})();
