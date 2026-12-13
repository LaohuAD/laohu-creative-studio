(function(){
    'use strict';

    const params=new URLSearchParams(location.search);
    const projectId=params.get('id')||'';
    const $=selector=>document.querySelector(selector);
    const state={music:null,project:null,tab:'lyrics',stage:'song',lyricField:'lyrics',lyricPreview:false,stylePreview:false,notesPreview:null,scoreId:'',scoreLoading:false,activeAudio:null,activeLyricIndex:-1,generations:[],pollingRuns:new Set(),submittingPurposes:new Set(),loading:false,saveBusy:false,mappingResolve:null,pollTimer:0,refreshTimer:0};
    const words={
        zh:{kicker:'音乐创作',reading:'正在读取作品…',missingId:'链接缺少音乐项目 ID，请从项目列表重新打开。',load:'正在读取音乐作品…',loadError:'音乐作品读取失败',retry:'重新读取',refresh:'重新读取',switchLanguage:'切换语言',switchTheme:'切换明暗模式',updated:'最近更新',noTitle:'未命名歌曲',song:'歌曲',titleSection:'01 · SONG',titles:'标题备选',noTitles:'没有其他标题版本',titleAdopted:'已采用这个标题',selectionFailed:'选择没有保存，请重新读取后再试。',conflict:'作品已在其他标签页更新，页面已重新读取；请重新选择。',conflictDialogTitle:'本页草稿与已保存内容冲突',conflictMine:'本页未保存草稿',conflictSaved:'本页最近读取的已保存内容',conflictKeep:'保存本页草稿',conflictUseSaved:'加载已保存内容',conflictLater:'稍后处理',conflictExplanation:'保存本页草稿：先重新读取服务端，再以本页内容替换冲突字段；本页其他修改一并保存。原有历史保留，重复内容不新增历史。加载已保存内容：仅用服务端值替换本页冲突字段草稿，不提交保存，也不新建历史；要保留被替换的草稿请先复制，其他修改保留。稍后处理不改动内容。',tabs:['歌词与风格','乐谱','创作备注'],lyrics:'歌词',style:'风格与编曲',notes:'创作备注',references:'参考音频',noLyrics:'还没有保存歌词。',noStyle:'还没有保存风格信息。',noNotes:'还没有创作备注。',noReferences:'没有参考音频。',noScores:'暂时没有乐谱文件。',noAudio:'暂时没有音频结果。',scores:'乐谱文件',noScoreData:'请选择一份乐谱查看。',scoreUnavailable:'无法读取这份乐谱。请检查共享素材引用后重试。',scoreParseFailed:'没有识别到可检查的音符或小节。下面保留实际文件内容。',scoreMeasures:'小节',scorePart:'声部',scoreTrack:'轨道',scorePitch:'音高',scoreDuration:'时值',scoreStart:'起始 tick',scoreTicks:'时值 tick',scoreRest:'休止',scoreView:'查看',scoreSource:'原始内容',audio:'音频结果',audioHint:'试听不会自动采用音频版本。',generate:'按配置生成音频',generateCover:'按配置生成封面',configure:'配置生成流程',configureError:'请先在 API 设置的“音乐创作”中连接音乐输出节点。',generating:'正在提交音乐任务…',recover:'恢复上次生成请求',recovering:'正在查询原任务…',generationWorking:'音乐任务仍在运行；此页面会继续查询同一个任务。',generationQueued:'任务已提交，等待执行。',generationDone:'音频已关联到作品。',coverDone:'封面已关联到作品。',generationAssociationError:'任务已完成，但结果关联暂时失败；重试查询同一任务。',generationFailed:'音乐任务失败',generationCancelled:'音乐任务已取消',generationUnknown:'任务状态仍可查询；可恢复原请求。',generationNoOutput:'配置图中没有连接的用途输出端口。请先添加并连接相应用途输出。',generationConfigLink:'配置生成流程',generationNetworkUncertain:'提交结果不确定。恢复时会复用同一操作编号，不会创建新的任务。',generationStarted:'请求已提交，正在查询任务。',audioCount:'个音频版本',cover:'封面',coverEmpty:'暂无封面。',coverCount:'张封面',coverSelect:'采用此封面',audioSelect:'采用此音频',selected:'已采用',play:'试听',pause:'暂停',expand:'展开播放器',download:'下载',downloadStarted:'已开始下载',downloadFailed:'下载失败，请确认素材仍可访问。',playError:'无法播放此音频，请下载文件后检查。',openPlayer:'展开播放器',closePlayer:'关闭播放器',playing:'正在播放',lyricsSync:'同步歌词',noTimedLyrics:'这份音频没有保存同步歌词。',lyricNotSynced:'未同步',managedOnly:'此文件没有可访问的共享素材链接。',audioSource:'音频来源',reference:'参考音频',mappingTitle:'本次输入',mappingHint:'为本次任务选择画布动态节点的精确输入字段。映射只用于这次提交，不会保存到作品。',mappingMissing:'请选择所有带 * 的输入字段。若字段不合适，请返回配置画布检查节点 Schema。',mappingDuplicate:'同一动态字段不能接收多个输入，请为每项选择不同字段。',mappingCancel:'取消',mappingSubmit:'继续提交',mappingOptional:'不传此项',mappingSelectField:'请选择精确输入字段',mappingTitleRole:'歌曲标题',mappingLyrics:'歌词',mappingStyle:'风格',mappingNotes:'创作备注',mappingCoverPrompt:'封面提示词',mappingReferenceAudio:'参考音频',mappingNoFields:'当前配置输出依赖中没有可用的动态文本/音频字段。请在配置画布中读取并保存 AI 应用或工作流字段后重试。',mappingNoText:'当前歌曲没有歌词或风格内容，无法映射到动态文本节点。',mappingReadError:'无法读取本次配置图字段。请重新读取配置后重试。'},
        en:{kicker:'MUSIC CREATION',reading:'Loading project…',missingId:'This link has no music project ID. Reopen it from the project list.',load:'Loading music work…',loadError:'Could not load this music project',retry:'Reload',refresh:'Reload',switchLanguage:'Switch language',switchTheme:'Switch theme',updated:'Updated',noTitle:'Untitled song',song:'Song',titleSection:'01 · SONG',titles:'Title options',noTitles:'No alternate title versions',titleAdopted:'Title selected',selectionFailed:'Selection was not saved. Reload the project and try again.',conflict:'This work changed in another tab. It has been reloaded; choose again.',conflictDialogTitle:'This draft conflicts with saved content',conflictMine:'Unsaved draft in this page',conflictSaved:'Saved content most recently read by this page',conflictKeep:'Save this page’s draft',conflictUseSaved:'Load saved content',conflictLater:'Resolve later',conflictExplanation:'Save this page’s draft: the server is re-read first, then this page replaces the saved values for conflicting fields; other edits on this page are saved too. Existing history remains, and duplicate content does not add another entry. Load saved content: replace only the conflicting drafts with the server values; no save is submitted and no history is created. Copy any draft you need to keep first. Other edits remain. Resolve later changes nothing.',tabs:['Lyrics & style','Scores','Notes'],lyrics:'Lyrics',style:'Style & arrangement',notes:'Creative notes',references:'Reference audio',noLyrics:'No lyrics have been saved.',noStyle:'No style details have been saved.',noNotes:'No creative notes have been saved.',noReferences:'No reference audio.',noScores:'No score files yet.',noAudio:'No audio results yet.',scores:'Score files',noScoreData:'Choose a score to inspect it.',scoreUnavailable:'Could not read this score. Check its shared media reference and try again.',scoreParseFailed:'No inspectable notes or measures were found. The actual file content is shown below.',scoreMeasures:'Measures',scorePart:'Part',scoreTrack:'Track',scorePitch:'Pitch',scoreDuration:'Duration',scoreStart:'Start tick',scoreTicks:'Ticks',scoreRest:'Rest',scoreView:'View',scoreSource:'Source',audio:'Audio results',audioHint:'Listening does not select a version.',generate:'Generate audio from setup',generateCover:'Generate cover from setup',configure:'Configure generation',configureError:'Connect the required output node under Music Creation in API Settings first.',generating:'Submitting music task…',recover:'Recover last request',recovering:'Checking the existing task…',generationWorking:'The music task is still running. This page will keep checking the same task.',generationQueued:'Task submitted and waiting to run.',generationDone:'Audio was linked to this project.',coverDone:'Cover was linked to this project.',generationAssociationError:'The task finished, but linking its result failed. Retry the same task lookup.',musicGenerationFailed:'Music generation failed',generationFailed:'Music task failed',generationCancelled:'Music task was cancelled',generationUnknown:'This task can still be queried. Recover the original request.',generationNoOutput:'No connected purpose output exists in the setup graph. Add and connect the matching output first.',generationConfigLink:'Configure generation',generationNetworkUncertain:'The submission result is uncertain. Recovery reuses the same operation ID and will not create another task.',generationStarted:'Request submitted; checking task status.',audioCount:'audio versions',cover:'Cover',coverEmpty:'No cover yet.',coverCount:'covers',coverSelect:'Use cover',audioSelect:'Use audio',selected:'Selected',play:'Listen',pause:'Pause',expand:'Open player',download:'Download',downloadStarted:'Download started',downloadFailed:'Download failed. Check that the shared asset is still available.',playError:'Audio could not play. Try downloading it to inspect the file.',openPlayer:'Open player',closePlayer:'Close player',playing:'Now playing',lyricsSync:'Timed lyrics',noTimedLyrics:'No timed lyrics were saved with this audio.',lyricNotSynced:'Not synced',managedOnly:'This file has no accessible shared-media URL.',audioSource:'Audio source',reference:'Reference audio',mappingTitle:'Inputs for this run',mappingHint:'Choose exact input fields on dynamic canvas nodes. These mappings apply only to this submission and are not saved with the song.',mappingMissing:'Choose every field marked *. If the available fields are wrong, review the node schema in the setup canvas.',mappingDuplicate:'A dynamic input field can receive one value. Choose a different field for each selected role.',mappingCancel:'Cancel',mappingSubmit:'Continue',mappingOptional:'Do not send this value',mappingSelectField:'Choose an exact input field',mappingTitleRole:'Song title',mappingLyrics:'Lyrics',mappingStyle:'Style',mappingNotes:'Creative notes',mappingCoverPrompt:'Cover prompt',mappingReferenceAudio:'Reference audio',mappingNoFields:'No usable dynamic text/audio fields were found in this output’s dependency graph. Load and save the app or workflow fields in the setup canvas, then retry.',mappingNoText:'This song has no lyrics or style text to map to the dynamic node.',mappingReadError:'Could not read fields for this setup. Reload the configuration and try again.'}
    };
    const L=(zh,en)=>lang()==='en'?en:zh;
    const lang=()=>String(window.StudioI18n?.lang?.()||document.documentElement.lang||'zh').toLowerCase().startsWith('en')?'en':'zh';
    const W=()=>words[lang()];
    const musicURL='/api/studio/music/'+encodeURIComponent(projectId);
    const copyTimers=new WeakMap();
    function element(tag,text,className){
        const node=document.createElement(tag);
        if(text!=null)node.textContent=String(text);
        if(className)node.className=className;
        return node;
    }
    function action(text,handler,className='music-secondary-button'){
        const button=element('button',text,className);
        button.type='button';
        button.addEventListener('click',handler);
        return button;
    }
    function setMarkup(node,markup){
        if(node.dataset.markup!==markup){node.innerHTML=markup;node.dataset.markup=markup;}
    }
    const escapeHtml=value=>String(value==null?'':value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const apiError=async response=>{
        let payload={};try{payload=await response.json();}catch(_){}
        const detail=payload.detail;
        const message=Array.isArray(detail)?detail.map(item=>item.msg).filter(Boolean).join(' · '):detail?.message||detail;
        const error=new Error(typeof message==='string'?message:payload.message||response.status+' '+response.statusText);
        error.status=response.status;return error;
    };
    async function api(path,options={}){const response=await fetch(path,{cache:'no-store',...options});if(!response.ok)throw await apiError(response);return response.json();}
    function setStatus(message='',kind=''){const node=$('#musicStatus');if(!node)return;node.textContent=message;node.hidden=!message;node.dataset.kind=kind;}
    function notify(message,kind='success'){setStatus(message,kind);window.clearTimeout(state.statusTimer);state.statusTimer=window.setTimeout(()=>setStatus(''),5500);}
    function refreshIcons(){window.lucide?.createIcons?.();}
    function timeLabel(value){const n=Number(value||0);if(!n||!Number.isFinite(n))return'—';const date=new Date(n<1e12?n*1000:n);return Number.isNaN(date.getTime())?'—':date.toLocaleString(lang()==='en'?'en-US':'zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});}
    function positionVersionMenu(menu){
        const trigger=menu.firstElementChild,panel=menu.lastElementChild;
        const edge=12,gap=5,viewport=document.documentElement;
        const rect=trigger.getBoundingClientRect();
        const scroller=menu.closest('.music-rail, .music-tab-panel, .music-mv-content')?.getBoundingClientRect();
        if(!rect.width||rect.bottom<=Math.max(0,scroller?.top||0)||rect.top>=Math.min(viewport.clientHeight,scroller?.bottom??Infinity)){
            menu.open=false;
            return;
        }
        panel.style.left=Math.max(edge,Math.min(rect.right-panel.offsetWidth,viewport.clientWidth-panel.offsetWidth-edge))+'px';
        const below=viewport.clientHeight-rect.bottom-edge-gap,above=rect.top-edge-gap;
        const upward=below<Math.min(panel.scrollHeight,320)&&above>below;
        panel.style.maxHeight=Math.max(0,Math.min(320,upward?above:below))+'px';
        panel.style.top=(upward?rect.top-gap-panel.offsetHeight:rect.bottom+gap)+'px';
    }
    function versionMenu({label,versions=[],currentNumber,restore,save,host}){
        let menu=host?.firstElementChild;
        if(!menu){
            menu=element('details',null,'music-version-menu');
            menu.append(element('summary'),element('div',null,'music-version-popover'));
            menu.addEventListener('toggle',()=>{if(menu.open)positionVersionMenu(menu);});
            host?.append(menu);
        }
        const trigger=menu.firstElementChild,panel=menu.lastElementChild;
        const ordered=[...versions].sort((a,b)=>b.number-a.number);
        const number=currentNumber??ordered.find(v=>v.current)?.number;
        const pill=(number?'V'+number:L('版本','Versions'))+' · '+ordered.length;
        if(trigger.textContent!==pill)trigger.textContent=pill;
        trigger.setAttribute('aria-label',label+' · '+pill);
        const fingerprint=JSON.stringify([lang(),label,ordered,Boolean(save)]);
        if(panel.dataset.content===fingerprint)return menu;
        panel.dataset.content=fingerprint;
        const focused=panel.contains(document.activeElement);
        const header=element('div',null,'music-version-popover-heading');
        header.append(element('strong',label+' · '+ordered.length));
        const choose=callback=>{
            menu.open=false;
            trigger.focus({preventScroll:true});
            void callback();
        };
        if(save)header.append(action(L('存为新版本','Save version'),()=>choose(save)));
        panel.replaceChildren(header,...ordered.map(version=>{
            const row=action(null,()=>choose(()=>{if(!version.current)return restore(version.id);}), 'music-version-entry');
            row.setAttribute('aria-pressed',String(Boolean(version.current)));
            const meta=element('span',null,'music-version-entry-meta');
            meta.append(element('strong','V'+version.number),element('small',timeLabel(version.created_at)));
            if(version.current)meta.append(element('span',L('当前','Current'),'music-version-current'));
            row.append(meta);
            if(version.preview)row.append(element('span',version.preview,'music-version-entry-preview'));
            return row;
        }));
        if(!ordered.length)panel.append(element('p',L('暂无历史版本','No saved versions yet'),'music-muted'));
        if(focused)trigger.focus({preventScroll:true});
        if(menu.open)positionVersionMenu(menu);
        return menu;
    }
    function bindVersionMenus(){
        const openMenus=()=>document.querySelectorAll('.music-version-menu[open]');
        document.addEventListener('click',event=>{
            for(const menu of openMenus())if(!menu.contains(event.target))menu.open=false;
        },true);
        document.addEventListener('keydown',event=>{
            if(event.key!=='Escape')return;
            const menu=event.target.closest('.music-version-menu[open]')||openMenus()[0];
            if(menu){
                event.preventDefault();menu.open=false;
                menu.firstElementChild.focus({preventScroll:true});
            }
        });
        document.addEventListener('scroll',event=>{
            for(const menu of openMenus())if(!menu.contains(event.target))positionVersionMenu(menu);
        },{capture:true,passive:true});
        window.addEventListener('resize',()=>openMenus().forEach(positionVersionMenu));
    }
    function fileName(value,fallback='download'){return String(value||fallback).replace(/[\\/:*?"<>|]+/g,'_').trim().slice(0,100)||fallback;}
    function safeMediaUrl(ref){
        const raw=String(ref?.url||'').trim();if(!raw)return'';
        try{const url=new URL(raw,location.origin);if(url.origin!==location.origin||url.username||url.password||url.search||url.hash)return'';if(!/^\/api\/(?:results|materials)\/[A-Za-z0-9._~-]+$/.test(url.pathname))return'';return url.pathname;}catch(_){return'';}
    }
    function formatDuration(seconds){const value=Number(seconds);const n=Number.isFinite(value)?Math.max(0,Math.floor(value)):0;const mm=Math.floor(n/60);return`${mm}:${String(n%60).padStart(2,'0')}`;}
    function titleText(item){if(typeof item==='string')return item;return String(item?.title||item?.name||'');}
    function titleChoices(){const raw=state.music?.title_candidates;if(Array.isArray(raw))return raw.map((item,index)=>typeof item==='string'?{id:String(index),title:item}:item);if(raw&&typeof raw==='object')return Object.entries(raw).map(([id,item])=>typeof item==='string'?{id,title:item}:{...item,id:item?.id||id});return[];}
    function currentTitle(){const choices=titleChoices();const chosen=choices.find(item=>String(item?.id||'')===String(state.music?.selected_title_candidate_id||''));return titleText(chosen)||String(state.music?.title||'')||W().noTitle;}
    function idsFor(projectId,purpose='song'){return`studio_music_operation_v1:${projectId}:${purpose}`;}
    function readOperation(purpose='song'){try{return JSON.parse(localStorage.getItem(idsFor(projectId,purpose))||'null');}catch(_){return null;}}
    function writeOperation(op){try{const saved={...op};if(saved.run_id)saved.request={};localStorage.setItem(idsFor(projectId,op.purpose),JSON.stringify(saved));}catch(_){}}
    function titleMarkup(){
        const candidates=titleChoices().filter(item=>item?.id!=null&&titleText(item));
        const host=$('#musicTitleCandidates');
        const fingerprint=JSON.stringify([candidates,state.music?.selected_title_candidate_id]);
        $('#musicTitleCandidatesWrap').hidden=!candidates.length;
        $('#musicTitleCandidatesLabel').textContent=L('备选歌名','Other titles')+' · '+candidates.length;
        if(host.dataset.candidates!==fingerprint){
            host.replaceChildren(...candidates.map(item=>{
                const button=element('button',titleText(item),'music-secondary-button');
                button.type='button';
                button.dataset.titleId=String(item.id);
                button.setAttribute('aria-pressed',String(String(item.id)===String(state.music?.selected_title_candidate_id)));
                return button;
            }));
            host.dataset.candidates=fingerprint;
        }
        setMarkup($('#musicTitleChoices'),historyMarkup('title'));
        $('#musicSleeveTitle').textContent=$('#musicCurrentTitle').value||W().noTitle;
    }
    function audioCardMarkup(item,index,current=false){
        const id=String(item.id),url=safeMediaUrl(item),selected=String(state.music.selected_audio_variant_id)===id;
        return `<article class="music-audio-card music-version-card" data-audio-select="${escapeHtml(id)}" tabindex="0" role="button" aria-pressed="${selected}" data-selected="${selected}">
          <button class="music-audio-play" type="button" data-audio-action="play" data-audio-id="${escapeHtml(id)}" aria-label="${escapeHtml(W().play)}" ${!url?'disabled':''}><i data-lucide="play" aria-hidden="true"></i></button>
          <div class="music-audio-copy"><strong>${escapeHtml(item.name||L('音频','Audio'))}</strong><small>V${index+1}${selected?' · '+L('当前','Current'):''}${item.duration!=null?' · '+formatDuration(item.duration):''}${item.created_at?' · '+escapeHtml(timeLabel(item.created_at)):''}</small></div>
          <div class="music-audio-actions">${current?`<button data-audio-action="expand" data-audio-id="${escapeHtml(id)}" type="button" title="${L('打开播放页','Open player')}" aria-label="${L('打开播放页','Open player')}" ${!url?'disabled':''}><i data-lucide="maximize-2" aria-hidden="true"></i></button>`:''}<button data-audio-action="download" data-audio-id="${escapeHtml(id)}" type="button" title="${W().download}" aria-label="${W().download}" ${!url?'disabled':''}><i data-lucide="download" aria-hidden="true"></i></button></div></article>`;
    }
    function coverCardMarkup(item,index,current=false){
        const id=String(item.id),url=safeMediaUrl(item),selected=String(state.music.selected_cover_variant_id)===id;
        const image=url?`<img src="${escapeHtml(url)}" alt="${escapeHtml(item.name||W().cover)}" loading="lazy">`:'';
        const version=`V${index+1}${selected?' · '+L('当前','Current'):''}`;
        if(current)return `<div class="music-current-cover">
            ${url?`<button class="music-cover-card music-cover-zoom-trigger" type="button" data-cover-zoom="${escapeHtml(id)}" aria-label="${L('放大封面','Enlarge cover')} ${version}">${image}</button>`:`<p class="music-muted">${W().managedOnly}</p>`}
            <div class="music-cover-meta"><small>${version} · ${escapeHtml(timeLabel(item.created_at))}</small><button class="music-secondary-button" type="button" data-cover-download="${escapeHtml(id)}" ${url?'':'disabled'}>${L('下载图片','Download image')}</button></div>
        </div>`;
        return `<button class="music-cover-card music-version-card" type="button" data-cover-id="${escapeHtml(id)}" aria-pressed="${selected}" data-selected="${selected}" aria-label="${W().coverSelect} ${version}"><span class="music-cover-image">${image}</span><strong>${version}</strong></button>`;
    }
    function referenceMarkup(ref,index){const url=safeMediaUrl(ref),name=String(ref?.name||`${W().reference} ${index+1}`);return`<div class="music-reference-item"><span title="${escapeHtml(name)}">${escapeHtml(name)}</span>${url?`<button type="button" data-reference-play="${escapeHtml(ref.id)}">${escapeHtml(W().play)}</button><button type="button" data-reference-download="${escapeHtml(ref.id)}">${escapeHtml(W().download)}</button>`:`<small>${escapeHtml(W().managedOnly)}</small>`}</div>`;}
    function renderMediaHistory(kind){
        const audio=kind==='audio',list=state.music?.[kind+'_variants']||[],selected=state.music?.['selected_'+kind+'_variant_id'];
        const host=$(audio?'#musicAudioList':'#musicCoverList'),make=audio?audioCardMarkup:coverCardMarkup;
        $(audio?'#musicAudioCount':'#musicCoverCount').textContent=String(list.length);
        const active=list.findIndex(v=>String(v.id)===String(selected));
        $(audio?'#musicAudioState':'#musicCoverState').hidden=audio?!!list.length:active>=0;
        if(!audio)$('#musicCoverEmptyLabel').textContent=list.length?L('尚未采用封面','No cover selected'):L('暂无封面','No cover yet');
        const title=audio?L('音频历史','Audio history'):L('封面历史','Cover history');
        const empty=audio?L('暂无音频历史','No audio history yet'):L('暂无封面历史','No cover history yet');
        const cards=list.length?`<div class="music-${kind}-picker">${list.map((item,index)=>make(item,index)).join('')}</div>`:`<p class="music-muted">${empty}</p>`;
        const markup=(active>=0?make(list[active],active,true):'')+
            `<details class="music-version-details"${active<0&&list.length?' open':''}><summary>${title} · ${list.length}</summary>${cards}</details>`;
        if(host.dataset.markup!==markup){
            const previous=host.querySelector('details');
            const focused=host.contains(document.activeElement)?document.activeElement:null;
            setMarkup(host,markup);
            const details=host.querySelector('details');
            if(previous&&(previous.querySelector('.music-version-card')||!list.length))details.open=previous.open;
            if(focused){
                const keys=['audioAction','audioId','audioSelect','coverZoom','coverId','coverDownload'];
                const choices=focused.closest('details')?details:host;
                const next=[...choices.querySelectorAll('button, [data-audio-select]')].find(node=>keys.some(key=>focused.dataset[key])&&keys.every(key=>node.dataset[key]===focused.dataset[key]));
                (next||details.firstElementChild).focus({preventScroll:true});
            }
        }
    }
    function renderAudio(){
        renderMediaHistory('audio');
        const playable=(state.music?.audio_variants||[]).some(safeMediaUrl);
        $('#musicPlayButton').disabled=!playable;
        $('#musicPlayButton').title=playable?W().openPlayer:L('暂无可播放的音频母带','No playable song tracks yet');
    }
    function renderCovers(){renderMediaHistory('cover');}
    function renderReferences(){
        const refs=state.music?.reference_audio_refs||[];
        $('#musicReferenceCount').textContent=String(refs.length);
        setMarkup($('#musicReferences'),refs.map(referenceMarkup).join('')||`<p class="music-reference-empty music-muted">${L('暂无参考音频','No reference audio yet')}</p>`);
    }
    function renderConflictDialogText(){const w=W(),fields=state.conflictFields||[];$('#musicConflictHeading').textContent=w.conflictDialogTitle;$('#musicMineLabel').textContent=w.conflictMine;$('#musicLatestLabel').textContent=w.conflictSaved;$('#musicConflictExplanation').textContent=w.conflictExplanation;$('#musicConflictFields').textContent=fields.length?`${L('冲突字段：','Conflicting fields: ')}${fields.map(conflictFieldLabel).join(lang()==='en'?', ':'、')}`:'';$('#musicKeepMine').textContent=w.conflictKeep;$('#musicUseLatest').textContent=w.conflictUseSaved;$('#musicConflictClose').textContent=w.conflictLater;}
    function applyLanguage(){
        const w=W();document.documentElement.lang=lang()==='en'?'en':'zh-CN';
        $('#musicKicker').textContent=w.kicker;$('#musicRefreshButton').title=w.refresh;$('#musicRefreshButton').setAttribute('aria-label',w.refresh);$('#musicLanguageButton').textContent=lang()==='en'?'EN':'中';$('#musicLanguageButton').title=w.switchLanguage;$('#musicLanguageButton').setAttribute('aria-label',w.switchLanguage);$('#musicThemeButton').title=w.switchTheme;$('#musicThemeButton').setAttribute('aria-label',w.switchTheme);
        for(const [attribute,key] of [['textContent','labels'],['aria-label','aria'],['placeholder','placeholder']]){
            for(const node of document.querySelectorAll('[data-'+key+']')){
                const [zh,en]=node.dataset[key].split('|');
                if(attribute==='textContent')node.textContent=L(zh,en);
                else node.setAttribute(attribute,L(zh,en));
            }
        }
        $('#musicBack').title=L('项目列表','Project list');
        $('#musicUpdatedAt').textContent=state.music?.updated_at?`${w.updated} ${timeLabel(state.music.updated_at)}`:'';
        for(const [name,label] of [['lyrics',w.lyrics],['style',L('风格提示词','Style prompt')],['scores',L('乐谱','Scores')],['notes',L('编曲说明','Arrangement notes')]]){
            $(`[data-music-tab="${name}"] span`).textContent=label;
        }
        $('#musicReferencesLabel').textContent=w.references;
        $('#musicAudioHeading').textContent=L('音频','Audio');
        $('#musicCoverHeading').textContent=w.cover;
        $('#musicPlayerClose').setAttribute('aria-label',w.closePlayer);
        $('#musicCoverFull').alt=w.cover;
        document.querySelectorAll('[data-edit-field]').forEach(node=>syncEditor(node,node.dataset.editField));
        document.querySelectorAll('[data-copy]').forEach(button=>{if(!copyTimers.has(button))restoreCopyButton(button);});
        $('#musicSaveRetry').textContent=L('重试保存','Retry save');renderConflictDialogText();
        renderContentHistory();
        $('#musicScoreCount').textContent=String(state.music?.score_refs?.length||0);
        renderReferences();titleMarkup();renderAudio();renderCovers();renderScoreDirectory();
        renderLyrics();renderStyle();renderNotes();renderPlayerArt();
        renderGenerationState();
        if(state.activeAudio){
            const savedTrack=(state.music?.audio_variants||[]).find(item=>item.id===state.activeAudio.id&&safeMediaUrl(item)===safeMediaUrl(state.activeAudio));
            if(savedTrack?.timed_lyrics&&!state.activeAudio.kind)state.activeAudio={...state.activeAudio,timed_lyrics:savedTrack.timed_lyrics};
            const lyricKey=JSON.stringify([lang(),state.activeAudio?.timed_lyrics,state.activeAudio?.snapshot?.lyrics||state.music?.lyrics]);
            if(state.playerLyricKey!==lyricKey)renderTimedLyrics(state.activeAudio);
            syncPlayer();
        }
        mv?.update();
        renderProjectName();refreshIcons();
    }
    function renderProjectName(){
        const name=state.project?.name||(state.music?currentTitle():'');
        $('#musicProjectName').textContent=name||(projectId?W().reading:W().noTitle);
        document.title=name?`${name} · ${W().kicker}`:W().kicker;
    }
    async function loadProjectName(){
        try{
            const response=await api('/api/studio/projects?module=music');
            state.project=(response?.projects||[]).find(item=>String(item.id)===projectId)||null;
        }catch(_){state.project=null;}
        renderProjectName();renderPlayerArt();
    }
    async function loadMusic({background=false}={}){
        if(!projectId){setStatus(W().missingId,'error');$('#musicProjectName').textContent=W().noTitle;return false;}
        if(state.loading)return false;
        state.loading=true;if(!background)setStatus(W().load);
        try{
            const data=await api(`/api/studio/music/${encodeURIComponent(projectId)}`);
            if(data?.project_id&&String(data.project_id)!==projectId)throw new Error('音乐项目 ID 与当前地址不匹配');
            if(!state.saving&&(!state.music||Number(data.revision)>=Number(state.music.revision)))state.music=data;state.loading=false;if(!background)setStatus('');applyLanguage();if(!background)void mv?.reload();
            return true;
        }catch(error){state.loading=false;if(error.status===409){setStatus(W().conflict,'error');return false;}if(!background){setStatus(`${W().loadError}：${error.message||''}`, 'error');const node=$('#musicStatus');node.insertAdjacentHTML('beforeend',` <button class="music-secondary-button" id="musicRetry" type="button">${escapeHtml(W().retry)}</button>`);}return false;}
    }
    async function updateSelection(field,value){
        if(!state.music||state.saveBusy||!await flushEdits()||state.saveBusy)return false;
        if(String(state.music[field]??'')===String(value))return true;
        state.saveBusy=true;
        try{const result=await api(`/api/studio/music/${encodeURIComponent(projectId)}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:state.music.revision,[field]:value})});if(!state.music||result.revision>=state.music.revision)state.music=result;applyLanguage();return true;}
        catch(error){notify(error.message,'error');return false;}finally{state.saveBusy=false;}
    }
    function setTab(tab,{focus=false}={}){state.tab=tab;document.querySelectorAll('[data-music-tab]').forEach(button=>{const active=button.dataset.musicTab===tab;button.classList.toggle('active',active);button.setAttribute('aria-selected',active?'true':'false');button.tabIndex=active?0:-1;});document.querySelectorAll('.music-tab-panel').forEach(panel=>{panel.hidden=panel.id!==`musicPanel${tab[0].toUpperCase()}${tab.slice(1)}`;});renderContentHistory();if(tab==='scores')renderScoreDirectory();if(focus)$(`[data-music-tab="${tab}"]`)?.focus();}
    function renderScoreDirectory(){
        const refs=Array.isArray(state.music?.score_refs)?state.music.score_refs:[];const directory=$('#musicScoreList');
        $('#musicScoreVersions').textContent=L('乐谱版本','Score versions')+' · '+refs.length;
        if(!refs.length){directory.innerHTML=`<div class="music-empty-inline">${escapeHtml(W().noScores)}</div>`;$('#musicScoreViewer').innerHTML=`<div class="music-empty-inline">${escapeHtml(W().noScoreData)}</div>`;return;}
        if(!refs.some(ref=>String(ref.id)===state.scoreId))state.scoreId=String(state.music.selected_score_ref_id||refs[refs.length-1]?.id||'');
        setMarkup(directory,refs.map((ref,index)=>{
            const active=String(ref.id)===state.scoreId;
            return `<button class="music-score-choice" type="button" data-score-id="${escapeHtml(ref.id)}" aria-pressed="${active}"><strong>V${index+1} · ${escapeHtml(ref.name||ref.format?.toUpperCase()||W().scores)}</strong><small>${escapeHtml(String(ref.format||'').toUpperCase())}${active?` <span class="music-version-current">${L('当前','Current')}</span>`:''}</small></button>`;
        }).join(''));
        if(state.tab==='scores'&&!state.scoreLoading&&!$('#musicScoreViewer').dataset.scoreId){void inspectScore(state.scoreId);}
    }
    const MAX_SCORE_BYTES=5*1024*1024;
    async function readScoreBytes(response){
        const announced=Number(response.headers.get('content-length')||0);
        if(announced>MAX_SCORE_BYTES)throw new Error('Score file is larger than the 5 MB inspection limit');
        if(!response.body?.getReader){const buffer=await response.arrayBuffer();if(buffer.byteLength>MAX_SCORE_BYTES)throw new Error('Score file is larger than the 5 MB inspection limit');return new Uint8Array(buffer);}
        const reader=response.body.getReader(),parts=[];let total=0;
        try{while(true){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;if(total>MAX_SCORE_BYTES){await reader.cancel();throw new Error('Score file is larger than the 5 MB inspection limit');}parts.push(value);}}
        finally{reader.releaseLock?.();}
        const bytes=new Uint8Array(total);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.byteLength;}return bytes;
    }
    function readUint32(view,offset){return view.getUint32(offset,false);}
    function parseMidi(buffer){
        const bytes=new Uint8Array(buffer),view=new DataView(buffer);if(bytes.length<14||String.fromCharCode(...bytes.slice(0,4))!=='MThd')throw new Error('Invalid MIDI header');
        const headerLength=readUint32(view,4);if(headerLength<6||8+headerLength>bytes.length)throw new Error('Invalid MIDI header length');
        const format=view.getUint16(8,false),trackCount=view.getUint16(10,false),division=view.getUint16(12,false);if(trackCount>256)throw new Error('MIDI track limit exceeded');if(!division||division&0x8000)throw new Error('SMPTE MIDI timing is not supported by this viewer');
        let offset=8+headerLength;const tracks=[];let noteCount=0;
        function vlq(pos,end){let value=0,count=0,b;do{if(pos>=end||count++>4)throw new Error('Invalid MIDI variable-length quantity');b=bytes[pos++];value=(value<<7)|(b&0x7f);}while(b&0x80);return{value,pos};}
        for(let track=0;track<trackCount;track++){
            if(offset+8>bytes.length||String.fromCharCode(...bytes.slice(offset,offset+4))!=='MTrk')throw new Error('Missing MIDI track');
            const length=readUint32(view,offset+4),start=offset+8,end=start+length;if(end>bytes.length)throw new Error('Truncated MIDI track');offset=end;let pos=start,tick=0,running=0;const active=new Map(),events=[];let trackName=`${W().scoreTrack} ${track+1}`;
            while(pos<end){const delta=vlq(pos,end);tick+=delta.value;pos=delta.pos;let status=bytes[pos];if(status<0x80){if(!running)throw new Error('Invalid MIDI running status');status=running;}else pos++;
                if(status===0xff){running=0;if(pos>=end)break;const type=bytes[pos++],len=vlq(pos,end);pos=len.pos;if(pos+len.value>end)throw new Error('Truncated MIDI meta event');const data=bytes.slice(pos,pos+len.value);pos+=len.value;if(type===0x03&&data.length)trackName=new TextDecoder().decode(data);continue;}
                if(status===0xf0||status===0xf7){running=0;const len=vlq(pos,end);pos=len.pos+len.value;if(pos>end)throw new Error('Truncated MIDI sysex');continue;}
                const kind=status&0xf0;if(kind<0x80||kind>0xe0)throw new Error('Unsupported MIDI event');running=status;const dataLength=(kind===0xc0||kind===0xd0)?1:2;if(pos+dataLength>end)throw new Error('Truncated MIDI channel event');const one=bytes[pos++];const two=dataLength===1?0:bytes[pos++];
                if(kind===0x90&&two>0){const key=`${status&15}:${one}`;if(!active.has(key))active.set(key,[]);active.get(key).push({tick,pitch:one,velocity:two});if(++noteCount>50000)throw new Error('MIDI note event limit exceeded');}
                else if(kind===0x80||(kind===0x90&&two===0)){const key=`${status&15}:${one}`,queue=active.get(key)||[];const onset=queue.shift();if(onset)events.push({...onset,endTick:tick,channel:status&15,track:trackName});}
            }
            for(const queue of active.values())for(const onset of queue)events.push({...onset,endTick:tick,channel:0,track:trackName});tracks.push(...events);
        }
        if(!tracks.length)throw new Error('No note events in MIDI file');return{kind:'midi',rows:tracks,division,format,trackCount};
    }
    function renderMidi(data){const container=$('#musicScoreViewer');const canvas=document.createElement('canvas');canvas.className='music-piano-roll';canvas.setAttribute('role','img');canvas.setAttribute('aria-label',`${W().scores} piano roll`);container.append(canvas);const rows=data.rows;const dpr=window.devicePixelRatio||1;const width=Math.max(360,container.clientWidth-26),height=210;canvas.width=width*dpr;canvas.height=height*dpr;canvas.style.width='100%';canvas.style.height=`${height}px`;const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);const pitches=rows.map(row=>row.pitch),min=Math.max(0,Math.min(...pitches)-2),max=Math.min(127,Math.max(...pitches)+2),range=Math.max(1,max-min),maxTick=Math.max(...rows.map(row=>row.endTick),1),left=34,top=12,chartW=width-left-8,chartH=height-top-22;ctx.fillStyle=getComputedStyle(document.documentElement).getPropertyValue('--music-surface').trim();ctx.fillRect(0,0,width,height);ctx.font='9px sans-serif';for(let p=min;p<=max;p++){const y=top+(max-p)/range*chartH;ctx.strokeStyle=getComputedStyle(document.documentElement).getPropertyValue('--music-line').trim();ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(width-8,y);ctx.stroke();if(p%12===0){ctx.fillStyle=getComputedStyle(document.documentElement).getPropertyValue('--music-muted').trim();ctx.fillText(`C${Math.floor(p/12)-1}`,2,y+3);}}ctx.fillStyle=getComputedStyle(document.documentElement).getPropertyValue('--music-accent').trim();for(const row of rows){const x=left+row.tick/maxTick*chartW,w=Math.max(2,(row.endTick-row.tick)/maxTick*chartW);const y=top+(max-row.pitch)/range*chartH;ctx.fillRect(x,y,Math.max(w,2),Math.max(2,chartH/range*.68));}ctx.fillStyle=getComputedStyle(document.documentElement).getPropertyValue('--music-muted').trim();ctx.fillText(`${W().scoreTrack} · ${data.trackCount} · ${data.division} ticks/quarter`,left,height-5);}
    async function inspectScore(id){
        const ref=(state.music?.score_refs||[]).find(v=>String(v.id)===String(id));if(!ref)return;
        const viewer=$('#musicScoreViewer');state.scoreLoading=true;state.scoreId=String(id);viewer.dataset.scoreId=String(id);
        viewer.textContent=W().load;renderScoreDirectory();
        try{const url=safeMediaUrl(ref);if(!url)throw new Error(W().managedOnly);const response=await fetch(url,{credentials:'same-origin'});if(!response.ok)throw await apiError(response);const bytes=await readScoreBytes(response);if(state.scoreId!==String(id))return;
            if(ref.format==='midi'){viewer.replaceChildren();const data=parseMidi(bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength));const format=element('strong','MIDI','music-badge');viewer.append(format);renderMidi(data);viewer.append(element('p',`${data.rows.length} ${L('个音符','note events')} · ${data.division} ticks/quarter`,'music-score-note'));const download=document.createElement('button');download.textContent=W().download;download.className='music-secondary-button';download.onclick=()=>downloadRef(ref);viewer.prepend(download);return;}
            if(!['abc','musicxml'].includes(ref.format))throw new Error('Unknown score format');
            const source=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes);const format=ref.format==='abc'?(/(?:^|\n)V:\s*Vocal\b/i.test(source)&&/(?:^|\n)V:\s*Ins/i.test(source)?'ABC · YuE2':'ABC'):'MusicXML';const field='score:'+id;state.scoreSources[field]=source;
            viewer.innerHTML=`<div class="music-field-label music-score-heading"><h3 class="music-badge">${format}</h3><button type="button" class="music-icon-button compact" data-copy="musicScoreSource" title="${L('复制','Copy')}" aria-label="${L('复制','Copy')}"><i data-lucide="copy"></i></button><button type="button" class="music-icon-button compact" data-score-download="${escapeHtml(id)}" title="${escapeHtml(W().download)}" aria-label="${escapeHtml(W().download)}"><i data-lucide="download"></i></button></div><textarea id="musicScoreSource" class="music-editor music-score-source" spellcheck="false" aria-label="${escapeHtml(ref.format.toUpperCase())}" data-edit-field="${escapeHtml(field)}"></textarea>`;
            syncEditor($('#musicScoreSource'),field);
        }catch(error){if(state.scoreId===String(id))viewer.textContent=W().scoreUnavailable+' '+error.message;}
        finally{if(state.scoreId===String(id))state.scoreLoading=false;refreshIcons();}
    }
    function normalizeTimedLyrics(value){
        if(!Array.isArray(value))return[];return value.filter(item=>item&&Number.isFinite(Number(item.start))&&Number(item.start)>=0&&String(item.text||'').trim()).map(item=>({start:Number(item.start),end:item.end!=null&&Number.isFinite(Number(item.end))?Number(item.end):null,text:String(item.text)})).sort((a,b)=>a.start-b.start);
    }
    function activeGeneration(purpose='song'){const list=state.generations||[];return list.find(item=>String(item.purpose||item.request?.purpose||'song')===purpose&&!isTerminal(item.status))||null;}
    function currentGeneration(purpose='song'){return activeGeneration(purpose);}
    function isTerminal(status){return['succeeded','success','completed','complete','failed','error','cancelled','canceled','rejected'].includes(String(status||'').toLowerCase());}
    function isSuccess(status){return['succeeded','success','completed','complete'].includes(String(status||'').toLowerCase());}
    function generationChargeLabel(item){
        const steps=item.steps||[];
        const charges=steps.map(step=>step.settled_usage).filter(Boolean);
        if(!charges.length||!window.CanvasCost)return '';
        const known=CanvasCost.aggregate(charges.map(charge=>({...charge,estimate_available:true,approximate:false})));
        if(!known.estimate_available)return '';
        const label=charges.length===steps.length?L('实际花费','Actual charge'):L('已知实扣','Known charge');
        return `${label} ${CanvasCost.amount(known.amount,known.currency,window.StudioI18n?.lang?.()||'zh')}`;
    }
    function renderGenerationState(){renderAudio();renderCovers();$('#musicTaskHistory').innerHTML=state.generations.map(item=>`<div class="music-task-row"><strong>${escapeHtml(item.purpose==='cover'?W().cover:W().audio)}</strong><span>${escapeHtml(({queued:L('排队中','Queued'),running:L('运行中','Running'),succeeded:L('已完成','Completed'),failed:L('失败','Failed'),cancelled:L('已取消','Cancelled')})[item.status]||item.status||item.phase||'')}</span><small>${escapeHtml(timeLabel(item.created_at))}</small>${generationChargeLabel(item)?`<small>${escapeHtml(generationChargeLabel(item))}</small>`:''}${item.error?`<small>${escapeHtml(item.error)}</small>`:''}</div>`).join('')||L('暂无任务','No tasks');}
    async function loadGenerationHistory(){
        try{const data=await api(`/api/studio/music/${encodeURIComponent(projectId)}/generations`);state.generations=Array.isArray(data?.generations)?data.generations:[];for(const purpose of ['song','cover']){const fallback=readOperation(purpose);if(fallback){if(!fallback.run_id&&fallback.phase==='submitting')fallback.phase='uncertain';if(!state.generations.some(item=>item.client_operation_id===fallback.client_operation_id))state.generations.push(fallback);}}state.generations.sort((a,b)=>Number(b.created_at||0)-Number(a.created_at||0));renderGenerationState();for(const purpose of ['song','cover']){const active=activeGeneration(purpose);if(active?.run_id)void pollGeneration(active.run_id,{background:true});}}
        catch(error){state.generations=['song','cover'].map(readOperation).filter(Boolean);for(const item of state.generations){if(item.run_id)void pollGeneration(item.run_id,{background:true});}renderGenerationState();}
    }
    async function pollGeneration(runId,{background=false}={}){
        if(state.pollingRuns.has(String(runId)))return;
        state.pollingRuns.add(String(runId));
        const url=`/api/studio/music/${encodeURIComponent(projectId)}/generations/${encodeURIComponent(runId)}`;
        try{
            for(let attempt=0;attempt<80;attempt++){
                try{
                    const payload=await api(url);const result={...(payload?.generation||payload)};if(payload?.music&&!result.music)result.music=payload.music;
                    const purpose=String(result.purpose||'song');const op=readOperation(purpose);const operationKey=String(result.client_operation_id||op?.client_operation_id||'');
                    state.generations=[result,...state.generations.filter(item=>String(item.run_id)!==String(runId)&&(!operationKey||String(item.client_operation_id||'')!==operationKey))];
                    if(op&&String(op.run_id||'')===String(runId)){op.status=result.status;op.phase=isTerminal(result.status)?'terminal':'accepted';writeOperation(op);}
                    if(!state.saving&&result.music&&Number(result.music.revision||0)>=Number(state.music?.revision||0))state.music=result.music;
                    renderGenerationState();if(isTerminal(result.status)){if(isSuccess(result.status)){const done=purpose==='cover'?W().coverDone:W().generationDone;setStatus(result.music_association_error?W().generationAssociationError:done,result.music_association_error?'error':'success');await loadMusic({background:true});}else{notify(`${String(result.status).toLowerCase().includes('cancel')?W().generationCancelled:W().generationFailed}${result.error?` · ${result.error}`:''}`,'error');}return;}
                }catch(error){if(!background)notify(`${W().generationUnknown} ${error.message||''}`,'error');}
                await new Promise(resolve=>setTimeout(resolve,2500));
            }
            if(!background)notify(W().generationUnknown,'error');
        }finally{state.pollingRuns.delete(String(runId));}
    }
    function songMaster(){
        const tracks=(state.music?.audio_variants||[]).filter(safeMediaUrl);
        return tracks.find(item=>String(item.id)===String(state.music?.selected_audio_variant_id))||tracks[0];
    }
    function renderPlayerArt(){
        const ref=(state.music?.cover_variants||[]).find(item=>String(item.id)===String(state.music?.selected_cover_variant_id));
        const url=safeMediaUrl(ref),title=state.activeAudio?.snapshot?.title||currentTitle();
        const style=state.activeAudio?.snapshot?.style_prompt||state.music?.style_prompt||'';
        const bpm=style.match(/\b(\d{2,3}(?:\.\d+)?)\s*BPM\b|\bBPM\s*[:：=]\s*(\d{2,3}(?:\.\d+)?)/i);
        const key=style.match(/(?:\bKey|调性)\s*[:：=]\s*([A-G][#♯b♭]?(?:\s+(?:major|minor|maj|min)\b|[大小]调)?)/i)
            ||style.match(/\b([A-G][#♯b♭]?\s+(?:major|minor|maj|min)\b)/i);
        const meter=style.match(/\b(\d{1,2})\s*[/／]\s*(2|4|8|16)\b/);
        const metadata=[key?.[1],meter&&meter[1]+'/'+meter[2],bpm&&(bpm[1]||bpm[2])+' BPM'].filter(Boolean).join(' · ');
        const fingerprint=JSON.stringify([url,title,metadata,lang(),state.project?.name]);
        const sleeve=$('#musicPlayerSleeve');
        if(sleeve.dataset.art!==fingerprint){
            sleeve.dataset.art=fingerprint;
            if(url){
                const img=element('img');img.alt=ref?.name||W().cover;img.src=url;
                sleeve.replaceChildren(img);
                const thumb=img.cloneNode();thumb.alt='';
                $('#musicMiniArt').replaceChildren(thumb);
            }else{
                sleeve.replaceChildren(element('small',state.project?.name||W().kicker,'music-kicker'),element('strong',title));
                if(metadata)sleeve.append(element('small',metadata,'music-sleeve-caption'));
                $('#musicMiniArt').replaceChildren();
            }
        }
        const tracks=(state.music?.audio_variants||[]),versions=$('#musicPlayerVersions');
        versions.hidden=tracks.length<=1;
        const versionKey=JSON.stringify([lang(),state.activeAudio?.id,tracks.map(item=>[item.id,item.name,safeMediaUrl(item)])]);
        if(versions.dataset.versions!==versionKey){
            versions.dataset.versions=versionKey;versions.replaceChildren();
            if(tracks.length>1)tracks.forEach((item,index)=>{
                const button=action('V'+(index+1),()=>{
                    loadAudio((state.music?.audio_variants||[]).find(track=>track.id===item.id)||item);
                    versions.children[index]?.focus();
                });
                button.disabled=!safeMediaUrl(item);button.title=item.name||W().audio;
                button.setAttribute('aria-label',button.textContent+' · '+button.title);
                button.setAttribute('aria-pressed',String(item.id===state.activeAudio?.id));
                versions.append(button);
            });
        }
    }
    function openPlayer(){
        if(!state.activeAudio)return;
        const dialog=$('#musicPlayerDialog');
        if(!dialog.open)dialog.showModal();
        centerLyric(false);
    }
    function loadAudio(item,{open=false,start=null,loop=null}={}){
        const url=safeMediaUrl(item);
        if(!url){notify(W().managedOnly,'error');return false;}
        const audio=$('#musicAudioElement'),source=new URL(url,location.origin).href;
        const wasSame=audio.src===source;
        state.activeAudio=item;state.loop=loop?{...loop,enabled:true}:null;
        state.pendingSeek=start==null?(wasSame?null:0):start;
        if(!wasSame)audio.src=url;
        applyPendingSeek();
        $('#musicMiniPlayer').hidden=false;
        $('#musicMiniTitle').textContent=$('#musicPlayerTrackTitle').textContent=String(item.snapshot?.title||currentTitle());
        $('#musicMiniMeta').textContent=String(item.name||L('音频','Audio'));
        $('#musicPlayerTrackMeta').textContent=[item.name||L('音频','Audio'),item.created_at&&timeLabel(item.created_at)].filter(Boolean).join(' · ');
        renderTimedLyrics(item);renderPlayerArt();
        if(open)openPlayer();
        if(!wasSame||audio.paused)audio.play().catch(error=>{if(error.name!=='AbortError')notify(W().playError,'error');});
        return true;
    }
    function applyPendingSeek(){
        const audio=$('#musicAudioElement');
        if(state.pendingSeek==null||audio.readyState<1)return;
        audio.currentTime=Math.max(0,Math.min(audio.duration||Infinity,state.pendingSeek));
        state.pendingSeek=null;
    }
    function renderTimedLyrics(item){
        state.playerLyricKey=JSON.stringify([lang(),item?.timed_lyrics,item?.snapshot?.lyrics||state.music?.lyrics]);
        const lines=normalizeTimedLyrics(item?.timed_lyrics),host=$('#musicTimedLyrics');
        state.activeLyricIndex=-1;host.replaceChildren();
        if(!lines.length){
            host.append(element('span',L('当前音频暂无真实时间戳，以下为静态歌词（非同步）','This audio has no saved timestamps. The lyrics below are static.'),'music-lyric-sync-note'));
            host.append(element('pre',item?.snapshot?.lyrics||state.music?.lyrics||'','music-static-lyrics'));
        }else lines.forEach((line,index)=>{
            const button=action(line.text,()=>{state.pendingSeek=line.start;applyPendingSeek();syncPlayer();},'music-lyric-line');
            button.dataset.lyricIndex=String(index);button.dataset.start=String(line.start);
            if(line.end!=null)button.dataset.end=String(line.end);
            host.append(button);
        });
        syncPlayer();
    }
    function centerLyric(smooth){
        const host=$('#musicTimedLyrics'),active=host.querySelector('.music-lyric-line.active');
        if(!active||!$('#musicPlayerDialog').open)return;
        const top=active.offsetTop-(host.clientHeight-active.offsetHeight)/2;
        host.scrollTo({top:Math.max(0,top),behavior:smooth&&!matchMedia('(prefers-reduced-motion: reduce)').matches?'smooth':'auto'});
    }
    function syncPlayer(){
        const audio=$('#musicAudioElement'),loop=state.loop;
        if(loop?.enabled&&audio.readyState>=1&&!audio.paused&&audio.currentTime>=loop.end)audio.currentTime=loop.start;
        const current=Number(audio.currentTime||0),duration=Number(audio.duration||0);
        const pct=duration>0&&Number.isFinite(duration)?Math.round(current/duration*1000):0;
        for(const prefix of ['Mini','Expanded']){
            $('#music'+prefix+'Current').textContent=formatDuration(current);
            $('#music'+prefix+'Duration').textContent=formatDuration(duration);
            $('#music'+prefix+'Seek').value=String(pct);
            const button=$('#music'+prefix+'Toggle'),icon=audio.paused?'play':'pause';
            if(button.dataset.icon!==icon){
                button.dataset.icon=icon;button.replaceChildren(element('i'));
                button.firstChild.dataset.lucide=icon;button.firstChild.setAttribute('aria-hidden','true');
                refreshIcons();
            }
            button.setAttribute('aria-label',audio.paused?L('播放','Play'):W().pause);
        }
        $('#musicPlayerDialog').classList.toggle('is-playing',!audio.paused);
        $('#musicPlaybackRate').textContent=audio.playbackRate+'×';
        $('#musicMiniLoop').hidden=!loop;
        $('#musicMiniLoop').textContent=loop?loop.label+' ×':'';
        $('#musicMiniLoop').title=L('清除分段循环','Clear segment loop');
        $('#musicLoopClear').hidden=$('#musicLoopToggle').hidden=!loop;
        if(loop){
            $('#musicLoopToggle').textContent=loop.label+' · '+(loop.enabled?L('循环开启','Loop on'):L('循环关闭','Loop off'));
            $('#musicLoopToggle').setAttribute('aria-pressed',String(loop.enabled));
        }
        const lines=$('#musicTimedLyrics').querySelectorAll('.music-lyric-line');
        let active=-1;
        for(let index=0;index<lines.length;index++){
            const {start,end}=lines[index].dataset;
            if(Number(start)>current)break;
            if(end==null||current<Number(end))active=index;
        }
        if(active!==state.activeLyricIndex){
            lines[state.activeLyricIndex]?.classList.remove('active');
            lines[state.activeLyricIndex]?.removeAttribute('aria-current');
            lines[active]?.classList.add('active');
            lines[active]?.setAttribute('aria-current','true');
            state.activeLyricIndex=active;centerLyric(true);
        }
    }
    function seekFromRange(range){
        const audio=$('#musicAudioElement');
        if(Number.isFinite(audio.duration)&&audio.duration>0)audio.currentTime=Number(range.value)/1000*audio.duration;
    }
    async function downloadRef(item){const url=safeMediaUrl(item);if(!url){notify(W().managedOnly,'error');return;}try{const response=await fetch(url,{credentials:'same-origin'});if(!response.ok)throw await apiError(response);const blob=await response.blob();const objectUrl=URL.createObjectURL(blob);const anchor=document.createElement('a');anchor.href=objectUrl;anchor.download=fileName(item.name,'music-result');document.body.append(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(objectUrl),1500);notify(W().downloadStarted);}catch(error){notify(`${W().downloadFailed} ${error.message||''}`,'error');}}
    // Drafts stay separate from server refreshes and immutable visible versions.
    state.edits={};state.scoreSources={};state.saveQueue=Promise.resolve();state.editTimer=0;state.archivePending=new Set();
    const draftKey='studio_music_draft_v2:'+projectId;
    const pendingKey=draftKey+':pending';
    try{state.archivePending=new Set(JSON.parse(localStorage.getItem(pendingKey)||'[]'));}catch(_){}
    try{state.edits=JSON.parse(localStorage.getItem(draftKey)||'{}');}catch(_){}
    function keepDrafts(){try{localStorage.setItem(pendingKey,JSON.stringify([...state.archivePending]));if(Object.keys(state.edits).length)localStorage.setItem(draftKey,JSON.stringify(state.edits));else localStorage.removeItem(draftKey);}catch(_){}}
    function serverValue(field,music=state.music){if(field.startsWith('score:'))return music?.score_drafts?.[field.slice(6)]??state.scoreSources[field]??'';return String(music?.[field]||'');}
    function conflictFieldLabel(field){const labels={title:L('歌曲标题','Song title'),lyrics:W().lyrics,style_prompt:W().style,notes:L('编曲说明','Arrangement notes'),controlled_lyrics:L('演唱控制词','Controlled lyrics'),exclude_prompt:L('排除词','Exclude'),cover_prompt:L('封面提示词','Cover prompt')};if(labels[field])return labels[field];if(field.startsWith('score:')){const id=field.slice(6),ref=(state.music?.score_refs||[]).find(item=>String(item.id)===id);return `${W().scores} · ${ref?.name||String(ref?.format||'').toUpperCase()||id}`;}return String(field);}
    function syncEditor(node,field){if(!node)return;const value=state.edits[field]?.value??serverValue(field);const displayed=node.tagName==='TEXTAREA'?value.replace(/\r\n?/g,'\n'):value;if(node.value!==displayed)node.value=value;node.disabled=!state.music;const copy=$(`[data-copy="${node.id}"]`);if(copy)copy.disabled=!node.value;}
    function saveStatus(message,error=false){$('#musicSaveStatus').textContent=message;$('#musicSaveStatus').dataset.error=String(error);$('#musicSaveRetry').hidden=!error;}
    function historyMarkup(field){
        const current=serverValue(field);
        return (state.music?.field_versions?.[field]||[]).map(v=>{
            const content=String(v.content??'');
            const active=field==='title'?content.trim()===current.trim():content===current;
            return `<button type="button" class="music-title-choice music-history-item" data-version-field="${escapeHtml(field)}" data-version-id="${escapeHtml(v.id)}" aria-pressed="${active}"><small>V${escapeHtml(v.number)} · ${escapeHtml(timeLabel(v.created_at))}${active?' · '+L('当前','Current'):''}</small><span>${escapeHtml(content.slice(0,160))}</span></button>`;
        }).join('')||`<span class="music-muted">${L('暂无历史','No history')}</span>`;
    }
    function renderContentHistory(){
        const field={lyrics:state.lyricField,style:'style_prompt',notes:'notes'}[state.tab];
        const label=field?conflictFieldLabel(field):L('乐谱','Score');
        $('#musicHistoryHeading').textContent=L(label+'历史',label+' history');
        setMarkup($('#musicContentHistory'),field?historyMarkup(field):L('在乐谱文件列表中选择版本','Choose a version in the score list'));
        setMarkup($('#musicCoverHistory'),historyMarkup('cover_prompt'));
        setMarkup($('#musicExcludeHistory'),historyMarkup('exclude_prompt'));
        renderSongVersionMenus();
    }
    function songMenuField(host){
        const field=host?.dataset.songVersions;
        return field==='active-lyrics'?state.lyricField:field;
    }
    function renderSongVersionMenus(changedField){
        document.querySelectorAll('[data-song-versions]').forEach(host=>{
            const field=songMenuField(host);
            if(changedField&&field!==changedField)return;
            const value=state.edits[field]?.value??serverValue(field);
            const identity=text=>field==='title'?text.trim():text;
            const versions=(state.music?.field_versions?.[field]||[]).map(version=>({
                id:version.id,number:version.number,created_at:version.created_at,
                current:identity(String(version.content??''))===identity(value),
                preview:String(version.content??'').slice(0,160)
            }));
            const fieldLabel=({title:L('标题','Title'),lyrics:L('歌词','Lyrics'),style_prompt:L('风格提示词','Style prompt')})[field]||conflictFieldLabel(field);
            const label=L(fieldLabel+'历史',fieldLabel+' history');
            const save=state.music&&value.trim()&&!versions.some(version=>version.current)?()=>enqueueSave([field]):null;
            versionMenu({host,label,versions,save,restore:id=>restoreVersion(field,id)});
        });
    }
    function captureEdit(node){const field=node.dataset.editField;if(!field||!state.music)return;const previous=state.edits[field];state.edits[field]={base:previous?.base??serverValue(field),value:node.value};const copy=$(`[data-copy="${node.id}"]`);if(copy)copy.disabled=!node.value;keepDrafts();saveStatus(L('未保存','Unsaved'));renderSongVersionMenus(field);clearTimeout(state.editTimer);if(!node.matches(':focus')||!state.composing)state.editTimer=setTimeout(()=>void enqueueSave(),800);}
    function enqueueSave(archiveFields=[]){state.saveQueue=state.saveQueue.then(async()=>{state.saving=true;try{return await saveEdits(archiveFields);}finally{state.saving=false;}}).catch(error=>{saveStatus(error.message,true);return false;});return state.saveQueue;}
    async function saveEdits(archiveFields=[]){
        if(!state.music)return false;
        const sent=JSON.parse(JSON.stringify(state.edits));const keys=Object.keys(sent);if(!keys.length&&!archiveFields.length)return true;
        if(keys.some(field=>{const current=serverValue(field);return current!==sent[field].base&&current!==sent[field].value;})){showConflicts(sent,state.music);throw new Error(L('同一内容已被修改，草稿已保留。请先复制草稿再重新读取。','This content changed elsewhere. Your draft is retained; copy it before reloading.'));}
        let baseRevision=state.music.revision;
        const payload={expected_revision:baseRevision,archive:archiveFields.length>0,archive_fields:archiveFields};
        for(const field of keys){if(field.startsWith('score:')){if(payload.score_edit&&payload.score_edit.reference_id!==field.slice(6))throw new Error(L('请先保存当前乐谱','Save the current score first'));payload.score_edit={reference_id:field.slice(6),source:sent[field].value};}else payload[field]=sent[field].value;}
        saveStatus(L('保存中…','Saving…'));
        let result;
        for(let attempt=0;attempt<2;attempt++){
            try{result=await api(`/api/studio/music/${encodeURIComponent(projectId)}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});break;}
            catch(error){if(error.status!==409||attempt)throw error;
                const latest=await api(`/api/studio/music/${encodeURIComponent(projectId)}`);
                const conflict=keys.some(field=>{const value=serverValue(field,latest);return value!==sent[field].base&&value!==sent[field].value;});
                if(conflict){showConflicts(sent,latest);throw new Error(L('同一内容已被修改，草稿已保留。请先复制草稿再重新读取。','This content changed elsewhere. Your draft is retained; copy it before reloading.'));}
                // Archiving alone must not archive another editor's newer value.
                if(!keys.length&&archiveFields.some(field=>field!=='scores'&&serverValue(field,latest)!==serverValue(field)))throw new Error(L('内容已更新，请重新读取','Content changed; reload first'));
                payload.expected_revision=latest.revision;
            }
        }
        if(!state.music||result.revision>=state.music.revision)state.music=result;
        for(const field of keys){const local=state.edits[field];if(!local)continue;if(local.value===sent[field].value)delete state.edits[field];else local.base=sent[field].value;}
        keepDrafts();
        if(result.score_draft_error){saveStatus(L('草稿已保存，乐谱格式待修正：','Draft saved; score needs correction: ')+result.score_draft_error,true);return false;}
        if(payload.archive){archiveFields.forEach(field=>state.archivePending.delete(field));keepDrafts();}
        saveStatus(L('已保存','Saved'));applyLanguage();
        const selected=result.selected_score_ref_id;
        if(payload.archive&&selected&&selected!==state.scoreId){$('#musicScoreViewer').dataset.scoreId='';state.scoreId=selected;renderScoreDirectory();}
        return true;
    }
    function showConflicts(sent,latest){
        state.conflictLatest=latest;state.conflictSent=sent;state.conflictFields=Object.keys(sent).filter(field=>serverValue(field,latest)!==sent[field].base&&serverValue(field,latest)!==sent[field].value);
        renderConflictDialogText();
        $('#musicConflictMine').value=state.conflictFields.map(field=>sent[field].value).join('\n\n');$('#musicConflictLatest').value=state.conflictFields.map(field=>serverValue(field,latest)).join('\n\n');
        if(!$('#musicConflictDialog').open)$('#musicConflictDialog').showModal();
    }
    async function resolveConflicts(keep){
        try{const latest=await api(musicURL);
            const changed=(state.conflictFields||[]).some(field=>state.edits[field]&&
                (serverValue(field,latest)!==serverValue(field,state.conflictLatest)||state.edits[field].value!==state.conflictSent[field]?.value));
            if(changed){
                const stillConflicts=Object.keys(state.edits).some(field=>{
                    const draft=state.edits[field],remote=serverValue(field,latest);
                    return remote!==draft.base&&remote!==draft.value;
                });
                if(stillConflicts){showConflicts(state.edits,latest);return;}
                state.music=latest;$('#musicConflictDialog').close();applyLanguage();await flushEdits();return;
            }
            state.music=latest;
            for(const field of state.conflictFields||[]){if(!state.edits[field])continue;if(keep)state.edits[field].base=serverValue(field,latest);else{delete state.edits[field];state.archivePending.delete(field.startsWith('score:')?'scores':field);}}
            keepDrafts();$('#musicConflictDialog').close();applyLanguage();if(keep)await flushEdits();else saveStatus(L('已读取最新内容','Latest content loaded'));
        }catch(error){saveStatus(error.message,true);}
    }
    async function flushEdits(){clearTimeout(state.editTimer);return enqueueSave([...state.archivePending]);}
    async function switchTab(tab){if(!await flushEdits())return;setTab(tab);}
    async function chooseScore(id){if(!await flushEdits())return;if(!await updateSelection('selected_score_ref_id',id))return;await inspectScore(id);}
    async function restoreVersion(field,id){
        const observed=state.edits[field]?.value??serverValue(field);
        const changed=L('服务端内容已更新。请核对后再次选择版本。','Saved content changed. Review it and choose a version again.');
        if(state.saveBusy||!await flushEdits()||state.saveBusy)return;
        if(serverValue(field)!==observed){notify(changed,'error');return;}
        state.saveBusy=true;
        try{
            const latest=await api(`${musicURL}/versions/${encodeURIComponent(field)}/${encodeURIComponent(id)}/restore`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:state.music.revision})});
            if(latest.revision>=state.music.revision)state.music=latest;
            saveStatus(L('已保存','Saved'));applyLanguage();
        }catch(error){
            if(error.status===409&&await loadMusic({background:true}))notify(changed,'error');
            else notify(error.message,'error');
        }finally{state.saveBusy=false;}
    }
    function restoreCopyButton(button){
        if(button.dataset.copyIcon)button.innerHTML='<i data-lucide="copy" aria-hidden="true"></i>';
        else if(button.dataset.copyLabel)button.textContent=button.dataset.copyLabel;
        button.title=L('复制','Copy');
        button.setAttribute('aria-label',button.title);
    }
    async function copyText(button,value){
        if(!value)return;
        if(!Object.hasOwn(button.dataset,'copyLabel')){
            button.dataset.copyLabel=button.textContent.trim();
            if(button.querySelector('svg,i'))button.dataset.copyIcon='true';
        }
        const token={};
        clearTimeout(copyTimers.get(button)?.timer);
        copyTimers.set(button,token);
        let copied=false;
        try{await navigator.clipboard.writeText(value);copied=true;}catch(_){}
        if(copyTimers.get(button)!==token)return;
        const label=copied?L('已复制','Copied'):L('复制失败，重试','Copy failed, retry');
        button.title=label;button.setAttribute('aria-label',label);
        button.textContent=label;button.dataset.copyState=copied?'copied':'error';
        token.timer=setTimeout(()=>{
            copyTimers.delete(button);restoreCopyButton(button);refreshIcons();
        },1800);
    }
    function copyEditor(button){
        const node=document.getElementById(button.dataset.copy);
        let value=node?.value;
        if(node?.matches('textarea[data-edit-field]')){
            const field=node.dataset.editField;
            const source=state.edits[field]?.value??serverValue(field);
            if(source.replace(/\r\n?/g,'\n')===value)value=source;
        }
        return copyText(button,value);
    }
    function lyricEditor(){
        return state.lyricField==='lyrics'?$('#musicLyrics'):$('#musicControlledLyrics');
    }
    function renderLyrics(){
        const editor=lyricEditor(),outline=$('#musicLyricsOutline'),preview=$('#musicLyricsPreview');
        const visible=state.lyricPreview;
        $('#musicLyrics').hidden=visible||editor.id!=='musicLyrics';
        $('#musicControlledLyrics').hidden=visible||editor.id!=='musicControlledLyrics';
        $('#musicPureMode').setAttribute('aria-pressed',String(state.lyricField==='lyrics'));
        $('#musicControlledMode').setAttribute('aria-pressed',String(state.lyricField==='controlled_lyrics'));
        $('#musicCueDot').hidden=!$('#musicControlledLyrics').value;
        $('#musicLyricsPreviewToggle').setAttribute('aria-pressed',String(visible));
        $('#musicLyricsCopy').dataset.copy=editor.id;
        $('#musicLyricsCopy').disabled=!editor.value;
        preview.hidden=!visible;
        const key=JSON.stringify([editor.id,editor.value,visible,lang()]);
        if(outline.dataset.content===key)return;
        outline.dataset.content=key;
        outline.replaceChildren();preview.replaceChildren();
        let offset=0;
        editor.value.split('\n').forEach(line=>{
            const position=offset;
            offset+=line.length+1;
            const cue=line.match(/^\s*\[\((.*)\)\]\s*$/);
            const section=!cue&&line.match(/^\s*\[([^\]]+)\]\s*$/);
            if(section){
                const [name,...cues]=section[1].split('｜').map(part=>part.trim());
                const heading=element('h3',name);
                cues.filter(Boolean).forEach(text=>heading.append(element('span',text,'music-cue')));
                if(visible)preview.append(heading);
                outline.append(action(name,()=>{
                    if(visible){heading.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});return;}
                    editor.focus({preventScroll:true});editor.setSelectionRange(position,position+line.length);
                    // Match the editor's wrapping when locating a section beyond the viewport.
                    const mirror=element('div',editor.value.slice(0,position)+'\u200b');
                    const style=getComputedStyle(editor);
                    Object.assign(mirror.style,{position:'absolute',visibility:'hidden',width:editor.clientWidth+'px',
                        padding:style.padding,font:style.font,lineHeight:style.lineHeight,whiteSpace:'pre-wrap',overflowWrap:'break-word'});
                    editor.after(mirror);
                    const top=mirror.offsetHeight-parseFloat(style.lineHeight);
                    mirror.remove();
                    if(editor.scrollHeight>editor.clientHeight+2){
                        editor.scrollTop=Math.max(0,top-24);editor.scrollIntoView({block:'nearest'});
                    }else{
                        const panel=$('#musicPanelLyrics');
                        panel.scrollTop+=editor.getBoundingClientRect().top-panel.getBoundingClientRect().top+top-35;
                    }
                },'music-outline-choice'));
            }else if(visible&&cue){
                preview.append(element('p',cue[1].split('｜').map(text=>text.trim()).join(' · '),'music-cue-line'));
            }else if(visible){
                const paragraph=element('p');
                for(const piece of line.split(/(?<!\s)( )(?!\s)/))paragraph.append(piece===' '?element('span',' ','music-breath'):document.createTextNode(piece));
                if(!line)paragraph.append(element('br'));
                preview.append(paragraph);
            }
        });
    }
    function styleBlocks(value){
        const labels=[['Global Metadata'],['Vocal Details','Motif / Front Identity'],['Arrangement']];
        const blocks=labels.map(([title])=>({title,body:'',present:false}));
        const header=/^[ \t]*(?:#{1,6}[ \t]*)?(?:\d+[.)][ \t]*)?(?:\*\*)?(?:\[|【)?(Global Metadata|Vocal Details|Motif\s*\/\s*Front Identity|Arrangement)(?:\]|】)?(?:\*\*)?[ \t]*(?=[:：\-—]|\r?$)(?:[:：\-—][ \t]*(?:\*\*)?)?/gim;
        const matches=[...value.matchAll(header)];
        matches.forEach((match,index)=>{
            const label=match[1].replace(/\s*\/\s*/,' / ');
            const slot=labels.findIndex(list=>list.some(text=>text.toLowerCase()===label.toLowerCase()));
            blocks[slot].title=labels[slot].find(text=>text.toLowerCase()===label.toLowerCase());
            blocks[slot].present=true;
            blocks[slot].body=value.slice(match.index+match[0].length,matches[index+1]?.index??value.length).trim();
        });
        return blocks;
    }
    function renderStyle(){
        const editor=$('#musicStyle'),preview=$('#musicStylePreview'),count=Array.from(editor.value).length;
        const meter=$('#musicStyleBudget'),label=count+L(' / 1000 码点',' / 1000 codepoints');
        $('#musicStyleCount').textContent=label;
        meter.setAttribute('aria-valuenow',String(Math.min(count,1000)));
        meter.setAttribute('aria-valuetext',label);
        meter.dataset.level=count>1000?'over':count>900?'near':'within';
        $('#musicStyleFill').style.width=Math.min(100,count/10)+'%';
        $('#musicStylePreviewToggle').setAttribute('aria-pressed',String(state.stylePreview));
        editor.hidden=state.stylePreview;preview.hidden=!state.stylePreview;
        const fields=$('#musicStyleFields');
        fields.hidden=state.stylePreview;
        const key=JSON.stringify([editor.value,state.stylePreview,lang()]);
        if(preview.dataset.content===key)return;
        preview.dataset.content=key;
        const blocks=styleBlocks(editor.value);
        fields.replaceChildren(...blocks.map(block=>{
            const indicator=element('span',block.title,'music-badge');
            indicator.dataset.present=String(block.present);
            indicator.title=block.present?L('已识别','Detected'):L('未识别','Missing');
            return indicator;
        }));
        preview.replaceChildren();
        if(!state.stylePreview)return;
        blocks.forEach(block=>{
            const card=element('article'),header=element('div',null,'music-field-label');
            const copy=action(L('复制','Copy'),event=>copyText(event.currentTarget,block.body));
            copy.disabled=!block.body;
            header.append(element('h3',block.title),copy);
            card.append(header,element('pre',block.body||L('暂无此段','No text for this section'),'music-muted'));
            preview.append(card);
        });
        if(editor.value&&!blocks.some(block=>block.present))preview.append(element('pre',editor.value));
    }
    function markdownInline(node,value){
        const tokens=/\*\*[^*\n]+\*\*|\x60[^\x60\n]+\x60|\[(?<label>[^\]\n]+)\]\((?<url>[^\s)]+)\)|(?<bare>https?:\/\/[^\s<>"'\x60，。！？；：、（）《》“”‘’]+)/gi;
        let cursor=0;
        for(const match of value.matchAll(tokens)){
            node.append(document.createTextNode(value.slice(cursor,match.index)));
            const token=match[0];
            if(token.startsWith('**'))node.append(element('strong',token.slice(2,-2)));
            else if(token.startsWith('\x60'))node.append(element('code',token.slice(1,-1)));
            else{
                let {label,url}=match.groups;
                const {bare}=match.groups;
                if(bare){
                    url=bare.replace(/[.,!?;:]+$/,'');
                    const extraClosers=(url.match(/\)/g)||[]).length-(url.match(/\(/g)||[]).length;
                    if(extraClosers>0)url=url.replace(/\)+$/,suffix=>suffix.slice(0,Math.max(0,suffix.length-extraClosers)));
                    label=url;
                }
                try{
                    if(!/^https?:\/\//i.test(url))throw new Error();
                    const link=element('a',label);
                    link.href=new URL(url).href;link.target='_blank';link.rel='noopener noreferrer';
                    node.append(link);
                    if(bare&&bare!==url)node.append(document.createTextNode(bare.slice(url.length)));
                }catch(_){node.append(document.createTextNode(token));}
            }
            cursor=match.index+token.length;
        }
        node.append(document.createTextNode(value.slice(cursor)));
    }
    function renderMarkdown(host,value){
        const lines=value.split(/\r?\n/);
        const cells=line=>line.trim().replace(/^\||\|$/g,'').split('|').map(text=>text.trim());
        host.replaceChildren();
        for(let i=0;i<lines.length;){
            const line=lines[i],heading=line.match(/^(#{1,3})\s+(.+)$/);
            if(!line.trim()){i++;continue;}
            if(heading){
                const title=element('h'+(heading[1].length+1));markdownInline(title,heading[2]);host.append(title);i++;
            }else if(/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)){host.append(element('hr'));i++;
            }else if(/^\s*[-+*]\s+/.test(line)){
                const list=element('ul');
                while(i<lines.length&&/^\s*[-+*]\s+/.test(lines[i])){
                    const item=element('li');markdownInline(item,lines[i++].replace(/^\s*[-+*]\s+/,''));list.append(item);
                }
                host.append(list);
            }else if(line.includes('|')&&lines[i+1]?.includes('|')&&cells(lines[i+1]).every(cell=>/^:?-{3,}:?$/.test(cell))){
                const wrap=element('div',null,'music-table-wrap'),table=element('table'),head=table.createTHead(),body=table.createTBody();
                const headers=cells(line);
                const row=head.insertRow();
                for(const cell of headers){const th=element('th');th.scope='col';markdownInline(th,cell);row.append(th);}
                i+=2;
                while(i<lines.length&&lines[i].includes('|')){
                    const row=body.insertRow(),values=cells(lines[i++]);
                    headers.forEach((_,index)=>markdownInline(row.insertCell(),values[index]||''));
                }
                wrap.append(table);host.append(wrap);
            }else{
                const paragraph=element('p');markdownInline(paragraph,line);host.append(paragraph);i++;
            }
        }
    }
    function renderNotes(){
        const editor=$('#musicNotes'),preview=$('#musicNotesPreview');
        if(state.notesPreview==null&&state.music)state.notesPreview=Boolean(editor.value.trim());
        editor.hidden=Boolean(state.notesPreview);preview.hidden=!state.notesPreview;
        $('#musicNotesToggle').textContent=state.notesPreview?L('编辑','Edit'):L('Markdown 预览','Markdown preview');
        if(state.notesPreview&&preview.dataset.content!==editor.value){
            preview.dataset.content=editor.value;renderMarkdown(preview,editor.value);
        }
    }
    function bindEditing(){
        document.querySelector('.music-main').addEventListener('input',event=>{if(event.target.matches('[data-edit-field]')){const field=event.target.dataset.editField;state.archivePending.add(field.startsWith('score:')?'scores':field);captureEdit(event.target);}});
        document.querySelector('.music-main').addEventListener('focusout',event=>{
            const fromMenu=event.target.closest('[data-song-versions]');
            const field=event.target.dataset.editField||songMenuField(fromMenu);
            if(!field||event.target.isComposing||!state.archivePending.has(field.startsWith('score:')?'scores':field))return;
            if(songMenuField(event.relatedTarget?.closest('[data-song-versions]'))===field)return;
            void flushEdits();
        });
        document.querySelector('.music-main').addEventListener('compositionstart',()=>{state.composing=true;clearTimeout(state.editTimer);});
        document.querySelector('.music-main').addEventListener('compositionend',event=>{state.composing=false;if(event.target.matches('[data-edit-field]'))captureEdit(event.target);});
        document.querySelector('.music-main').addEventListener('keydown',event=>{const card=event.target.closest('[data-audio-select]');if(card===event.target&&['Enter',' '].includes(event.key)){event.preventDefault();void updateSelection('selected_audio_variant_id',card.dataset.audioSelect);}});
        $('#musicSaveRetry').onclick=()=>void flushEdits();
        $('#musicKeepMine').onclick=()=>void resolveConflicts(true);$('#musicUseLatest').onclick=()=>void resolveConflicts(false);$('#musicConflictClose').onclick=()=>$('#musicConflictDialog').close();
        window.addEventListener('beforeunload',event=>{keepDrafts();if(Object.keys(state.edits).length){event.preventDefault();event.returnValue='';}});
        document.addEventListener('visibilitychange',()=>{if(document.hidden)void flushEdits();});
        if(Object.keys(state.edits).length){for(const key of Object.keys(state.edits))state.archivePending.add(key.startsWith('score:')?'scores':key);saveStatus(L('已恢复未保存草稿','Recovered unsaved draft'));}
    }
    const mv=window.StudioMusicMV?.mount({
        url:musicURL,projectId,$,L,lang,api,apiError,element,action,copyText,safeMediaUrl,versionMenu,play:loadAudio,
        music:()=>state.music,flush:flushEdits,refreshMusic:()=>loadMusic({background:true}),
        switchStage:stage=>switchStage(stage),
        refreshTimelineAudio:(target,lines)=>{
            if(state.activeAudio?.id!==target.id||safeMediaUrl(state.activeAudio)!==safeMediaUrl(target))return;
            state.activeAudio={...state.activeAudio,timed_lyrics:lines};renderTimedLyrics(state.activeAudio);
        }
    });
    async function switchStage(stage){
        if(stage===state.stage)return true;
        if(state.stage==='song'&&!await flushEdits())return false;
        if(state.stage!=='song'&&!await mv?.flush())return false;
        state.stage=stage;
        document.querySelectorAll('[data-stage]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.stage===stage)));
        $('#musicSongStage').hidden=stage!=='song';
        $('#musicMVStage').hidden=stage==='song';
        if(stage!=='song')void mv?.show(stage);
        return true;
    }
    function showDrawerTab(tasks){
        $('#musicDrawerHistory').hidden=tasks;
        $('#musicTaskHistory').hidden=!tasks;
        for(const [id,active] of [['#musicDrawerHistoryTab',!tasks],['#musicDrawerTasksTab',tasks]]){
            $(id).classList.toggle('active',active);$(id).setAttribute('aria-selected',String(active));$(id).tabIndex=active?0:-1;
        }
    }
    function bind(){
        const mediaToggle=$('#musicRailToggle');
        const compactMedia=window.matchMedia('(max-width: 760px)');
        const mediaExpanded={desktop:false,mobile:false};
        const currentLayout=()=>compactMedia.matches?'mobile':'desktop';
        const syncMedia=()=>{
            const open=mediaExpanded[currentLayout()];
            mediaToggle.setAttribute('aria-expanded',String(open));
            $('#musicMediaRail').hidden=!open;
        };
        mediaToggle.addEventListener('click',()=>{
            const layout=currentLayout();
            mediaExpanded[layout]=!mediaExpanded[layout];
            syncMedia();
        });
        compactMedia.addEventListener('change',syncMedia);
        syncMedia();
        bindVersionMenus();
        $('#musicBack').hidden=window.top!==window;
        $('#musicRefreshButton').addEventListener('click',()=>{void Promise.all([loadMusic(),loadProjectName(),loadGenerationHistory()]);});
        $('#musicLanguageButton').addEventListener('click',()=>window.StudioI18n?.toggle?.());
        $('#musicThemeButton').addEventListener('click',()=>{const appearance=document.documentElement.dataset.studioAppearance||'light';window.StudioTheme?.set?.(appearance==='dark'?'light':'dark');});
        document.querySelectorAll('[data-stage]').forEach(button=>button.onclick=()=>void switchStage(button.dataset.stage));
        $('#musicHistoryOpen').onclick=()=>{showDrawerTab(false);$('#musicDrawer').showModal();};
        $('#musicDrawerHistoryTab').onclick=()=>showDrawerTab(false);
        $('#musicDrawerTasksTab').onclick=()=>showDrawerTab(true);
        $('#musicDrawerClose').onclick=()=>$('#musicDrawer').close();
        $('#musicDrawer').addEventListener('click',event=>{
            const drawer=event.currentTarget;
            if(event.target===drawer&&event.clientX<drawer.getBoundingClientRect().left)drawer.close();
        });
        const chooseLyrics=async field=>{
            if(field===state.lyricField||!await flushEdits())return;
            state.lyricField=field;renderLyrics();renderContentHistory();
        };
        $('#musicPureMode').onclick=()=>void chooseLyrics('lyrics');
        $('#musicControlledMode').onclick=()=>void chooseLyrics('controlled_lyrics');
        $('#musicLyricsPreviewToggle').onclick=()=>{state.lyricPreview=!state.lyricPreview;renderLyrics();};
        $('#musicStylePreviewToggle').onclick=()=>{state.stylePreview=!state.stylePreview;renderStyle();};
        const toggleNotes=()=>{
            state.notesPreview=!state.notesPreview;renderNotes();
            if(!state.notesPreview)$('#musicNotes').focus({preventScroll:true});
        };
        $('#musicNotesToggle').onclick=toggleNotes;
        $('#musicNotesPreview').addEventListener('dblclick',event=>{if(!event.target.closest('a'))toggleNotes();});
        $('.music-tabs').addEventListener('keydown',event=>{
            if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
            const tabs=[...document.querySelectorAll('[data-music-tab]')],index=tabs.indexOf(event.target);
            if(index<0)return;
            event.preventDefault();
            const next={Home:0,End:tabs.length-1,ArrowLeft:(index+tabs.length-1)%tabs.length,ArrowRight:(index+1)%tabs.length}[event.key];
            void flushEdits().then(saved=>{if(saved)setTab(tabs[next].dataset.musicTab,{focus:true});});
        });
        $('.music-main').addEventListener('input',event=>{
            switch(event.target.id){
                case 'musicLyrics':case 'musicControlledLyrics':renderLyrics();break;
                case 'musicStyle':renderStyle();break;
                case 'musicCurrentTitle':$('#musicSleeveTitle').textContent=event.target.value||W().noTitle;break;
            }
        });
        document.addEventListener('click',event=>{
            const retry=event.target.closest('#musicRetry');if(retry){void loadMusic();return;}
            const tab=event.target.closest('[data-music-tab]');if(tab){void switchTab(tab.dataset.musicTab);return;}
            const version=event.target.closest('[data-version-id]');if(version){void restoreVersion(version.dataset.versionField,version.dataset.versionId);return;}
            const copy=event.target.closest('[data-copy]');if(copy){void copyEditor(copy);return;}
            const zoom=event.target.closest('[data-cover-zoom]');
            if(zoom){
                const ref=state.music.cover_variants.find(v=>String(v.id)===zoom.dataset.coverZoom),url=safeMediaUrl(ref);
                if(!url)return;
                state.coverTrigger=zoom;$('#musicCoverFull').src=url;
                $('#musicCoverPreview').showModal();return;
            }
            const coverDownload=event.target.closest('[data-cover-download]');
            if(coverDownload){
                const ref=state.music?.cover_variants?.find(v=>String(v.id)===coverDownload.dataset.coverDownload);
                if(ref)void downloadRef(ref);
                return;
            }
            const download=event.target.closest('[data-score-download]');
            if(download){
                const id=download.dataset.scoreDownload,ref=state.music.score_refs.find(v=>String(v.id)===id),editor=$('#musicScoreSource');
                if(editor&&state.scoreId===id){
                    const field=editor.dataset.editField,source=state.edits[field]?.value??serverValue(field);
                    const url=URL.createObjectURL(new Blob([source],{type:'text/plain;charset=utf-8'}));
                    const link=document.createElement('a');link.href=url;link.download=fileName(ref?.name||'score.'+ref?.format);link.click();
                    setTimeout(()=>URL.revokeObjectURL(url),1000);
                }else void downloadRef(ref);
                return;
            }
            const title=event.target.closest('[data-title-id]');if(title){if(title.dataset.titleId)void updateSelection('selected_title_candidate_id',title.dataset.titleId);return;}
            const cover=event.target.closest('[data-cover-id]');if(cover){if(cover.dataset.coverId)void updateSelection('selected_cover_variant_id',cover.dataset.coverId);return;}
            const score=event.target.closest('[data-score-id]');if(score){void chooseScore(score.dataset.scoreId);return;}
            const audioButton=event.target.closest('[data-audio-action]');
            if(audioButton){
                const item=(state.music?.audio_variants||[]).find(ref=>String(ref.id)===String(audioButton.dataset.audioId));
                if(!item)return;
                if(audioButton.dataset.audioAction==='download')void downloadRef(item);
                else loadAudio(item,{open:audioButton.dataset.audioAction==='expand'});
                return;
            }
            const selectAudio=event.target.closest('[data-audio-select]');if(selectAudio){void updateSelection('selected_audio_variant_id',selectAudio.dataset.audioSelect);return;}
            const refButton=event.target.closest('[data-reference-play],[data-reference-download]');
            if(refButton){
                const id=refButton.dataset.referencePlay||refButton.dataset.referenceDownload;
                const item=(state.music?.reference_audio_refs||[]).find(ref=>String(ref.id)===String(id));
                if(!item)return;
                if(refButton.dataset.referencePlay)loadAudio(item,{open:true});
                else void downloadRef(item);
            }
        });
        bindEditing();
        $('#musicCoverClose').onclick=()=>$('#musicCoverPreview').close();
        $('#musicCoverPreview').addEventListener('close',()=>{
            const trigger=state.coverTrigger?.isConnected?state.coverTrigger:[...document.querySelectorAll('[data-cover-zoom]')].find(node=>node.dataset.coverZoom===state.coverTrigger?.dataset.coverZoom);
            (trigger||$('[data-cover-zoom], #musicCoverList summary'))?.focus({preventScroll:true});
        });
        const audio=$('#musicAudioElement');
        const toggle=()=>audio.paused?audio.play().catch(()=>notify(W().playError,'error')):audio.pause();
        $('#musicMiniToggle').onclick=toggle;$('#musicExpandedToggle').onclick=toggle;
        $('#musicPlayButton').onclick=()=>{
            const track=songMaster();
            if(!track)return;
            if(state.activeAudio?.id===track.id){openPlayer();if(audio.paused)void toggle();}
            else loadAudio(track,{open:true});
        };
        $('#musicOpenPlayer').onclick=openPlayer;
        $('#musicPlayerClose').onclick=()=>$('#musicPlayerDialog').close();
        $('#musicPlayerDownload').onclick=()=>void downloadRef(state.activeAudio);
        $('#musicPlaybackRate').onclick=()=>{
            const rates=[.75,1,1.25];audio.playbackRate=rates[(rates.indexOf(audio.playbackRate)+1)%rates.length];syncPlayer();
        };
        $('#musicLoopToggle').onclick=()=>{if(state.loop)state.loop.enabled=!state.loop.enabled;syncPlayer();};
        const clearLoop=()=>{state.loop=null;syncPlayer();};
        $('#musicMiniLoop').onclick=clearLoop;$('#musicLoopClear').onclick=clearLoop;
        $('#musicMiniSeek').oninput=event=>seekFromRange(event.currentTarget);
        $('#musicExpandedSeek').oninput=event=>seekFromRange(event.currentTarget);
        for(const type of ['timeupdate','durationchange','play','pause','seeked','ratechange'])audio.addEventListener(type,syncPlayer);
        audio.addEventListener('loadedmetadata',()=>{applyPendingSeek();syncPlayer();});
        audio.addEventListener('ended',()=>{
            if(state.loop?.enabled&&state.loop.start<audio.duration){
                audio.currentTime=state.loop.start;void audio.play().catch(()=>notify(W().playError,'error'));
            }
            syncPlayer();
        });
        window.addEventListener('studio-lang-change',applyLanguage);
        window.addEventListener('studio-theme-change',()=>{if(state.music?.score_refs?.find(ref=>String(ref.id)===state.scoreId)?.format==='midi'&&state.tab==='scores')void inspectScore(state.scoreId);});
        window.addEventListener('message',event=>{if(event.origin!==location.origin||event.source!==window.parent)return;if(event.data?.type==='studio-lang'&&event.data.lang)window.StudioI18n?.set?.(event.data.lang);if(event.data?.type==='studio-theme')window.StudioTheme?.applyPreference?.(event.data.preference);});
        window.addEventListener('focus',()=>{void Promise.all([loadMusic({background:true}),loadGenerationHistory()]);});
        document.addEventListener('visibilitychange',()=>{if(!document.hidden){void Promise.all([loadMusic({background:true}),loadGenerationHistory()]);}});
    }
    async function initialize(){
        refreshIcons();bind();applyLanguage();
        if(!projectId){setStatus(W().missingId,'error');return;}
        $('#musicProjectName').textContent=W().reading;
        await Promise.all([loadMusic(),loadProjectName(),loadGenerationHistory()]);
        if(state.archivePending.size)void flushEdits();
        state.pollTimer=window.setInterval(()=>{if(!document.hidden){for(const purpose of ['song','cover']){const active=currentGeneration(purpose);if(active?.run_id)void pollGeneration(active.run_id,{background:true});}}},12000);
        state.refreshTimer=window.setInterval(()=>{if(!document.hidden)void loadMusic({background:true});},25000);
    }
    initialize();
})();
