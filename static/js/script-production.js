/* The production view displays saved screenplay parts. */
window.ScriptProduction=function({api,post,commandPayload,projectId,root,L,esc,icons,treeButton,treeDisclosure,beforeNavigate,selectOutline,closeDrawerForOverlay,setStatus,validCommandReceipt}){
    const $=id=>document.getElementById(id), nav=$('smPartsNav'),reader=$('smPartsReader');
    const summary=$('smPartsSummary'),collapsedEpisodes=new Set();
    let view='script', track={episodes:[],revision:0},assets=[],epoch=0,currentPartId='',currentAssetId='',revision=0;
    const assetGroups=[
        ['character','人物资产','Character assets','user-round'],
        ['scene','场景资产','Scene assets','map-pin'],
        ['prop','道具资产','Prop assets','box'],
        ['state','状态资产','State assets','layers'],
        ['voice','音色资产','Voice assets','mic'],
        ['video','视频资产','Video assets','video'],
        ['','待分类','Unclassified','folder']
    ];
    const collapsedAssets=new Set();
    let selectedCategory=null;
    const drafts=new Map(),composing=new Set();
    let saveTimer,saveInFlight=null;
    const itemsForView=()=>view==='assets'?assets:all();
    const bodyField=()=>view==='prompts'?'video_prompt':view==='parts'?'working_body_markdown':'body_markdown';
    const bodyValue=item=>item?.[bodyField()]??(view==='parts'?item?.body_markdown:'')??'';
    function bodyEditor(item,label){
        const value=drafts.get(item.id)?.value??bodyValue(item);
        const sizing=CSS.supports('field-sizing','content')?'':' data-autosize-value="'+esc(value)+'"';
        return '<div class="sm-script-input"'+sizing+'><textarea data-production-body="'+esc(item.id)+'" class="sm-markdown-input sm-inline-input" aria-label="'+
            esc(label)+'" spellcheck="false">\n'+esc(value)+'</textarea></div><div data-save-feedback="'+esc(item.id)+'" aria-live="polite"></div>';
    }
    function feedback(d){
        const el=reader.querySelector('[data-save-feedback="'+CSS.escape(d.id)+'"]');
        if(!el)return;
        const issue=d.error||'';
        el.innerHTML=issue?'<p class="sm-inline-error">'+esc(issue)+'</p>'+(d.conflict?
            tool('discard',d.id,L('放弃本页修改，读取已保存正文','Discard local changes and reload')):
            tool('retry',d.id,L('重试保存','Retry save'))):drafts.has(d.id)?esc(d.pending?L('正在保存…','Saving…'):L('待保存','Unsaved')):'';
    }
    function operation(item,value){
        if(view==='assets')return ['save_asset_prompt',{asset_id:item.id,name:item.name,body_markdown:value}];
        const episode=track.episodes.find(ep=>ep.parts.some(p=>p.id===item.id));
        return [view==='parts'?'set_part_working_text':'set_video_prompt',{episode_id:episode.id,part_id:item.id,body_markdown:value}];
    }
    function changeBody(input){
        const id=input.dataset.productionBody,item=itemsForView().find(row=>row.id===id);
        if(!item)return;
        ++epoch;
        let d=drafts.get(id);
        if(!d){
            d={id,item,base:bodyValue(item),baseRev:revision,spans:JSON.stringify(item.source_spans||[]),working:item.working_body_markdown};
            drafts.set(id,d);
        }
        d.value=input.value;
        if(input.parentElement.hasAttribute('data-autosize-value'))input.parentElement.dataset.autosizeValue=d.value;
        if(view==='prompts'){
            const section=reader.querySelector('[aria-labelledby="smRefTitle"]');
            if(section)section.outerHTML=referenceSection({...item,video_prompt:d.value});
        }
        clearTimeout(saveTimer);
        if(!d.pending&&!d.error&&d.base===d.value)drafts.delete(id);
        feedback(d);
        if(!composing.size)saveTimer=setTimeout(()=>void flush(),800);
    }
    reader.addEventListener('input',event=>{if(event.target.matches('[data-production-body]'))changeBody(event.target);});
    reader.addEventListener('compositionstart',event=>{
        if(event.target.matches('[data-production-body]')){composing.add(event.target.dataset.productionBody);clearTimeout(saveTimer);}
    });
    reader.addEventListener('compositionend',event=>{
        if(event.target.matches('[data-production-body]')){composing.delete(event.target.dataset.productionBody);changeBody(event.target);}
    });
    async function saveDraft(d){
        if(!d.pending){
            const [action,args]=operation(d.item,d.value);
            d.pending=commandPayload(action,args,null,d.baseRev);
        }
        const payload=d.pending;
        feedback(d);
        let receipt;
        try{receipt=await post(root+'/commands',payload);}
        catch(error){
            if(error.status===409){
                d.pending=null;
                const latest=await api(root+(view==='assets'?'/production-assets':'/production-parts'),{cache:'no-store'});
                const rows=view==='assets'?latest.assets:latest.episodes.flatMap(ep=>ep.parts);
                const remote=rows.find(r=>r.id===d.id);
                if(!remote||bodyValue(remote)!==d.base||JSON.stringify(remote.source_spans||[])!==d.spans||
                        (view==='prompts'&&remote.working_body_markdown!==d.working)){
                    d.conflict=true;
                    throw new Error(L('此项正文或来源已变更。草稿保留在文本框中，可先复制再读取已保存正文。','The text or its source changed. Copy your draft before reloading.'));
                }
                d.baseRev=latest.revision;
                d.item=remote;
                if(d.rebased)throw error;
                d.rebased=true;
                return saveDraft(d);
            }
            if(error.status&&error.status<500){d.pending=null;throw error;}
            receipt=await api(root+'/commands/'+encodeURIComponent(payload.request_id)).catch(()=>null);
        }
        if(!validCommandReceipt(receipt,payload))throw new Error(L('保存回执待确认。请重试以恢复本次保存。','Save unconfirmed. Retry to recover this save.'));
        d.base=payload.args.body_markdown;
        const cached=itemsForView().find(item=>item.id===d.id);
        if(cached)cached[bodyField()]=d.base;
        if(revision===payload.expected_revision)revision=receipt.revision;
        d.baseRev=receipt.revision;d.pending=null;d.rebased=false;
        if(d.base===d.value)drafts.delete(d.id);
        feedback(d);
    }
    async function drain(){
        while(drafts.size&&!composing.size){
            const d=drafts.values().next().value;
            if(d.error)return false;
            try{await saveDraft(d);}
            catch(error){d.error=error.message;feedback(d);return false;}
        }
        return !composing.size&&!drafts.size;
    }
    function flush(){
        clearTimeout(saveTimer);
        if(!saveInFlight)saveInFlight=drain().finally(()=>{saveInFlight=null;});
        return saveInFlight;
    }
    const all=()=>track.episodes.flatMap(ep=>ep.parts);
    const run=fn=>async event=>{try{await fn(event);}catch(error){setStatus(error.message,'error');}};
    function exceedsDurationLimit(part){
        return part.upper_bound_sec!=null&&part.upper_bound_sec>(part.target_cap_sec??30);
    }
    function durationRange(min,max,unit){
        return (min===max?min:min+'–'+max)+unit;
    }
    function hasCurrentEstimate(part){
        return part.status==='current'&&Number.isFinite(part.estimate_min_sec)&&Number.isFinite(part.estimate_max_sec);
    }
    function badge(p){
        if(p.status==='needs_recheck')return ['warn',L('↻ 原文已改 · 待复核','↻ Source changed · review')];
        if(p.status==='empty')return ['danger',L('✕ 正文为空','✕ Empty text')];
        if(!hasCurrentEstimate(p))return ['neutral',L('待估时','Timing pending')];
        const time=durationRange(p.estimate_min_sec,p.estimate_max_sec,L(' 秒',' s'));
        if(exceedsDurationLimit(p))return ['danger',time+L(' · ✕ 超限，上界 ',' · ✕ Over limit, upper bound ')+p.upper_bound_sec+L(' 秒',' s')];
        if(p.estimate_min_sec<10)return ['warn',time+L(' · ⚠ 偏短',' · ⚠ Short')];
        return ['good','✓ '+time];
    }
    function durationBadge(part,label=''){
        const [tone,status]=badge(part);
        return '<span class="sm-part-badge '+tone+'">'+esc(label+status)+'</span>';
    }
    function renderDirectory(parts){
        const timed=parts.filter(hasCurrentEstimate);
        const format=new Intl.NumberFormat(L('zh-CN','en'),{minimumFractionDigits:1,maximumFractionDigits:1});
        const minutes=field=>format.format(timed.reduce((sum,part)=>sum+part[field],0)/60);
        const missing=parts.length-timed.length;
        const overLimit=timed.filter(exceedsDurationLimit).length;
        const duration=timed.length?durationRange(minutes('estimate_min_sec'),minutes('estimate_max_sec'),L(' 分钟',' min')):'';
        const stats=[parts.length+L(' 段',' parts'),missing?missing+L(' 段待估时',' awaiting estimates'):'',
            overLimit?overLimit+L(' 段超限',' over limit'):''].filter(Boolean).join(' · ');
        const durationLabel=missing?L('已估时长','Estimated so far'):L('总时长预估','Estimated total');
        summary.innerHTML=(duration?'<span>'+esc(durationLabel)+'</span><strong>'+esc(duration)+'</strong>':'')+
            '<p>'+esc(stats)+'</p>';

        if(!parts.some(part=>part.id===currentPartId))currentPartId=parts[0]?.id||'';
        const scrollTop=nav.scrollTop;
        nav.innerHTML=track.episodes.filter(episode=>episode.parts.length).map(episode=>{
            const open=!collapsedEpisodes.has(episode.id);
            const disclosure=treeDisclosure(episode.id,open,episode.title);
            const episodeButton=treeButton('production-episode',episode.id,episode.title,'clapperboard',false,0);
            const children=episode.parts.map(part=>'<div class="sm-tree-row">'+
                treeButton('production-part',part.id,part.part_code,'file-text',part.id===currentPartId,1)+'</div>').join('');
            return '<div class="sm-tree-group"><div class="sm-tree-row">'+disclosure+episodeButton+
                '</div><div class="sm-tree-children"'+(open?'':' hidden')+'>'+children+'</div></div>';
        }).join('');
        nav.scrollTop=scrollTop;
        icons();
    }
    function tool(attribute,id,label){
        return '<button type="button" class="sm-action-button" data-'+attribute+'="'+esc(id)+'">'+esc(label)+'</button>';
    }
    const copyFeedback=new WeakMap();
    async function copyWithFeedback(button,body){
        const previous=copyFeedback.get(button);
        clearTimeout(previous?.timer);
        const attempt={label:previous?.label??button.textContent};
        copyFeedback.set(button,attempt);
        button.textContent=attempt.label;
        try{
            await navigator.clipboard.writeText(body);
            if(copyFeedback.get(button)!==attempt)return;
            button.textContent=L('已复制','Copied');
        }catch(error){
            if(copyFeedback.get(button)!==attempt)return;
            button.textContent=L('复制失败，可重试','Copy failed. Retry');
        }
        attempt.timer=setTimeout(()=>{
            button.textContent=attempt.label;
            copyFeedback.delete(button);
        },1500);
    }
    function sourceNote(p){
        const names=new Map([...new Set(p.source_spans.map(s=>s.scene_id))].map((id,i)=>[id,p.scene_titles[i]]));
        return p.source_spans.map((span,i)=>{
            const numbers=p.source_segment_numbers?.[i]||[];
            const segments=numbers.length?L('第 '+numbers.join('、')+' 段','segment '+numbers.join(', ')):'';
            const range=Number.isInteger(span.start)&&Number.isInteger(span.end)&&span.end>span.start?L('第 '+(span.start+1)+'–'+span.end+' 字','characters '+(span.start+1)+'–'+span.end):'';
            return [names.get(span.scene_id),segments,range].filter(Boolean).join(' · ');
        }).join(' → ');
    }
    function renderParts(parts){
        const opened=new Map([...reader.querySelectorAll('details')].map(d=>[d.dataset.note,d.open]));
        reader.innerHTML=parts.map((p,i)=>{
            const ids=[...new Set(p.source_spans.map(s=>s.scene_id))];
            const notes=[p.part_title,sourceNote(p),p.design_note].filter(Boolean).map(line=>'<p>'+esc(line)+'</p>').join('');
            return '<article class="sm-script-sheet sm-part-card" id="card-'+esc(p.id)+'"><header><h2>'+esc(p.part_code)+'</h2><div class="sm-part-tools">'+durationBadge(p)+tool('copy',p.id,L('复制本段','Copy part'))+'</div></header><div class="sm-part-tools">'+ids.map((id,j)=>tool('scene',id,p.scene_titles[j])).join('')+
                tool('prompt',p.id,L('视频提示词','Video prompt'))+'</div><details data-note="'+esc(p.id)+'" '+((opened.get(p.id)??(i===0))?'open':'')+'><summary>'+esc(L('分段设计说明','Production notes'))+'</summary>'+notes+'</details>'+(p.working_text_needs_review?'<p class="sm-part-badge warn">'+esc(L('分段来源已变，请复核制作用稿','Part source changed. Review the working text.'))+'</p>':'')+bodyEditor(p,L('分段制作用稿','Part working text'))+'</article>';
        }).join('')||'<p class="sm-script-sheet">'+esc(L('尚无视频分段','No production parts yet'))+'</p>';
    }
    function renderAssets(){
        if(selectedCategory===''&&!assets.some(a=>!a.category))selectedCategory=null;
        let selected=assets.find(a=>a.id===currentAssetId);
        if(!selected){
            selected=selectedCategory===null?assets[0]:assets.find(a=>(a.category||'')===selectedCategory);
            currentAssetId=selected?.id||'';
        }
        if(selected)selectedCategory=selected.category||'';
        const scroll=nav.scrollTop;
        nav.innerHTML=assetGroups.map(([category,zh,en,icon])=>{
            const items=assets.filter(a=>(a.category||'')===category);
            if(!category&&!items.length)return '';
            const label=L(zh,en),open=!collapsedAssets.has(category);
            const children=items.map(a=>'<div class="sm-tree-row">'+treeButton('asset',a.id,a.name,icon,a.id===currentAssetId,1)+'</div>').join('');
            return '<div class="sm-tree-group"><div class="sm-tree-row">'+treeDisclosure(category,open,label)+
                treeButton('asset-category',category,label+' · '+items.length,icon,!selected&&selectedCategory===category,0)+
                '</div><div class="sm-tree-children"'+(open?'':' hidden')+'>'+children+'</div></div>';
        }).join('');
        nav.scrollTop=scroll;icons();
    }
    const mediaLabels={image:'图片',audio:'音频',video:'视频'};
    const refLabel=ref=>mediaLabels[ref.media_type]+ref.slot;
    function referenceRows(body,refs){
        const rows=new Map(refs.map(ref=>[refLabel(ref),ref]));
        const types={'图片':'image','音频':'audio','视频':'video'};
        for(const match of body.matchAll(/(图片|音频|视频)[ \t]*([1-9]\d*)/g)){
            const slot=Number(match[2]);
            if(!Number.isSafeInteger(slot)||slot>10000)continue;
            const ref={media_type:types[match[1]],slot,asset_id:''};
            if(!rows.has(refLabel(ref)))rows.set(refLabel(ref),ref);
        }
        const order=Object.keys(mediaLabels);
        return [...rows.values()].sort((a,b)=>order.indexOf(a.media_type)-order.indexOf(b.media_type)||a.slot-b.slot);
    }
    function referenceName(ref){
        const name=ref.name||ref.asset_id;
        if(ref.status==='unavailable')return name+L('（已移除）',' (removed)');
        if(ref.status==='category_changed')return name+L('（分类已变，请复核）',' (category changed; review)');
        return name||L('待指定资产','Choose an asset');
    }
    function referenceSection(part){
        const rows=referenceRows(part.video_prompt||'',part.asset_refs||[]);
        const names=new Map();
        for(const asset of track.reference_assets||[])names.set(asset.name,(names.get(asset.name)||0)+1);
        function assetName(ref){
            const label=referenceName(ref);
            if(!ref.asset_id||ref.status==='unavailable')return esc(label);
            return tool('ref-asset',ref.asset_id,label+(names.get(ref.name)>1?' · '+ref.asset_id:''));
        }
        return '<section aria-labelledby="smRefTitle"><header><h3 id="smRefTitle">'+esc(L('资产引用对照','Asset references'))+'</h3></header>'+
            (rows.length?'<dl class="sm-ref-list">'+rows.map(ref=>'<div><dt>'+esc(refLabel(ref))+'</dt><dd>'+
                assetName(ref)+'</dd></div>').join('')+'</dl>':'<p class="sm-ref-empty">'+esc(L('本段尚未指定引用资产。','No references assigned to this part.'))+'</p>')+'</section>';
    }
    function renderVideoPrompt(part){
        const episode=track.episodes.find(ep=>ep.parts.some(p=>p.id===part.id));
        const subtitle=[episode?.title,part.part_title].filter(Boolean).join(' · ');
        const note=part.video_prompt_note||part.design_note;
        const noteLabel=part.video_prompt_note?L('提示词创作说明','Prompt notes'):L('分段设计说明','Production notes');
        const previous=reader.querySelector('.sm-prompt-notes');
        const open=previous?.dataset.part===part.id?previous.open:Boolean(part.video_prompt_note);
        const noteBlock=note?'<details class="sm-prompt-notes" data-part="'+esc(part.id)+'"'+(open?' open':'')+'><summary>'+
            esc(noteLabel)+'</summary><p>'+esc(note)+'</p></details>':'';
        const warning=part.video_prompt_needs_review?'<p class="sm-part-badge warn">'+esc(L('分段来源已变，请复核提示词','Part source changed. Review this prompt.'))+'</p>':'';
        reader.innerHTML='<article class="sm-script-sheet sm-part-card sm-video-prompt"><header><h2>'+esc(part.part_code)+'</h2>'+
            durationBadge(part,L('建议时长 · ','Suggested duration · '))+'</header><p class="sm-prompt-context">'+esc(subtitle)+'</p>'+
            noteBlock+referenceSection(part)+warning+'<section aria-labelledby="smFormalPromptTitle"><header><h3 id="smFormalPromptTitle">'+esc(L('正式提示词','Video generation prompt'))+
            '</h3><div class="sm-part-tools">'+tool('copy',part.id,L('复制提示词','Copy prompt'))+
            '</div></header>'+bodyEditor(part,L('正式提示词','Video generation prompt'))+'</section>'+
            '<div class="sm-part-tools">'+tool('part',part.id,L('查看分段','View part'))+'</div></article>';
    }
    function render(){
        const isAsset=view==='assets',parts=all();
        if(isAsset)renderAssets();
        else renderDirectory(parts);
        if(view==='parts'){renderParts(parts);return;}
        const item=isAsset?assets.find(a=>a.id===currentAssetId):parts.find(p=>p.id===currentPartId);
        if(!item){
            reader.innerHTML='<p class="sm-script-sheet">'+esc(isAsset?(selectedCategory===null?L('尚无资产','No assets yet'):L('此分类尚无资产','No assets in this category yet')):L('保存视频分段后，可在这里逐段填写提示词。','Save production parts to write a prompt for each part.'))+'</p>';
            return;
        }
        if(!isAsset){renderVideoPrompt(item);return;}
        reader.innerHTML='<article class="sm-script-sheet sm-part-card"><header><h2>'+esc(item.name)+'</h2><div class="sm-part-tools">'+
            tool('copy',item.id,L('复制提示词','Copy prompt'))+'</div></header>'+bodyEditor(item,L('资产提示词','Asset prompt'))+'</article>';
    }
    function applyView(){
        document.body.dataset.scriptView=view;
        const production=view!=='script';
        reader.hidden=nav.hidden=$('smPartsDirectoryTitle').hidden=!production;
        summary.hidden=view!=='parts';
        for(const b of $('smScriptViewSwitch').querySelectorAll('button'))b.setAttribute('aria-pressed',String(b.dataset.view===view));
        $('smPartsDirectoryTitle').textContent=view==='assets'?L('资产目录','Assets'):view==='prompts'?L('视频提示词目录','Video prompts'):L('分段目录','Production outline');
        if(production){render();for(const d of drafts.values())feedback(d);}
    }
    async function load(next=view,targetAssetId=''){
        const token=++epoch;
        if(next!=='script'){
            const data=await api(root+(next==='assets'?'/production-assets':'/production-parts'),{cache:'no-store'});
            if(token!==epoch||drafts.size||composing.size)return false;
            if(targetAssetId){
                const asset=data.assets.find(a=>a.id===targetAssetId);
                if(!asset){setStatus(L('该资产已移除，请重新读取引用对照。','Asset removed. Refresh the references.'),'error');return false;}
                currentAssetId=asset.id;
                collapsedAssets.delete(asset.category||'');
            }
            revision=data.revision;
            if(next==='assets')assets=data.assets;
            else track=data;
        }
        if(drafts.size||composing.size)return false;
        const changed=view!==next;
        view=next;applyView();
        if(changed&&view!=='script')$('smMainContent').scrollTop=0;
        return true;
    }
    let navigation=0, switching=false;
    async function switchView(next,targetAssetId=''){
        const ticket=++navigation;
        ++epoch;
        switching=true;
        try{
            if(next===view)return true;
            if(!await beforeNavigate()||ticket!==navigation)return false;
            return await load(next,targetAssetId);
        }finally{if(ticket===navigation)switching=false;}
    }
    function localize(){
        const labels={script:L('剧本','Screenplay'),parts:L('视频分段 (P)','Production parts'),assets:L('资产','Assets'),prompts:L('视频提示词','Video prompts')};
        for(const b of $('smScriptViewSwitch').querySelectorAll('button'))b.querySelector('span').textContent=labels[b.dataset.view];
        applyView();
    }
    $('smScriptViewSwitch').onclick=run(e=>{const b=e.target.closest('[data-view]');if(b)return switchView(b.dataset.view);});
    function expandEpisode(button,open){
        button.setAttribute('aria-expanded',String(open));
        button.closest('.sm-tree-group').querySelector('.sm-tree-children').hidden=!open;
        const collapsed=view==='assets'?collapsedAssets:collapsedEpisodes;
        if(open)collapsed.delete(button.dataset.expand);
        else collapsed.add(button.dataset.expand);
    }
    nav.onclick=run(async event=>{
        const disclosure=event.target.closest('[data-expand]');
        if(disclosure){
            expandEpisode(disclosure,disclosure.getAttribute('aria-expanded')!=='true');
            return;
        }
        const button=event.target.closest('[data-scope]');
        if(!button||(drafts.size||composing.size)&&!await flush())return;
        if(button.dataset.scope==='asset-category'){
            selectedCategory=button.dataset.nodeId;
            collapsedAssets.delete(selectedCategory);
            currentAssetId='';
            render();$('smMainContent').scrollTop=0;closeDrawerForOverlay();return;
        }
        if(button.dataset.scope==='asset'){
            currentAssetId=button.dataset.nodeId;render();$('smMainContent').scrollTop=0;closeDrawerForOverlay();return;
        }
        let partButton=button;
        if(button.dataset.scope==='production-episode'){
            const group=button.closest('.sm-tree-group');
            expandEpisode(group.querySelector('[data-expand]'),true);
            partButton=group.querySelector('[data-scope=production-part]');
        }
        currentPartId=partButton.dataset.nodeId;
        nav.querySelector('[aria-current]')?.removeAttribute('aria-current');
        partButton.setAttribute('aria-current','page');
        closeDrawerForOverlay();
        if(view==='prompts'){render();$('smMainContent').scrollTop=0;}
        else $('card-'+currentPartId)?.scrollIntoView({block:'start'});
    });
    reader.onclick=run(async e=>{
        const btn=e.target.closest('button');if(!btn)return;
        if(btn.dataset.retry){
            const d=drafts.get(btn.dataset.retry);
            if(d){d.error='';d.rebased=false;feedback(d);await flush();}
            return;
        }
        if(btn.dataset.discard){
            const d=drafts.get(btn.dataset.discard);
            if(d?.conflict){
                const discardedValue=d.value;
                const latest=await api(root+(view==='assets'?'/production-assets':'/production-parts'),{cache:'no-store'});
                if(drafts.get(d.id)!==d||d.value!==discardedValue)return;
                drafts.delete(d.id);
                if(view==='assets')assets=latest.assets;else track=latest;
                revision=latest.revision;render();await flush();
            }
            return;
        }
        if(btn.dataset.scene&&await switchView('script'))await selectOutline('scene',btn.dataset.scene);
        if(btn.dataset.refAsset){
            if(await switchView('assets',btn.dataset.refAsset)){
                nav.querySelector('[aria-current="page"]')?.scrollIntoView({block:'nearest'});
                closeDrawerForOverlay();
                const heading=reader.querySelector('h2');
                if(heading){heading.tabIndex=-1;heading.focus({preventScroll:true});}
            }
            return;
        }
        if(btn.dataset.prompt||btn.dataset.part){
            if(!await flush())return;
            currentPartId=btn.dataset.prompt||btn.dataset.part;
            if(await switchView(btn.dataset.prompt?'prompts':'parts'))$('card-'+currentPartId)?.scrollIntoView({block:'start'});
        }
        if(btn.dataset.copy){
            const item=(view==='assets'?assets:all()).find(row=>row.id===btn.dataset.copy);
            const body=drafts.get(item?.id)?.value??bodyValue(item);
            await copyWithFeedback(btn,body);
        }
    });
    localize();
    return {localize,showingParts:()=>view!=='script',refresh:()=>load(),flush,hasDraft:()=>drafts.size>0||composing.size>0,sync:rev=>!switching&&!drafts.size&&!composing.size&&!reader.contains(document.activeElement)&&rev>revision&&load()};
};
