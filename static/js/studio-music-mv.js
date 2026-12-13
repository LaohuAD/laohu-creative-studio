(function(){
    'use strict';

    const categories=[
        ['character','人物','Characters'],['prop','道具','Props'],['scene','场景','Locations'],
        ['costume','服装','Costumes'],['state','状态','States'],['reference','静态画面参考','Still references'],
        ['video','视频参考','Video references'],['voice','声音','Voices'],['','待分类','Uncategorized']
    ];
    const bindingModes=[
        ['bound_audio','绑定音频与唱词时间轴','Audio with timed lyrics'],
        ['audio_without_srt','绑定音频，暂无 SRT','Audio without SRT'],
        ['draft_untimed','无时间轴预演','Untimed draft']
    ];
    const mediaNames={image:['图片','Image'],audio:['音频','Audio'],video:['视频','Video']};
    const beatNames={
        empty_scenery:['空镜','Scenery'],character:['人物','Character'],lip_sync:['对口型','Lip sync'],
        detail:['特写','Close-up'],montage:['蒙太奇','Montage'],transition:['过渡','Transition'],other:['其他','Other']
    };
    const contentNames={instrumental:['纯器乐','Instrumental'],vocal:['含唱词','Vocal'],mixed:['器乐接唱词','Instrumental and vocal']};
    const gapNames=[['前奏/开头留白','Intro / opening gap'],['间奏/气口留白','Instrumental / breathing gap'],['尾奏/结尾留白','Outro / ending gap']];

    const finite=value=>value!=null&&value!==''&&Number.isFinite(Number(value));
    function timecode(value){
        if(!finite(value))return '—';
        const n=Math.max(0,Math.round(Number(value)*10));
        return String(Math.floor(n/600)).padStart(2,'0')+':'+String(Math.floor(n%600/10)).padStart(2,'0')+'.'+n%10;
    }
    const range=value=>timecode(value.start_sec)+' – '+timecode(value.end_sec);
    const seconds=value=>finite(value)?Number(value).toFixed(1)+'s':'—';
    const escapeId=value=>encodeURIComponent(String(value));
    const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
    const targetKey=(kind,id)=>kind+':'+id;
    const bindingKey=binding=>binding?.audio_variant_id?targetKey('audio_variant',binding.audio_variant_id):
        binding?.reference_audio_id?targetKey('reference_audio',binding.reference_audio_id):'';

    function mount({url,projectId,$,L,lang,api,apiError,element,action,copyText,safeMediaUrl,versionMenu,play,music,flush:flushSong,refreshMusic,switchStage,refreshTimelineAudio}){
        if(!projectId)return null;
        const ribbon=$('#musicMVRibbon'),host=$('#musicMVContent'),status=$('#musicMVStatus'),summary=$('#musicMVSummary');
        const view={
            stage:'',plans:null,plansRead:null,target:'',planId:'',partId:'',assetId:'',parts:null,assets:null,
            timeline:null,readSerial:0,loading:false,lastMusicRevision:null,mediaKey:'',language:'',
            drafts:new Map(),timelineDrafts:new Map(),scrollPositions:new Map(),queue:Promise.resolve(),
            pending:null,srtDrafts:new Map(),promptEditing:new Set()
        };
        const endpoint=url+'/mv-plans';
        const activePlan=()=>view.plans?.plans.find(plan=>plan.id===view.planId);
        const planURL=(planId=view.planId)=>endpoint+'/'+escapeId(planId);
        const badge=(text,warning=false)=>element('span',text,'music-badge'+(warning?' music-warning':''));
        const muted=text=>element('p',text,'music-muted');
        const bar=()=>element('div',null,'music-mv-bar');
        const categoryName=key=>{
            const [,zh,en]=categories.find(([id])=>id===key)||categories.at(-1);
            return L(zh,en);
        };
        function targets(){
            const current=music();
            return [['audio_variant',current?.audio_variants],['reference_audio',current?.reference_audio_refs]].flatMap(([kind,items])=>(items||[]).map((item,index)=>({
                ...item,kind,key:targetKey(kind,item.id),
                label:(kind==='audio_variant'?L('音频','Track')+' V'+(index+1):L('参考音频','Reference audio'))+' · '+(item.name||L('未命名','Untitled'))
            })));
        }
        function targetFor(key){return targets().find(item=>item.key===key);}
        function targetArgs(target){return {[target.kind+'_id']:target.id};}
        function timelineURL(target){return url+'/timed-lyrics?'+new URLSearchParams(targetArgs(target));}
        function statusMessage(message='',error=false){
            status.textContent=message;status.dataset.error=String(error);status.hidden=!message;
        }
        function select(items,value,label){
            const list=element('select');list.setAttribute('aria-label',label);
            items.forEach(([key,name])=>{
                const option=element('option',name);option.value=key;list.append(option);
            });
            list.value=value;
            return list;
        }
        function field(parent,label,control){
            const wrapper=element('label',label);wrapper.append(control);parent.append(wrapper);return wrapper;
        }
        function editor(label,value='',rows=8){
            const input=element('textarea',null,'music-editor'+(rows<=4?' short':''));
            input.setAttribute('aria-label',label);input.rows=rows;input.value=value;input.spellcheck=false;
            return input;
        }
        function details(title,child,className=''){
            const node=element('details',null,className);node.append(element('summary',title),child);return node;
        }
        function empty(text){
            const panel=element('div',null,'music-mv-empty');
            panel.append(muted(text));
            host.replaceChildren(panel);
            return panel;
        }
        function currentContext(){
            return view.stage==='timeline'?view.stage+':'+view.target:view.stage+':'+view.planId;
        }
        function rememberScroll(){
            if(view.context)view.scrollPositions.set(view.context,{top:host.scrollTop,left:host.querySelector('.music-mv-directory')?.scrollTop||0});
        }
        function restoreScroll(){
            const saved=view.scrollPositions.get(currentContext());
            host.scrollTop=saved?.top||0;
            const list=host.querySelector('.music-mv-directory');
            if(list)list.scrollTop=saved?.left||0;
        }
        function renderSummary(){
            const plan=view.plans?.plans.find(item=>item.id===view.plans.active_plan_id);
            const key=JSON.stringify([lang(),plan]);
            if(summary.dataset.content===key)return;
            summary.dataset.content=key;
            const heading=element('div',null,'music-panel-heading');
            heading.append(element('h2',L('MV 制作','MV production')));
            if(plan?.audio_drift||plan?.needs_retime_count)heading.append(badge(L('待对齐','Alignment needed'),true));
            const message=plan?
                plan.part_count+L(' 段 P · ',' parts · ')+plan.asset_count+L(' 件资产 · ',' assets · ')+plan.prompted_part_count+'/'+plan.part_count+L(' 提示词',' prompts'):
                L('尚未拆镜','No shot plan yet');
            summary.replaceChildren(heading,muted(message),action(plan?L('查看分段 →','View parts →'):L('去导入时间轴 →','Import a timeline →'),()=>{
                if(plan)view.planId=plan.id;
                void switchStage(plan?'parts':'timeline');
            }));
        }
        function selectedLabel(binding){
            if(binding?.mode==='draft_untimed')return L('预估时间码（非实测）','Estimated timecodes');
            return targetFor(bindingKey(binding))?.label||L('未绑定音频','No audio bound');
        }
        function renderRibbon(){
            const plan=activePlan(),allTargets=targets();
            const old=ribbon.querySelector('details');
            const draft={open:old?.open,title:old?.querySelector('input')?.value,mode:old?.querySelector('[data-mode]')?.value,track:old?.querySelector('[data-track]')?.value};
            const fingerprint=JSON.stringify([lang(),view.planId,view.plans,allTargets.map(item=>[item.key,item.label])]);
            if(ribbon.dataset.content===fingerprint)return;
            if(ribbon.contains(document.activeElement)&&old?.contains(document.activeElement))return;
            ribbon.dataset.content=fingerprint;
            const planChoices=(view.plans?.plans||[]).map(item=>[item.id,item.title]);
            const plans=select(planChoices.length?planChoices:[['',L('暂无 MV 方案','No MV plans')]],view.planId,L('MV 方案','MV plan'));
            plans.disabled=!planChoices.length;
            plans.onchange=async()=>{
                const next=plans.value;
                if(!await flushDrafts()){plans.value=view.planId;return;}
                rememberScroll();view.planId=next;view.partId='';view.assetId='';void show(view.stage);
            };
            const form=element('form'),title=element('input'),titleLabel=L('方案名称','Plan name');
            title.placeholder=titleLabel;title.setAttribute('aria-label',titleLabel);title.value=draft.title||'';
            const mode=select(bindingModes,draft.mode||'draft_untimed',L('音频模式','Audio mode'));mode.dataset.mode='';
            if(!allTargets.length)for(const option of mode.options)option.disabled=option.value!=='draft_untimed';
            const track=select(allTargets.map(item=>[item.key,item.label]),draft.track||bindingKey(plan?.audio_binding)||view.target,L('绑定音频','Bound audio'));
            if(!track.value&&allTargets.length)track.value=allTargets[0].key;
            track.dataset.track='';track.hidden=mode.value==='draft_untimed';
            mode.onchange=()=>{track.hidden=mode.value==='draft_untimed';};
            const submit=element('button',L('创建方案','Create plan'),'music-primary-button');submit.type='submit';
            form.append(title,mode,track,submit);
            const create=details(L('+ 新建方案','+ New plan'),form);create.open=Boolean(draft.open);
            form.onsubmit=async event=>{
                event.preventDefault();
                const audio_binding={mode:mode.value},target=targetFor(track.value);
                if(mode.value!=='draft_untimed'){
                    if(!target){statusMessage(L('请选择要绑定的音频。','Choose the audio to bind.'),true);return;}
                    Object.assign(audio_binding,targetArgs(target));
                }
                submit.disabled=true;
                const args={audio_binding,set_active:true,title:title.value.trim()||L('默认 MV 方案','Untitled MV plan')};
                const receipt=await queue(async()=>{
                    const latest=await readPlans(true);
                    return command('create_mv_plan',args,latest.revision,()=>{
                        create.open=false;title.value='';
                        ribbon.querySelector('details')?.removeAttribute('open');
                        const name=ribbon.querySelector('form input');if(name)name.value='';
                    });
                });
                submit.disabled=false;
                if(receipt?.plan_id){
                    view.planId=receipt.plan_id;view.partId='';view.assetId='';
                    await show(view.stage,{force:true});
                }
            };
            ribbon.replaceChildren(plans,create);
            if(plan){
                ribbon.append(badge(selectedLabel(plan.audio_binding)));
                if(plan.audio_drift)ribbon.append(badge(L('选用音频与所绑音频不同','Selected audio differs from binding'),true));
            }
        }
        async function readPlans(force=false){
            if(view.plansRead)return view.plansRead;
            if(!force&&view.plans&&view.plans.revision===music()?.revision)return view.plans;
            view.plansRead=(async()=>{
                const payload=await api(endpoint);
                if(!view.plans||payload.revision>=view.plans.revision)view.plans=payload;
                if(!payload.plans.some(plan=>plan.id===view.planId))view.planId=payload.active_plan_id||payload.plans[0]?.id||'';
                renderSummary();return view.plans;
            })().finally(()=>{view.plansRead=null;});
            return view.plansRead;
        }
        function update(){
            renderSummary();
            const current=music();
            const newLang=view.language!==lang();
            const mediaKey=JSON.stringify(targets().map(item=>[item.key,item.label,item.url]));
            const changed=view.lastMusicRevision!==current?.revision||mediaKey!==view.mediaKey;
            view.language=lang();view.lastMusicRevision=current?.revision;view.mediaKey=mediaKey;
            if(!current)return;
            if(!$('#musicMVStage').hidden&&(changed||newLang)){
                if(view.pending)return;
                const form=ribbon.querySelector('form');
                if(!document.activeElement?.matches('textarea,input,select')&&!form?.contains(document.activeElement))
                    void show(view.stage,{force:changed});
            }else if($('#musicMVStage').hidden&&changed&&current.mv_summary?.plan_count>0){
                void readPlans().catch(()=>{});
            }
        }
        async function reload(){
            if(!music()||view.pending)return;
            if($('#musicMVStage').hidden){
                if(!music().mv_summary)return;
                try{await readPlans(true);}catch(_){}
            }else await show(view.stage,{force:true});
        }
        async function show(stage,{force=false}={}){
            if(!stage)return;
            rememberScroll();
            view.stage=stage;
            const serial=++view.readSerial;
            const nextStage=view.context?.split(':')[0]!==stage;
            if(nextStage)empty(L('正在读取制作资料…','Loading production data…'));
            view.loading=true;
            try{
                try{await readPlans(force);}catch(error){if(stage!=='timeline')throw error;}
                if(serial!==view.readSerial)return;
                renderRibbon();
                const planId=view.planId;
                if(stage==='timeline'){
                    const initial=targetFor(bindingKey(activePlan()?.audio_binding))||targetFor(targetKey('audio_variant',music()?.selected_audio_variant_id))||targets()[0];
                    if(!targetFor(view.target))view.target=initial?.key||'';
                    const target=targetFor(view.target);
                    const [timeline,parts]=await Promise.all([
                        target?api(timelineURL(target)):null,
                        planId?api(planURL(planId)+'/parts').catch(()=>null):null
                    ]);
                    if(serial!==view.readSerial)return;
                    view.timeline=timeline;view.parts=parts;
                }else if(planId){
                    const needsParts=stage!=='assets';
                    const [assets,parts]=await Promise.all([
                        api(planURL(planId)+'/assets'+(stage==='assets'?'':'?include_archived=true')),
                        needsParts?api(planURL(planId)+'/parts'):null
                    ]);
                    if(serial!==view.readSerial)return;
                    view.assets=assets;view.parts=parts;
                }else{view.assets=null;view.parts=null;}
                if(serial!==view.readSerial)return;
                if(!nextStage&&view.context===currentContext())rememberScroll();
                view.context=currentContext();renderStage();restoreScroll();
            }catch(error){
                if(serial!==view.readSerial)return;
                if(nextStage||!host.children.length)empty(error.status===404?L('当前服务尚未提供 MV 接口。','The current service does not expose the MV API yet.'):L('读取制作资料失败。','Could not load production data.'));
                statusMessage(error.message,true);
            }finally{if(serial===view.readSerial)view.loading=false;}
        }
        function renderStage(){
            const focus=document.activeElement;
            const editorKey=host.contains(focus)?focus?.dataset.draftKey:null;
            const menuKey=host.contains(focus)?focus?.closest('[data-mv-version-target]')?.dataset.mvVersionTarget:null;
            const cursor=editorKey?[focus.selectionStart,focus.selectionEnd,focus.scrollTop]:null;
            ({timeline:renderTimeline,parts:renderParts,assets:renderAssets,prompts:renderPrompts})[view.stage]?.();
            if(editorKey){
                const next=[...host.querySelectorAll('[data-draft-key]')].find(node=>node.dataset.draftKey===editorKey);
                if(next){next.focus({preventScroll:true});next.setSelectionRange(cursor[0],cursor[1]);next.scrollTop=cursor[2];}
            }else if(menuKey){
                const next=[...host.querySelectorAll('[data-mv-version-target]')].find(node=>node.dataset.mvVersionTarget===menuKey);
                next?.firstElementChild.focus({preventScroll:true});
            }
        }
        async function submitCommand(body){
            return api(url+'/mv-commands',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
        }
        async function receiptFor(body){
            try{return await api(url+'/mv-commands/'+escapeId(body.request_id));}catch(error){if(error.status===404)return null;throw error;}
        }
        async function commit(receipt,onCommit){
            view.pending=null;
            statusMessage(L('已保存','Saved'));
            try{await onCommit?.(receipt);await refreshMusic();await readPlans(true);renderRibbon();}
            catch(error){statusMessage(L('已保存，更新视图失败。','Saved, but the view could not be refreshed.')+' '+error.message,true);}
            return receipt;
        }
        function queue(task){
            const next=view.queue.then(task).catch(error=>{statusMessage(error.message,true);return false;});
            view.queue=next.then(()=>undefined);
            return next;
        }
        async function command(actionName,args,revision,onCommit,onConflict){
            if(view.pending){
                statusMessage(L('请先确认上一笔请求的回执。','Check the receipt of the previous request first.'),true);
                showPending();
                return null;
            }
            if(!Number.isInteger(revision)||!await flushSong()||view.pending)return null;
            const id=globalThis.crypto.randomUUID?.()||Date.now().toString(36)+'_'+Math.random().toString(36).slice(2);
            const body={request_id:'music_mv_'+id,expected_revision:revision,action:actionName,args};
            const pending={body,onCommit,onConflict};
            view.pending=pending;
            statusMessage(L('保存中…','Saving…'));
            try{return await commit(await submitCommand(body),onCommit);}
            catch(error){
                if(error.status&&error.status<500){
                    view.pending=null;statusMessage(error.message,true);
                    if(error.status===409)await onConflict?.();
                    return null;
                }
                try{
                    const found=await receiptFor(body);
                    if(found)return await commit(found,onCommit);
                }catch(_){}
                showPending();return null;
            }
        }
        function restoreMenu({label,versions,currentNumber,currentId,revision,targetType,args,target}){
            const entries=(versions||[]).map(version=>({...version,current:version.current||version.id===currentId}));
            const menu=versionMenu({
                label,versions:entries,currentNumber,
                restore:versionId=>queue(async()=>{
                    const hasDraft=target?view.timelineDrafts.has(target.key):[...view.drafts.values()].some(draft=>
                        draft.planId===args.plan_id&&(targetType==='parts'?draft.kind==='prompt':
                            targetType==='asset'?draft.kind==='asset'&&draft.itemId===args.asset_id:
                            draft.kind==='prompt'&&draft.itemId===args.part_id)
                    );
                    if(hasDraft){
                        statusMessage(L('请先处理当前编辑草稿，再采用历史版本。','Save or resolve the current draft before using an earlier version.'),true);
                        return;
                    }
                    const applied=await command('restore_mv_version',{target_type:targetType,...args,version_id:versionId},revision,async()=>{
                        if(target){
                            const latest=await api(timelineURL(target));
                            refreshTimelineAudio(target,latest.lines);
                        }
                    },async()=>{
                        await refreshMusic();
                        await reload();
                        statusMessage(L('服务端内容已更新。请核对后再次选择版本。','Saved content changed. Review it and choose a version again.'),true);
                    });
                    if(applied)await reload();
                })
            });
            menu.dataset.mvVersionTarget=JSON.stringify([targetType,args]);
            return menu;
        }
        function showPending(){
            statusMessage(L('受理状态未知。检查原请求回执后可恢复。','Acceptance is unknown. Check the original receipt to recover.'),true);
            status.append(' ',action(L('查询并恢复原请求','Check and recover original request'),event=>{
                const button=event.currentTarget;
                button.disabled=true;
                void queue(async()=>{
                    const pending=view.pending;
                    if(!pending)return;
                    try{
                        const receipt=await receiptFor(pending.body)||await submitCommand(pending.body);
                        await commit(receipt,pending.onCommit);
                        if(receipt.action==='create_mv_plan'&&receipt.plan_id)view.planId=receipt.plan_id;
                        await show(view.stage,{force:true});
                    }catch(error){
                        if(error.status&&error.status<500){
                            view.pending=null;statusMessage(error.message,true);
                            if(error.status===409)await pending.onConflict?.();
                        }else showPending();
                    }
                });
            }));
        }
        function lookupTimelineDraft(){
            const key=view.target,existing=view.timelineDrafts.get(key);
            if(existing)return existing;
            return {revision:view.timeline?.revision,duration:view.timeline?.duration_sec,base:view.timeline?.lines||[],rows:(view.timeline?.lines||[]).map(line=>({...line}))};
        }
        function gapList(rows,duration){
            const gaps=[];let cursor=0;
            rows.forEach((line,index)=>{
                if(!finite(line.start))return;
                const start=Number(line.start);
                if(start-cursor>=1.5)gaps.push({start_sec:cursor,end_sec:start,duration_sec:start-cursor,kind:index===0?0:1});
                cursor=Math.max(cursor,finite(line.end)?Number(line.end):start);
            });
            if(finite(duration)&&Number(duration)-cursor>=1.5)gaps.push({start_sec:cursor,end_sec:Number(duration),duration_sec:Number(duration)-cursor,kind:2});
            return gaps;
        }
        function editableRows(draft){
            const list=draft.rows.map(row=>({
                ...(row.id?{id:row.id}:{}),start:finite(row.start)?Number(row.start):null,
                ...(finite(row.end)?{end:Number(row.end)}:{}),text:row.text
            }));
            if(list.length>5000||list.some((row,i)=>row.start==null||row.start<0||
                (row.end!=null&&row.end<=row.start)||!row.text.trim()||(i>0&&row.start<list[i-1].start))){
                throw new Error(L('请填写唱词和有效时间，起始时间须按顺序排列。','Enter lyrics and valid times in chronological order.'));
            }
            return list;
        }
        function timelineConflict(target,draft,latest,save){
            host.querySelector('.music-mv-conflict')?.remove();
            const pane=element('div',null,'music-mv-conflict');
            const presented=draft.rows.map(line=>({...line}));
            const columns=element('div',null,'music-conflict-columns');
            const summarize=rows=>rows.map(line=>timecode(line.start)+' – '+timecode(line.end)+'  '+line.text).join('\n');
            for(const [label,lines] of [[L('本页时间轴草稿','This page’s timeline draft'),draft.rows],[L('服务端已保存时间轴','Saved timeline'),latest.lines]]){
                const input=editor(label,summarize(lines));input.readOnly=true;field(columns,label,input);
            }
            pane.append(muted(L('同一音频的唱词时间轴已更新。保存本页内容会替换服务端时间轴，读取服务端会丢弃本页时间轴草稿。','The timeline for this audio changed. Saving replaces the server timeline. Loading it discards this page’s timeline draft.')),columns);
            const actions=bar();pane.append(actions);
            actions.append(action(L('保存本页时间轴','Save this page’s timeline'),()=>void queue(async()=>{
                const current=await api(timelineURL(target));
                if(!same(current.lines,latest.lines)||!same(draft.rows,presented)){
                    pane.remove();timelineConflict(target,draft,current,save);return;
                }
                pane.remove();const conflict=await save(current.revision,presented);if(conflict)timelineConflict(target,draft,conflict,save);
            })),action(L('读取已保存时间轴','Load saved timeline'),()=>void queue(async()=>{
                const current=await api(timelineURL(target));
                if(!same(current.lines,latest.lines)||!same(draft.rows,presented)){
                    pane.remove();timelineConflict(target,draft,current,save);return;
                }
                view.timelineDrafts.delete(target.key);view.srtDrafts.delete(target.key);statusMessage();await show('timeline',{force:true});
            })),action(L('稍后处理','Resolve later'),()=>pane.remove()));
            host.prepend(pane);
        }
        function saveTimeline(target,draft,srt){
            return queue(async()=>{
                const context=view.target,display=draft.rows.map(row=>({...row}));
                const save=async(revision,rows)=>{
                    const args={...targetArgs(target),format:srt!=null?'srt':'lines'};
                    if(srt!=null)args.srt_text=srt;
                    else args.lines=editableRows({...draft,rows});
                    const sentRows=rows.map(row=>({...row}));
                    let latestConflict=null;
                    const afterCommit=async()=>{
                        const existing=view.timelineDrafts.get(target.key);
                        const latest=await api(timelineURL(target));
                        if(existing===draft&&srt==null){
                            if(same(draft.rows,sentRows))view.timelineDrafts.delete(target.key);
                            else if(same(latest.lines.map(line=>[line.start,line.end??null,line.text]),
                                args.lines.map(line=>[line.start,line.end??null,line.text]))){
                                draft.base=latest.lines;draft.revision=latest.revision;
                            }
                        }
                        if(view.srtDrafts.get(target.key)===srt)view.srtDrafts.delete(target.key);
                        refreshTimelineAudio({...target,...targetFor(target.key)},latest.lines);
                    };
                    const result=await command('import_timed_lyrics',args,revision,afterCommit,async()=>{latestConflict=await api(timelineURL(target));});
                    if(result&&view.stage==='timeline'&&view.target===context)await show('timeline',{force:true});
                    return latestConflict;
                };
                const latest=await api(timelineURL(target));
                if(!same(latest.lines,draft.base)){
                    timelineConflict(target,draft,latest,save);
                    return;
                }
                const conflict=await save(latest.revision,display);
                if(conflict){
                    if(!same(conflict.lines,draft.base))timelineConflict(target,draft,conflict,save);
                    else{
                        const second=await save(conflict.revision,display);
                        if(second)timelineConflict(target,draft,second,save);
                    }
                }
            });
        }
        async function exportSrt(target){
            try{
                const response=await fetch(timelineURL(target)+'&format=srt',{cache:'no-store'});
                if(!response.ok)throw await apiError(response);
                const link=element('a');const file=URL.createObjectURL(await response.blob());
                link.href=file;link.download=String(target.name||'timed-lyrics').replace(/[\\/:*?"<>|]/g,'_')+'.srt';
                document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(file),1500);
            }catch(error){statusMessage(error.message,true);}
        }
        function renderPlot(aside,rows,gaps,duration,parts){
            const timeline=element('div',null,'music-mv-plot'),vocals=element('div',null,'music-mv-plot-vocals'),segments=element('div',null,'music-mv-plot-parts');
            const max=Math.max(1,Number(duration)||0,...rows.map(line=>Number(line.end)||Number(line.start)||0),...parts.map(part=>Number(part.end_sec)||0));
            function marker(parent,start,end,label){
                if(!finite(start))return;
                const span=element('span',parent===segments?label:null);
                span.title=label;span.style.top=(Number(start)/max*100)+'%';
                span.style.height=(Math.max(0,(Number(end)||Number(start))-Number(start))/max*100)+'%';
                parent.append(span);
            }
            rows.forEach(line=>marker(vocals,line.start,line.end,timecode(line.start)+' · '+line.text));
            gaps.forEach(gap=>{
                marker(vocals,gap.start_sec,gap.end_sec,range(gap));
                if(vocals.lastChild)vocals.lastChild.classList.add('music-mv-gap-marker');
            });
            parts.forEach(part=>marker(segments,part.start_sec,part.end_sec,part.part_code));
            timeline.append(vocals,segments);
            aside.replaceChildren(element('h3',L('时间分布','Timeline overview')),muted(L('唱词 · 留白 · P 分段','Vocals · Gaps · P parts')),timeline);
        }
        function renderTimeline(){
            const wrapper=element('div'),tools=bar(),available=targets();
            if(!available.length){
                const panel=empty(L('暂无已保存音频。添加音频后可在此管理真实时间戳与 SRT；暂未关联音频时可先在「分段 (P)」中建立预演方案。','No saved audio yet. Add audio to manage timestamped lyrics and SRT, or start a draft plan in Parts (P).'));
                panel.append(action(L('去分段 (P)','Go to Parts (P)'),()=>void switchStage('parts')));
                return;
            }
            const target=targetFor(view.target);
            if(!target){empty(L('请选择音频。','Choose an audio track.'));return;}
            const draft=lookupTimelineDraft();
            const list=select(available.map(item=>[item.key,item.label]),target.key,L('时间轴音频','Timeline audio'));
            list.onchange=()=>{rememberScroll();view.target=list.value;void show('timeline');};
            const file=element('input');file.type='file';file.accept='.srt,text/plain';file.hidden=true;
            const paste=editor(L('SRT 原文','SRT text'),view.srtDrafts.get(target.key)||'',4);
            let fileSelection=0;
            paste.oninput=()=>{fileSelection++;view.srtDrafts.set(target.key,paste.value);};
            const parse=action(L('解析并保存','Parse and save'),()=>{
                if(!paste.value.trim()){statusMessage(L('请先粘贴或选择 SRT 文件。','Paste or choose an SRT file first.'),true);return;}
                if(view.timelineDrafts.has(target.key)){
                    statusMessage(L('此音频仍有行编辑草稿。请先保存或放弃行编辑。','This track has row edits. Save or discard those edits first.'),true);return;
                }
                void saveTimeline(target,draft,paste.value);
            },'music-primary-button');
            const importBody=element('div');importBody.append(paste,parse);
            const importPane=details(L('粘贴 SRT','Paste SRT'),importBody);
            importPane.open=Boolean(paste.value);
            file.onchange=()=>{
                const selected=file.files[0];
                if(!selected)return;
                const selection=++fileSelection;
                const reader=new FileReader();
                reader.onload=()=>{
                    if(selection!==fileSelection||!paste.isConnected)return;
                    const value=String(reader.result||'');view.srtDrafts.set(target.key,value);
                    if(paste.isConnected){paste.value=value;importPane.open=true;paste.focus();}
                };
                reader.onerror=()=>statusMessage(L('无法读取文件。','Could not read the file.'),true);
                reader.readAsText(selected,'UTF-8');file.value='';
            };
            const save=action(L('保存时间轴','Save timeline'),()=>void saveTimeline(target,draft), 'music-primary-button');
            const discard=action(L('放弃行编辑','Discard row edits'),()=>{
                view.timelineDrafts.delete(target.key);const position=host.scrollTop;renderTimeline();host.scrollTop=position;
            });
            const mark=()=>{
                view.timelineDrafts.set(target.key,draft);
                save.disabled=false;discard.hidden=false;
            };
            save.disabled=!view.timelineDrafts.has(target.key);
            discard.hidden=save.disabled;
            const add=action(L('+ 添加行','+ Add row'),()=>{
                mark();draft.rows.push({start:'',end:'',text:''});
                drawRows();[...body.querySelectorAll('tr input:first-of-type')].at(-2)?.focus();
            });
            const exportButton=action(L('导出 .srt','Export .srt'),()=>void exportSrt(target));
            exportButton.disabled=!draft.base.length;
            tools.append(list,file,action(L('导入 .srt 文件','Import .srt file'),()=>file.click()),exportButton,add,save,discard);
            const data=view.timeline;
            tools.append(restoreMenu({
                label:L('时间轴历史','Timeline history'),targetType:'timed_lyrics',target,args:targetArgs(target),revision:data?.revision,
                currentNumber:data?.current_version_number,currentId:data?.current_version_id,
                versions:data?.versions?.map(version=>({...version,preview:[
                    L(version.line_count+' 行',version.line_count+' lines'),
                    finite(version.duration_sec)?timecode(version.duration_sec):'',
                    version.preview
                ].filter(Boolean).join(' · ')}))
            }));
            wrapper.append(tools,importPane);
            const layout=element('div',null,'music-mv-timeline'),main=element('div'),aside=element('aside');
            const table=element('table',null,'music-mv-table');
            const header=table.createTHead().insertRow();
            for(const label of ['#',L('开始','Start'),L('结束','End'),L('时长','Length'),L('唱词','Lyrics'),'']){
                const th=element('th',label);th.scope='col';header.append(th);
            }
            const body=table.createTBody(),noRows=muted(L('这条音频尚未保存唱词时间轴。','This audio has no saved lyric timeline.'));
            main.append(table,noRows);layout.append(main,aside);wrapper.append(layout);host.replaceChildren(wrapper);
            function drawRows(){
                body.replaceChildren();noRows.hidden=Boolean(draft.rows.length);
                const beforeRows=[];
                draft.rows.forEach((line,index)=>{
                    const row=body.insertRow();
                    const playButton=action(String(index+1)+' ▶',()=>play({...target,timed_lyrics:draft.base},{start:Number(line.start)}));
                    playButton.disabled=!safeMediaUrl(target)||!finite(line.start);
                    playButton.setAttribute('aria-label',L('从第 ','Play from row ')+(index+1)+L(' 行试听',''));
                    row.insertCell().append(playButton);beforeRows.push(row);
                    let durationCell;
                    for(const [fieldName,label] of [['start',L('开始秒数','Start in seconds')],['end',L('结束秒数','End in seconds')]]){
                        const input=element('input');
                        input.type='number';input.min='0';input.step='any';input.value=line[fieldName]??'';
                        input.setAttribute('aria-label',label+' '+(index+1));
                        const timestamp=element('small',timecode(line[fieldName]),'music-mv-timestamp');
                        row.insertCell().append(input,timestamp);
                        input.oninput=()=>{
                            mark();line[fieldName]=input.value;timestamp.textContent=timecode(line[fieldName]);playButton.disabled=!safeMediaUrl(target)||!finite(line.start);
                            durationCell.textContent=finite(line.end)&&finite(line.start)?seconds(line.end-line.start):'—';drawGaps();
                        };
                    }
                    durationCell=row.insertCell();durationCell.textContent=finite(line.end)&&finite(line.start)?seconds(line.end-line.start):'—';
                    const lineEditor=editor(L('唱词','Lyrics')+' '+(index+1),line.text,1);
                    lineEditor.oninput=()=>{mark();line.text=lineEditor.value;};
                    row.insertCell().append(lineEditor);
                    const remove=action('×',()=>{mark();draft.rows.splice(index,1);drawRows();});
                    remove.setAttribute('aria-label',L('删除行 ','Delete row ')+(index+1));row.insertCell().append(remove);
                });
                function gaps(){
                    const supplied=view.timeline?.gaps;
                    if(!view.timelineDrafts.has(target.key)&&Array.isArray(supplied)){
                        return supplied.map(gap=>({...gap,kind:Math.max(0,gapNames.findIndex(([label])=>label===gap.label))}));
                    }
                    return gapList(draft.rows,draft.duration);
                }
                function renderGapRow(gap){
                    const row=element('tr');row.dataset.gap='';
                    const cell=row.insertCell();cell.colSpan=6;
                    cell.textContent=L(...gapNames[gap.kind])+' · '+range(gap)+' · '+seconds(gap.duration_sec);
                    const index=draft.rows.findIndex(item=>finite(item.start)&&Number(item.start)>=Number(gap.end_sec));
                    body.insertBefore(row,beforeRows[index]||null);
                }
                function drawGaps(){
                    body.querySelectorAll('[data-gap]').forEach(row=>row.remove());
                    const gapRows=gaps();gapRows.forEach(renderGapRow);
                    const parts=bindingKey(view.parts?.audio_binding)===target.key?(view.parts?.parts||[]):[];
                    renderPlot(aside,draft.rows,gapRows,draft.duration,parts);
                }
                drawGaps();
            }
            drawRows();
        }
        function listenToPart(data,part){
            const target=targetFor(bindingKey(data?.audio_binding));
            const button=action(L('试听本段','Listen to part'),()=>{
                const loop={start:Number(part.start_sec),end:Number(part.end_sec),label:part.part_code};
                if(play(target,{start:loop.start,loop})&&target.kind==='reference_audio')
                    void api(timelineURL(target)).then(payload=>refreshTimelineAudio(target,payload.lines)).catch(()=>{});
            });
            button.disabled=!safeMediaUrl(target);
            if(button.disabled)button.title=L('此方案没有可试听的绑定音频','This plan has no playable bound audio');
            return button;
        }
        function openAssetSheet(id,fallback){
            const asset=view.assets?.assets.find(item=>item.id===id);
            const sheet=element('dialog',null,'music-asset-sheet');
            const heading=element('div',null,'music-dialog-head'),title=element('h2',asset?.name||fallback||L('资产','Asset'));
            title.id='musicMVQuickAssetTitle';
            sheet.setAttribute('aria-labelledby',title.id);
            const close=action('×',()=>sheet.close(),'music-icon-button');
            close.setAttribute('aria-label',L('关闭','Close'));heading.append(title,close);sheet.append(heading);
            if(asset){
                sheet.append(badge(categoryName(asset.category)));
                if(asset.layout_badge)sheet.append(badge(asset.layout_badge));
                if(asset.archived)sheet.append(badge(L('已归档','Archived'),true));
                sheet.append(element('pre',asset.body_markdown||L('暂无资产提示词','No asset prompt yet')));
            }else sheet.append(muted(L('此槽位的资产不可用。','The asset in this slot is unavailable.')));
            document.body.append(sheet);
            sheet.addEventListener('close',()=>sheet.remove(),{once:true});
            sheet.showModal();
        }
        function jumpPart(partId){
            view.partId=partId;
            view.jumpToPart=true;
            if(view.stage==='parts'){view.jumpToPart=false;host.querySelector('[data-part-id="'+CSS.escape(partId)+'"]')?.scrollIntoView({block:'start'});}
            else void switchStage('parts');
        }
        function directoryChoice(label,id,selected,onSelect,meta='',complete=false,warning=false){
            const button=action('',onSelect);
            button.setAttribute('aria-pressed',String(selected));
            button.dataset.directoryId=id;
            if(complete)button.append(element('span',null,'music-dot'));
            button.append(element('strong',label));
            if(meta)button.append(element('small',meta,warning?'music-warning':''));
            return button;
        }
        function flagDirectory(directory,id){
            for(const node of directory.querySelectorAll('[data-directory-id]'))
                node.setAttribute('aria-pressed',String(node.dataset.directoryId===id));
        }
        function partTitle(part){return part.part_code+(part.part_title?' · '+part.part_title:'');}
        function renderParts(){
            const data=view.parts,parts=data?.parts||[];
            const summaryBar=bar(),layout=element('div',null,'music-mv-layout');
            const history=data&&restoreMenu({
                label:L('分段历史','Parts history'),versions:data.parts_versions?.map(version=>({...version,preview:version.summary})),
                currentNumber:data.current_parts_version_number,currentId:data.current_parts_version_id,revision:data.revision,
                targetType:'parts',args:{plan_id:view.planId}
            });
            if(!parts.length){
                empty(L('暂无视频分段。','No video parts yet.'));
                if(history){summaryBar.append(history);host.prepend(summaryBar);}
                return;
            }
            const dir=element('nav',null,'music-mv-directory'),stream=element('div');
            dir.setAttribute('aria-label',L('分段目录','Part directory'));
            summaryBar.append(badge(selectedLabel(data.audio_binding),data.audio_binding?.mode==='draft_untimed'),
                badge(parts.length+L(' 段',' parts')),badge(L('已覆盖 ','Covered ')+seconds(data.total_covered_sec)),
                badge(L('单段上限 ','Part cap ')+seconds(data.default_cap_sec)));
            const retime=parts.filter(part=>part.needs_retime).length;
            if(retime)summaryBar.append(badge(retime+L(' 段待重对齐',' to realign'),true));
            for(const gap of data.coverage_gaps||[])summaryBar.append(badge(L('未覆盖区间 ','Uncovered ')+range(gap),true));
            summaryBar.append(history);
            for(const part of parts){
                const entry=directoryChoice(part.part_code,part.id,view.partId===part.id,()=>{
                    jumpPart(part.id);flagDirectory(dir,part.id);
                },part.part_title);
                dir.append(entry);
                const card=element('article',null,'music-mv-card');card.dataset.partId=part.id;
                card.append(element('h3',partTitle(part)));
                const cues=bar();cues.append(badge(range(part)),badge(seconds(part.duration_sec)));
                if(part.section_label)cues.append(badge(part.section_label));
                if(contentNames[part.content_kind])cues.append(badge(L(...contentNames[part.content_kind])));
                if(part.needs_retime)cues.append(badge(L('待重对齐','Realignment needed'),true));
                cues.append(listenToPart(data,part),action(L('查看视频提示词 →','Video prompt →'),()=>{
                    view.partId=part.id;void switchStage('prompts');
                }));
                card.append(cues);
                if(part.source_text)card.append(element('pre',part.source_text));
                if(part.beat_refs?.length){
                    card.append(element('h4',L('段内镜头参考','Shot references')));
                    for(const beat of part.beat_refs){
                        const row=element('div',null,'music-mv-ref-row');
                        row.append(badge(range(beat)),badge(L(...(beatNames[beat.kind]||beatNames.other))),element('span',beat.summary||''));
                        for(const id of beat.asset_ids||[]){
                            const asset=view.assets?.assets.find(item=>item.id===id);
                            row.append(action(asset?.name||L('待指定资产','Unassigned asset'),()=>openAssetSheet(id)));
                        }
                        card.append(row);
                    }
                }
                stream.append(card);
            }
            layout.append(dir,stream);host.replaceChildren(summaryBar,layout);
            if(view.jumpToPart){
                view.jumpToPart=false;const partId=view.partId;
                requestAnimationFrame(()=>{if(view.stage==='parts')jumpPart(partId);});
            }
        }
        function editorDraft(key,{planId,itemId,fieldName,kind,base}){
            let draft=view.drafts.get(key);
            if(!draft){
                draft={key,planId,itemId,fieldName,kind,base,value:base,timer:0};view.drafts.set(key,draft);
            }
            return draft;
        }
        function editable(outer,{planId,itemId,fieldName,kind,base},label,rows){
            const key=[kind,planId,itemId,fieldName].join(':');
            const input=editor(label,view.drafts.get(key)?.value??base,rows);
            input.dataset.draftKey=key;input.dataset.savedBase=base;
            const makeDraft=()=>editorDraft(key,{planId,itemId,fieldName,kind,base:input.dataset.savedBase});
            if(view.drafts.has(key))view.drafts.get(key).node=input;
            const change=()=>{
                const draft=makeDraft();
                draft.value=input.value;draft.node=input;
                clearTimeout(draft.timer);
                if(!draft.composing)draft.timer=setTimeout(()=>void saveDraft(draft),700);
                statusMessage(L('未保存','Unsaved'));
            };
            input.addEventListener('compositionstart',()=>{
                const draft=makeDraft();
                draft.composing=true;clearTimeout(draft.timer);
            });
            input.addEventListener('compositionend',()=>{
                const draft=view.drafts.get(key);if(draft)draft.composing=false;
                change();
            });
            input.oninput=change;
            input.onblur=()=>{const draft=view.drafts.get(key);if(draft&&!draft.composing&&!draft.blocked)void saveDraft(draft);};
            outer.append(input);
            return input;
        }
        function readDraftParent(draft){
            const sub=draft.kind==='asset'?'assets?include_archived=true':'parts';
            return api(planURL(draft.planId)+'/'+sub);
        }
        function currentDraftItem(data,draft){
            return (draft.kind==='asset'?data.assets:data.parts).find(item=>item.id===draft.itemId);
        }
        function showDraftConflict(draft,remoteValue){
            draft.blocked=true;
            if(draft.conflict?.open){
                draft.conflict.querySelector('[data-remote-value]').value=remoteValue;
                draft.conflict.querySelector('[data-local-value]').value=draft.value;
                draft.reviewed={remote:remoteValue,local:draft.value};
                return;
            }
            draft.reviewed={remote:remoteValue,local:draft.value};
            const dialog=element('dialog',null,'music-conflict-dialog');
            const title=element('h2',L('本页草稿与已保存内容冲突','This draft conflicts with saved content'));
            dialog.setAttribute('aria-label',title.textContent);
            const info=muted(L('保存本页草稿会替换下方显示的字段。读取已保存内容会放弃此字段的草稿。','Saving replaces the field shown below. Loading the saved value discards this field’s local draft.'));
            const columns=element('div',null,'music-conflict-columns');
            const local=editor(L('本页草稿','This page’s draft'),draft.value);
            local.dataset.localValue='';local.readOnly=true;
            const remote=editor(L('服务端已保存内容','Saved content'),remoteValue);
            remote.dataset.remoteValue='';remote.readOnly=true;
            field(columns,L('本页草稿','This page’s draft'),local);
            field(columns,L('服务端已保存内容','Saved content'),remote);
            const controls=element('div',null,'music-dialog-actions');
            const resolve=keep=>void queue(async()=>{
                const data=await readDraftParent(draft),item=currentDraftItem(data,draft);
                if(!item||item.archived){statusMessage(L('此条目已移除或归档，草稿仍保留。','The item was removed or archived. The draft is retained.'),true);return;}
                const saved=item[draft.fieldName]||'';
                if(saved!==draft.reviewed.remote||draft.value!==draft.reviewed.local){showDraftConflict(draft,saved);return;}
                dialog.close();draft.blocked=false;
                if(keep){draft.base=saved;await writeDraft(draft);}
                else{view.drafts.delete(draft.key);statusMessage(L('已读取最新内容','Latest content loaded'));await show(view.stage,{force:true});}
            });
            controls.append(action(L('保存本页草稿','Save this draft'),()=>resolve(true),'music-primary-button'),
                action(L('加载已保存内容','Load saved content'),()=>resolve(false)),action(L('稍后处理','Resolve later'),()=>dialog.close()));
            dialog.append(title,info,columns,controls);document.body.append(dialog);
            draft.conflict=dialog;
            dialog.addEventListener('close',()=>{
                dialog.remove();draft.conflict=null;
                if(draft.blocked){
                    statusMessage(L('草稿待复核。','The draft needs review.'),true);
                    status.append(' ',action(L('查看冲突','Review conflict'),()=>void saveDraft(draft,true)));
                }
            },{once:true});
            dialog.showModal();
        }
        async function writeDraft(draft,recheck=false){
            if(view.drafts.get(draft.key)!==draft||draft.composing)return true;
            if(draft.blocked&&!recheck)return false;
            const desired=draft.value;
            let data;
            try{data=await readDraftParent(draft);}
            catch(error){if(error.status!==404)throw error;}
            const item=data&&currentDraftItem(data,draft);
            if(!item||item.archived){
                draft.blocked=true;
                statusMessage(L('此条目已移除或归档，草稿仍保留。','The item was removed or archived. The draft is retained.'),true);
                status.append(' ',action(L('复制草稿','Copy draft'),event=>void copyText(event.currentTarget,draft.value)),
                    action(L('放弃草稿','Discard draft'),()=>{view.drafts.delete(draft.key);statusMessage();void reload();}));
                return false;
            }
            const remote=item[draft.fieldName]||'';
            if(remote!==draft.base&&remote!==desired){showDraftConflict(draft,remote);return false;}
            if(remote===desired){
                if(draft.node)draft.node.dataset.savedBase=desired;
                if(draft.value===desired)view.drafts.delete(draft.key);
                else draft.base=desired;
                return true;
            }
            const asset=draft.kind==='asset';
            const args=asset?{plan_id:draft.planId,asset_id:item.id,name:item.name,body_markdown:desired}:
                {plan_id:draft.planId,part_id:item.id,video_prompt:draft.fieldName==='video_prompt'?desired:item.video_prompt||'',
                    clear_review:false,...(draft.fieldName==='prompt_note'?{prompt_note:desired}:{})};
            let conflict=false;
            const receipt=await command(asset?'save_mv_asset':'set_part_video_prompt',args,data.revision,()=>{
                draft.base=desired;draft.blocked=false;
                if(draft.node)draft.node.dataset.savedBase=desired;
                if(draft.value===desired)view.drafts.delete(draft.key);
                // Keep the editor mounted. Refresh the next read baseline and any saved preview.
                const current=asset?view.assets?.assets.find(currentItem=>currentItem.id===draft.itemId):view.parts?.parts.find(currentItem=>currentItem.id===draft.itemId);
                if(current)current[draft.fieldName]=desired;
                if(!asset&&draft.fieldName==='video_prompt'){
                    const button=[...host.querySelectorAll('[data-directory-id]')].find(node=>node.dataset.directoryId===draft.itemId);
                    if(button){
                        const dot=button.querySelector('.music-dot');
                        if(desired&&!dot)button.prepend(element('span',null,'music-dot'));
                        if(!desired)dot?.remove();
                    }
                }
            },()=>{conflict=true;});
            if(conflict&&!recheck)return writeDraft(draft,true);
            if(conflict){statusMessage(L('作品仍在更新。草稿已保留，请重试保存。','The project is still changing. The draft is retained. Try saving again.'),true);}
            if(!receipt&&!view.pending&&!draft.blocked)status.append(' ',action(L('重试保存','Retry save'),()=>void saveDraft(draft,true)));
            if(receipt&&view.planId===draft.planId&&view.stage===(asset?'assets':'prompts'))await reload();
            return Boolean(receipt);
        }
        function saveDraft(draft,recheck=false){
            clearTimeout(draft.timer);
            return queue(()=>writeDraft(draft,recheck));
        }
        async function flushDrafts(){
            const drafts=[...view.drafts.values()];
            for(const draft of drafts){
                if(draft.composing||!await saveDraft(draft))return false;
            }
            return !view.pending;
        }
        function visualAnchor(anchor){
            const rows=[
                ['style_lineage','画风血统','Style lineage'],['shared_motif','共用母题','Shared motif'],
                ['color_value_plan','色彩明度分工','Color and value plan'],['silhouette_contrast','群像轮廓对位','Silhouette contrast']
            ];
            const content=element('div');
            for(const [key,zh,en] of rows){
                if(!anchor?.[key])continue;
                const line=element('p');
                line.append(element('strong',L(zh,en)),' · '+anchor[key]);content.append(line);
            }
            if(anchor?.rename_replacements?.length){
                const substitutions=bar();
                substitutions.append(element('strong',L('外观升维替换表','Appearance substitutions')));
                for(const item of anchor.rename_replacements)substitutions.append(badge(item.from_term+' → '+item.to_term));
                content.append(substitutions);
            }
            if(!content.children.length)content.append(muted(L('尚未保存视觉母体。','No visual anchor is saved.')));
            return details(L('全片视觉母体锚定','Visual anchor'),content,'music-mv-anchor');
        }
        function renderAssets(){
            const all=view.assets?.assets||[],visible=all.filter(item=>!item.archived);
            if(!visible.length){
                empty(L('暂无资产。','No assets yet.'));
                if(view.assets)host.prepend(visualAnchor(view.assets.visual_anchor));
                return;
            }
            if(!visible.find(asset=>asset.id===view.assetId))view.assetId=visible[0].id;
            const anchor=visualAnchor(view.assets.visual_anchor);
            const layout=element('div',null,'music-mv-layout'),dir=element('nav',null,'music-mv-directory'),detail=element('section',null,'music-mv-detail');
            dir.setAttribute('aria-label',L('资产目录','Asset directory'));
            for(const [category,zh,en] of categories){
                const items=visible.filter(asset=>category?asset.category===category:!categories.slice(0,-1).some(([id])=>id===asset.category));
                if(!items.length)continue;
                dir.append(element('h3',L(zh,en)));
                for(const asset of items)dir.append(directoryChoice(asset.name,asset.id,asset.id===view.assetId,async()=>{
                    const planId=view.planId;
                    if(!await flushDrafts()||view.stage!=='assets'||view.planId!==planId)return;
                    view.assetId=asset.id;
                    if(!dir.isConnected){await reload();return;}
                    flagDirectory(dir,asset.id);drawAsset(asset);
                    if(matchMedia('(max-width: 760px)').matches)detail.scrollIntoView({block:'nearest'});
                },asset.layout_badge));
            }
            function drawAsset(asset){
                const header=bar(),planId=view.planId;
                header.append(element('h2',asset.name));
                if(asset.layout_badge)header.append(badge(asset.layout_badge));
                detail.replaceChildren(header);
                for(const note of [asset.scope_note,asset.design_note])if(note)detail.append(element('pre',note,'music-muted'));
                const input=editable(detail,{planId,itemId:asset.id,fieldName:'body_markdown',kind:'asset',base:asset.body_markdown||''},L('资产提示词','Asset prompt'),10);
                header.append(action(L('复制','Copy'),event=>void copyText(event.currentTarget,input.value)));
                header.append(restoreMenu({
                    label:L('资产提示词历史','Asset prompt history'),versions:asset.versions,
                    currentNumber:asset.current_version_number,currentId:asset.current_version_id,revision:view.assets.revision,
                    targetType:'asset',args:{plan_id:planId,asset_id:asset.id}
                }));
                if(asset.used_in_parts?.length){
                    const uses=bar();
                    uses.append(element('strong',L('出场分段','Used in parts')));
                    for(const part of asset.used_in_parts)uses.append(action(part.part_code+' · '+part.part_title,()=>jumpPart(part.part_id)));
                    detail.append(uses);
                }
            }
            drawAsset(visible.find(asset=>asset.id===view.assetId));
            layout.append(dir,detail);host.replaceChildren(anchor,layout);
        }
        function referenceToken(ref){return '@'+(mediaNames[ref.media_type]?.[0]||'')+ref.slot;}
        function promptPreview(raw,part){
            const content=element('article',null,'music-reading music-mv-prompts');
            const refs=part.asset_refs||[];
            for(const line of raw.split(/\r?\n/)){
                const header=line.match(/^\s*【(基础设定|场景与人物初态|画面内容)】(.*)$/);
                if(header)content.append(element('h3','【'+header[1]+'】'));
                if(header&&!header[2].trim())continue;
                const text=header?header[2]:line;
                const row=element('p',null,/^\s*镜头\s*\d+\s*[｜|]/.test(text)?'music-mv-shot':'');
                const regex=/@(图片|音频|视频)([1-9]\d*)/g;
                let offset=0;
                for(const match of text.matchAll(regex)){
                    row.append(document.createTextNode(text.slice(offset,match.index)));
                    const ref=refs.find(item=>referenceToken(item)===match[0]);
                    if(ref){
                        const button=action(match[0],()=>openAssetSheet(ref.asset_id,ref.name),'music-secondary-button');
                        if(ref.status==='missing'||ref.status==='archived')button.classList.add('music-warning');
                        row.append(button);
                    }else row.append(action(match[0],()=>openAssetSheet('',L('待指定资产','Unassigned asset')),'music-secondary-button music-warning'));
                    offset=match.index+match[0].length;
                }
                row.append(document.createTextNode(text.slice(offset)));
                if(!text)row.append(element('br'));
                content.append(row);
            }
            return content;
        }
        function referenceTable(part){
            const section=element('section'),refs=part.asset_refs||[];
            section.append(element('h3',L('多参考节点按序连线表','Ordered reference connections')));
            if(!refs.length){section.append(muted(L('此段暂无参考节点连线。','This part has no reference connections.')));return section;}
            for(const [type,names] of Object.entries(mediaNames)){
                const group=refs.filter(ref=>ref.media_type===type).sort((a,b)=>a.slot-b.slot);
                if(!group.length)continue;
                section.append(element('h4',L(...names)));
                for(const ref of group){
                    const row=element('div',null,'music-mv-ref-row');
                    const asset=view.assets?.assets.find(item=>item.id===ref.asset_id);
                    const slot=badge(referenceToken(ref));slot.lang='zh-CN';
                    row.append(slot,action(ref.name||asset?.name||L('待指定资产','Unassigned asset'),()=>openAssetSheet(ref.asset_id,ref.name)));
                    if(ref.category||asset?.category)row.append(badge(categoryName(ref.category||asset.category)));
                    if(ref.role)row.append(element('span',ref.role));
                    if(ref.status==='archived'||asset?.archived)row.append(badge(L('已归档','Archived'),true));
                    else if(ref.status==='missing'||!asset)row.append(badge(L('缺少资产','Missing'),true));
                    section.append(row);
                }
            }
            return section;
        }
        function renderPrompts(){
            const data=view.parts,parts=data?.parts||[];
            if(!parts.length){empty(L('暂无视频分段，建立分段后可在此查看或编辑视频提示词。','No parts yet. Create parts first to view or edit video prompts.'));return;}
            if(!parts.find(part=>part.id===view.partId))view.partId=parts[0].id;
            const layout=element('div',null,'music-mv-layout'),dir=element('nav',null,'music-mv-directory'),detail=element('section',null,'music-mv-detail');
            dir.setAttribute('aria-label',L('视频提示词目录','Video prompt directory'));
            for(const part of parts){
                const meta=seconds(part.duration_sec)+(part.video_prompt_needs_review?' · '+L('待复核','Review needed'):'');
                dir.append(directoryChoice(partTitle(part),part.id,view.partId===part.id,async()=>{
                    const planId=view.planId;
                    if(!await flushDrafts()||view.stage!=='prompts'||view.planId!==planId)return;
                    view.partId=part.id;
                    if(!dir.isConnected){await reload();return;}
                    flagDirectory(dir,part.id);drawPrompt(part);
                    if(matchMedia('(max-width: 760px)').matches)detail.scrollIntoView({block:'nearest'});
                },meta,Boolean(part.video_prompt),part.video_prompt_needs_review));
            }
            function drawPrompt(part){
                const header=bar(),planId=view.planId;
                const promptKey=['prompt',planId,part.id,'video_prompt'].join(':');
                const raw=()=>view.drafts.get(promptKey)?.value??part.video_prompt??'';
                const showingEditor=!raw()||view.promptEditing.has(promptKey);
                const title=element('h2',partTitle(part));
                header.append(badge(range(part)+' · '+seconds(part.duration_sec)),listenToPart(data,part));
                const toggle=action(showingEditor?L('阅读排版','Formatted view'):L('编辑原文','Edit source'),async()=>{
                    if(showingEditor&&!await flushDrafts())return;
                    if(showingEditor)view.promptEditing.delete(promptKey);else view.promptEditing.add(promptKey);
                    if(!detail.isConnected){
                        if(view.stage==='prompts'&&view.planId===planId&&view.partId===part.id)await reload();
                        return;
                    }
                    drawPrompt(part);
                    if(!showingEditor)detail.querySelector('[data-draft-key]')?.focus({preventScroll:true});
                });
                header.append(toggle,action(L('复制提示词','Copy prompt'),event=>void copyText(event.currentTarget,raw())));
                if(part.video_prompt_needs_review)header.append(badge(L('待复核','Review needed'),true));
                if(part.needs_retime)header.append(badge(L('待重对齐','Realignment needed'),true));
                header.append(restoreMenu({
                    label:L('视频提示词历史','Video prompt history'),versions:part.video_prompt_versions,
                    currentNumber:part.current_video_prompt_version_number,currentId:part.current_video_prompt_version_id,revision:data.revision,
                    targetType:'video_prompt',args:{plan_id:planId,part_id:part.id}
                }));
                detail.replaceChildren(title,header,details(L('对应歌词与留白','Lyrics and gaps in this part'),
                    element('pre',part.source_text||L('暂无此段来源文字','No source text for this part'))));
                if(showingEditor)editable(detail,{planId,itemId:part.id,fieldName:'video_prompt',kind:'prompt',base:part.video_prompt||''},L('视频提示词原文','Video prompt source'),12);
                else detail.append(promptPreview(raw(),part));
                detail.append(referenceTable(part));
                const notesTitle=element('h3',L('导演简注与对时说明','Director’s timing notes'));
                detail.append(notesTitle);
                editable(detail,{planId,itemId:part.id,fieldName:'prompt_note',kind:'prompt',base:part.prompt_note||''},notesTitle.textContent,4);
            }
            drawPrompt(parts.find(part=>part.id===view.partId));
            layout.append(dir,detail);host.replaceChildren(layout);
        }
        window.addEventListener('beforeunload',event=>{
            if(view.pending||view.drafts.size||view.timelineDrafts.size||[...view.srtDrafts.values()].some(text=>text.trim())){
                event.preventDefault();event.returnValue='';
            }
        });
        return {update,reload,show,flush:flushDrafts};
    }
    window.StudioMusicMV={mount};
})();
