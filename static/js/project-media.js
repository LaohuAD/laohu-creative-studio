// Shared files grouped by content. Selecting a project changes the view only.
const projectMedia = (() => {
    const params = new URLSearchParams(location.search);
    const base = '/api/studio/project-media';
    const L = (zh, en) => window.StudioI18n?.lang?.() === 'en' ? en : zh;
    let module = params.get('module') || '', pid = params.get('project') || '';
    let picking = false, query = '', kind = '', data = null, pending = null, error = '';
    const labels = {
        recorded:['记录画布', 'Recorded canvas'], used:['作品引用', 'Used in work'], generated:['项目生成', 'Generated here'],
        export:['导出成片', 'Export'], source:['素材来源', 'Source'], linked:['手动加入', 'Added to project']
    };
    const kinds = {image:['图片','Image'],video:['视频','Video'],audio:['音频','Audio'],text:['文本','Text'],file:['文件','File']};
    const option = (value, label, selected) => '<option value="'+escapeAttr(value)+'"'+(value===selected?' selected':'')+'>'+escapeHtml(label)+'</option>';
    const button = (action, text) => '<button class="asset-btn" type="button" data-media-action="'+action+'">'+escapeHtml(text)+'</button>';
    const moduleName = id => {
        const mod = data.modules.find(m=>m.id===id);
        return mod ? L(mod.zh, mod.en) : id;
    };

    async function load(){
        error='';
        const request=apiJson(base,{cache:'no-store'});
        pending=request;
        try{
            const result=await request;
            if(pending===request) data=result;
        }catch(err){
            if(pending===request) error=err.message;
        }finally{
            if(pending===request){
                pending=null;
                if(activeTab==='projects') draw();
            }
        }
    }
    function draw(){
        if(!data){
            root.innerHTML='<div class="empty-state">'+escapeHtml(error || L('正在读取项目素材…','Loading project media…'))+'</div>';
            if(!pending && !error) load();
            return;
        }
        if(error) setStatus(error);
        const projects = data.projects.filter(p=>p.module===module);
        const selected = projects.find(p=>p.project_id===pid);
        const counts=new Map();
        projects.forEach(p=>counts.set(p.name,(counts.get(p.name)||0)+1));
        const projectLabel=p=>counts.get(p.name)>1 ? p.name+' · '+p.project_id.slice(-8) : p.name;
        const problems = module === 'motion' && pid ? data.sync_errors?.[pid] : [];
        const controls = [
            '<label>'+L('板块','Module')+'<select data-media-field="module">'+option('',L('全部板块','All modules'),module)+data.modules.map(m=>option(m.id,L(m.zh,m.en),module)).join('')+'</select></label>',
            module ? '<label>'+L('项目','Project')+'<select data-media-field="project">'+option('',L('全部项目','All projects'),pid)+projects.map(p=>option(p.project_id,projectLabel(p),pid)).join('')+'</select></label>' : '',
            '<label>'+L('类型','Type')+'<select data-media-field="kind">'+option('',L('全部类型','All types'),kind)+Object.entries(kinds).map(([id,title])=>option(id,L(...title),kind)).join('')+'</select></label>',
            '<label>'+L('名称','Name')+'<input type="search" data-media-field="search" value="'+escapeAttr(query)+'"></label>',
            selected ? button('pick',picking ? L('返回项目素材','Back to project media') : L('从总库选取','Choose from library')) : '',
            selected && ['motion','hypit'].includes(module) ? button('folder',L('打开工程目录','Open project folder')) : ''
        ].join('');
        const context=JSON.stringify([module,pid,kind,picking]);
        const previous=root.querySelector('[data-media-rows]');
        const top=previous?.dataset.context===context?previous.scrollTop:0;
        const left=previous?.dataset.context===context?previous.scrollLeft:0;
        root.innerHTML='<section class="asset-panel project-media-panel"><div class="content-toolbar project-media-controls">'+controls+'</div>'+(problems?.length ? '<p role="status">'+escapeHtml(problems.join(' · '))+'</p>' : '')+'<div class="content-scroll" data-media-rows></div></section>';
        drawRows();
        const rows=root.querySelector('[data-media-rows]');
        rows.dataset.context=context;
        rows.scrollTop=top;
        rows.scrollLeft=left;
    }
    function drawRows(){
        const host=root.querySelector('[data-media-rows]');
        if(!host) return;
        const items=data.items.filter(item=>(!kind || item.kind===kind) && item.names.some(name=>name.toLowerCase().includes(query.trim().toLowerCase())) &&
            (picking || !module || item.projects.some(p=>p.module===module && (!pid || p.project_id===pid))));
        const head=[L('素材','File'),L('类型','Type'),L('来源与使用项目','Sources and projects'),L('操作','Actions')];
        host.innerHTML='<table class="project-media-table"><thead><tr>'+head.map(t=>'<th scope="col">'+t+'</th>').join('')+'</tr></thead><tbody>'+items.map(item=>{
            const here=item.projects.find(p=>p.module===module && p.project_id===pid);
            const uses=item.projects.map(p=>'<div>'+escapeHtml(moduleName(p.module)+' · '+p.name)+' <small>'+p.roles.map(r=>L(...labels[r])).join(' / ')+'</small></div>').join('');
            const pin=pid ? (here?.roles.includes('linked') ? button('unpin',L('移除手动引用','Remove reference')) : button('pin',L('加入项目素材','Add to project'))) : '';
            const native=pid && module==='motion' && !here?.roles.includes('used') ? button('input',L('放入动画素材栏','Add to native bin')) : '';
            const name = item.kind === 'file'
                ? '<a href="'+escapeAttr(item.url)+'" download>'+escapeHtml(item.name)+'</a>'
                : button('preview',item.name);
            return '<tr data-media-id="'+escapeAttr(item.id)+'"><td>'+name+'</td><td>' +escapeHtml(L(...(kinds[item.kind]||kinds.file)))+'</td><td>'+(uses||L('未关联项目','Unassigned'))+'</td><td><div class="panel-actions">'+pin+native+button('copy',L('复制素材引用','Copy reference'))+button('reveal',L('在文件夹中显示','Show in folder'))+'</div></td></tr>';
        }).join('')+'</tbody></table>'+(items.length?'':'<div class="empty-state">'+L('没有符合条件的素材','No matching files')+'</div>');
    }
    root.addEventListener('input',event=>{
        if(event.target.dataset.mediaField==='search'){query=event.target.value;drawRows();}
    });
    root.addEventListener('change',event=>{
        const field=event.target.dataset.mediaField;
        if(field==='module'){module=event.target.value;pid='';picking=false;}
        else if(field==='project'){pid=event.target.value;picking=false;}
        else if(field==='kind'){kind=event.target.value;}
        else return;
        draw();
    });
    root.addEventListener('click',async event=>{
        const target=event.target.closest('[data-media-action]');
        if(!target) return;
        const action=target.dataset.mediaAction;
        if(action==='pick'){picking=!picking;draw();return;}
        const mid=target.closest('[data-media-id]')?.dataset.mediaId || '';
        const project=base+'/'+encodeURIComponent(module)+'/'+encodeURIComponent(pid);
        target.disabled=true;
        try{
            if(action==='preview'){
                await showDetailPreview('project',mid,data.items.find(item=>item.id===mid));
            }
            else if(action==='copy'){
                const row=data.items.find(item=>item.id===mid);
                if(row) setStatus(await copyTextToClipboard(row.url) ? L('已复制共享素材地址','Shared media address copied') : L('复制失败，请重试','Copy failed. Try again.'));
            }
            else if(action==='folder') await apiJson(project+'/open-folder',{method:'POST'});
            else if(action==='reveal') await apiJson(base+'/files/'+encodeURIComponent(mid)+'/reveal',{method:'POST'});
            else {
                if(action==='input'){
                    await apiJson('/api/studio/motion/projects/'+encodeURIComponent(pid)+'/inputs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({[mid.startsWith('res_')?'result_id':'asset_id']:mid})});
                } else {
                    await apiJson(project+'/references/'+encodeURIComponent(mid),{method:action==='pin'?'PUT':'DELETE'});
                }
                await load();
                setStatus(error || L('项目素材已更新','Project media updated'));
            }
        }catch(err){setStatus(err.message);}
        finally{target.disabled=false;}
    });
    return {draw,load};
})();
