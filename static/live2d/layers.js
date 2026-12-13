// The trial rig shares image resources, never the project's editable metadata.
const directions = {
    front:['正面','Front',0,0], left:['左转','Left',-30,0], right:['右转','Right',30,0],
    up:['抬头','Up',0,30], down:['低头','Down',0,-30],
};
const groups = {all:['全部','All'],face:['面部','Face'],head:['头耳','Head'],hair:['头发','Hair'],body:['身体','Body'],other:['其他','Other']};
function group(part) {
    if (part.group && Object.hasOwn(groups,part.group)) return part.group;
    if (/hair|ahoge|twin_tail/.test(part.role)) return 'hair';
    if (/^(eye|brow|mouth|nose|cheek)/.test(part.role)) return 'face';
    if (/^(head|ear)/.test(part.role)) return 'head';
    if (/^(body|arm|neck|leg)/.test(part.role)) return 'body';
    return 'other';
}
const fields = ['id','name','visible','zIndex','opacity','clipBy','invertMask','offsetX','offsetY','scale','keyformOffsets'];
const clone = part => ({...part,keyformOffsets:structuredClone(part.keyformOffsets)});
const name = part => part.name || part.id;

export function createLayers({stage, L, options, node, button, press, $}) {
    let model, selected, direction, category = 'all';
    const root = $('layers');
    const tools = node(root,'div','','row layer-tools');
    const explode = button(tools,L('展开分层','Explode'),()=>{showPivots(false); options.explodedView = !options.explodedView; sync();});
    const exit = button(tools,L('退出独显','Exit solo'),()=>{delete options.soloPartId; sync();});
    const pivots = button(tools,L('检查支点','Pivots'),()=>showPivots(markers.hidden));
    const markers = node($('stage'),'div','','pivot-markers');
    const hint = node(root,'p',L('拖动支点试调。再次点击「检查支点」可查看表演效果。','Drag a pivot. Click Pivots again to see it in motion.'));
    const handles = new Map();
    markers.hidden = hint.hidden = true;
    function showPivots(on) {
        if (on) {
            select(null);
            delete options.soloPartId;
            delete options.explodedView;
            sync();
        }
        markers.hidden = hint.hidden = !on;
        press(pivots,on);
    }
    function buildPivots() {
        showPivots(false);
        handles.clear();
        markers.replaceChildren();
        const head = model.parts.some(p=>p.role==='head_base');
        const torso = model.parts.some(p=>p.role==='body');
        const anchors = {
            headCenter:[head,'头部中心','Head center'], headPivot:[head,'头部支点','Head pivot'],
            neckPivot:[head && torso,'颈部支点','Neck pivot'], bustCenter:[torso,'呼吸中心','Breathing center'],
        };
        for (const [key,[available,zh,en]] of Object.entries(anchors)) {
            const point = model.landmarks[key];
            if (!available || !Number.isFinite(point?.x) || !Number.isFinite(point?.y)) continue;
            const handle = node(markers,'button',L(zh,en));
            handle.className = key;
            const vertical = key === 'headCenter';
            const clamp = v=>Math.min(1,Math.max(0,v));
            handle.onpointerdown = e=>handle.setPointerCapture(e.pointerId);
            handle.onpointermove = e=>{
                if (!handle.hasPointerCapture(e.pointerId)) return;
                const {width,height} = markers.getBoundingClientRect();
                if (!vertical) point.x = clamp(point.x + e.movementX/width);
                point.y = clamp(point.y + e.movementY/height);
            };
            handle.onkeydown = e=>{
                if (!['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.key)) return;
                e.preventDefault();
                if (!vertical) point.x = clamp(point.x + ((e.key==='ArrowRight')-(e.key==='ArrowLeft'))/model.width);
                point.y = clamp(point.y + ((e.key==='ArrowDown')-(e.key==='ArrowUp'))/model.height);
            };
            handles.set(handle,point);
        }
        pivots.hidden = !handles.size;
    }
    const maskHint = node(root,'p',L('独显或展开分层时，暂不显示蒙版效果。','Masks are bypassed in solo or exploded view.'));
    const search = node(root,'input');
    search.type = 'search';
    search.placeholder = L('搜索图层名称或编号','Find a layer by name or ID');
    const tabs = node(root,'div','','row layer-tabs');
    const list = node(root,'div');
    const empty = node(root,'p',L('没有匹配的图层','No matching layers'));
    const rows = new Map();
    const sorted = () => model.parts.slice().sort((a,b)=>a.zIndex-b.zIndex).reverse();
    function sync() {
        press(explode,options.explodedView);
        exit.hidden = !options.soloPartId;
        maskHint.hidden = exit.hidden && !options.explodedView;
        for (const [part,row] of rows) {
            press(row.solo,options.soloPartId === part.id);
            row.visible.textContent = part.visible ? L('隐藏','Hide') : L('显示','Show');
            row.box.classList.toggle('muted',!part.visible);
            row.swapped = null;
            row.info.textContent = 'Z ' + part.zIndex + ' · ' + part.bounds.w + ' × ' + part.bounds.h;
        }
    }
    function filter() {
        const query = search.value.trim().toLowerCase();
        for (const tab of tabs.children) press(tab,tab.value === category);
        let count = 0;
        for (const [part,row] of rows) {
            row.box.hidden = (category !== 'all' && category !== group(part)) || !row.search.includes(query);
            if (!row.box.hidden) count++;
            if (row.box.hidden && selected === part) select(null);
        }
        empty.hidden = count > 0;
    }
    search.oninput = filter;
    function move(part,step) {
        const order = sorted();
        const index = order.indexOf(part);
        const other = order[index+step];
        if (!other) return;
        // Ties are common for paired limbs. Resolve only the affected run.
        order.splice(index,1);
        order.splice(index+step,0,part);
        part.zIndex = other.zIndex - step;
        for (let i=index+2*step; order[i]; i+=step) {
            if ((order[i].zIndex-order[i-step].zIndex)*step < 0) break;
            order[i].zIndex = order[i-step].zIndex-step;
        }
        const sibling = rows.get(other).box;
        if (step < 0) sibling.before(rows.get(part).box);
        else sibling.after(rows.get(part).box);
        model.parts = model.parts.slice();
        sync();
        select(part,direction);
        rows.get(part).box.scrollIntoView({block:'nearest'});
    }
    function slider(parent,label,min,max,value,unit,change) {
        const row = node(parent,'label','','tune');
        node(row,'span',label);
        const output = node(row,'output');
        const input = node(row,'input');
        Object.assign(input,{type:'range',min:Math.min(min,value),max:Math.max(max,value),value});
        output.textContent = value + unit;
        input.oninput = () => { output.textContent = input.value + unit; change(input.valueAsNumber); };
        return input;
    }
    function hair(editor,part) {
        const picker = node(editor,'label');
        node(picker,'span',L('微调部位','Hair part'));
        const parts = node(picker,'select');
        for (const p of sorted()) if (group(p)==='hair') parts.add(new Option(name(p),p.id));
        parts.value = part.id;
        parts.onchange = () => {
            const next = model.parts.find(p=>p.id === parts.value);
            category = 'hair';
            search.value = '';
            filter();
            select(next,direction);
            rows.get(next).box.scrollIntoView({block:'start'});
        };
        const views = node(editor,'div','','row angles');
        const detail = node(editor,'div','','hair-tune');
        function angle(key) {
            direction = key;
            for (const item of views.children) press(item,item.value === direction);
            detail.replaceChildren();
            if (!key) return;
            const base = key === 'front';
            const values = base ? part : part.keyformOffsets?.[key] ?? {};
            function set(field,value) {
                if (!base) {
                    part.keyformOffsets ??= {};
                    part.keyformOffsets[key] = values;
                }
                values[field] = value;
            }
            const [, ,x,y] = directions[key];
            node(detail,'small',base ? L('0° · 基础位置，影响所有角度','0° · Base for every angle') :
                (x || y) + '° · ' + L('相对正面微调','Relative to front'));
            const dx = slider(detail,L('水平 X','Horizontal X'),-60,60,values.offsetX ?? 0,' px',v=>set('offsetX',v));
            const dy = slider(detail,L('垂直 Y','Vertical Y'),-60,60,values.offsetY ?? 0,' px',v=>set('offsetY',v));
            slider(detail,L('缩放','Scale'),72,132,Math.round((values.scale ?? 1)*100),'%',v=>set('scale',v/100));
            const nudge = node(detail,'div','','row');
            for (const [label,input,delta] of [['←',dx,-1],['↑',dy,-1],['↓',dy,1],['→',dx,1]]) {
                button(nudge,label,()=>{ input.stepUp(delta); input.oninput(); }).title = label + ' 1 px';
            }
            button(nudge,L('恢复联动','Resume'),()=>angle(null));
        }
        for (const [key,[zh,en]] of Object.entries(directions)) button(views,L(zh,en),()=>angle(key)).value = key;
        angle(direction);
    }
    function select(part,angle=null) {
        if (selected) {
            const previous = rows.get(selected);
            previous.editor.hidden = true;
            previous.editor.replaceChildren();
            previous.pick.setAttribute('aria-expanded',false);
        }
        if (part) showPivots(false);
        selected = part;
        direction = angle;
        if (!part) return;
        const {editor,pick} = rows.get(part);
        pick.setAttribute('aria-expanded',true);
        editor.hidden = false;
        if (group(part) === 'hair') hair(editor,part);
        slider(editor,L('不透明度','Opacity'),0,100,Math.round(part.opacity*100),'%',v=>{part.opacity=v/100;});
        const mask = node(editor,'label');
        mask.hidden = model.parts.length < 2;
        node(mask,'span',L('裁剪蒙版','Clip to'));
        const selectMask = node(mask,'select');
        selectMask.add(new Option(L('无','None'),''));
        const target = model.parts.find(p=>p.id===part.clipBy) ?? model.parts.find(p=>p.role===part.clipBy);
        for (const p of sorted()) if (p !== part) selectMask.add(new Option(name(p),p.id));
        selectMask.value = target?.id ?? '';
        const invert = button(editor,L('反向蒙版','Invert mask'),()=>{part.invertMask = !part.invertMask; press(invert,part.invertMask);});
        invert.hidden = !selectMask.value;
        press(invert,part.invertMask);
        selectMask.onchange = () => { part.clipBy = selectMask.value; invert.hidden = !part.clipBy; };
        const actions = node(editor,'div','','row');
        button(actions,L('上移','Raise'),()=>move(part,-1)).disabled = sorted()[0] === part;
        button(actions,L('下移','Lower'),()=>move(part,1)).disabled = sorted().at(-1) === part;
        button(actions,L('重置此层','Reset layer'),()=>{
            const saved = stage.model.parts.find(p=>p.id === part.id);
            for (const key of fields) part[key] = structuredClone(saved[key]);
            model.parts = model.parts.slice();
            for (const p of sorted()) list.append(rows.get(p).box);
            sync();
            select(part,direction);
        });
    }
    function reset() {
        select(null);
        delete options.soloPartId;
        delete options.explodedView;
        model = {...stage.model,parts:stage.model.parts.map(clone),landmarks:structuredClone(stage.model.landmarks)};
        buildPivots();
        $('layerCount').textContent = model.parts.length;
        rows.clear();
        list.replaceChildren();
        tabs.replaceChildren();
        const available = new Set(model.parts.map(group));
        $('hair').hidden = !available.has('hair');
        explode.hidden = model.parts.length < 2;
        if (!available.has(category)) category = 'all';
        for (const [key,label] of Object.entries(groups)) {
            if (key !== 'all' && !available.has(key)) continue;
            button(tabs,L(...label),()=>{category = key; filter();}).value = key;
        }
        for (const part of sorted()) {
            const box = node(list,'div','','part');
            const pick = button(box,'',()=>{
                const open = selected !== part;
                select(open ? part : null,open && group(part)==='hair' ? direction || 'front' : null);
                if (open) box.scrollIntoView({block:'nearest'});
            });
            pick.className = 'pick';
            pick.setAttribute('aria-expanded',false);
            pick.title = part.id;
            const img = node(pick,'img');
            img.alt = '';
            // Several meshes may use different areas of the same managed image.
            img.src = part.thumbnail || part.imageUrl;
            const meta = node(pick,'span');
            node(meta,'strong',name(part));
            const info = node(meta,'small');
            const solo = button(box,L('独显','Solo'),()=>{
                showPivots(false);
                options.soloPartId = options.soloPartId === part.id ? null : part.id;
                sync();
            });
            const visible = button(box,'',()=>{part.visible = !part.visible; sync();});
            const editor = node(box,'div','','layer-editor');
            editor.hidden = true;
            rows.set(part,{box,pick,info,solo,visible,editor,search:[part.name,part.id,part.role].join(' ').toLowerCase()});
        }
        filter();
        sync();
    }
    return {
        reset,
        dynamic() {
            const changed = stage.renderer.activeDynamicZIds || [];
            for (const [part,row] of rows) {
                const swapped = changed.includes(part.id);
                if (row.swapped === swapped) continue;
                row.swapped = swapped;
                row.info.textContent = 'Z ' + part.zIndex + ' · ' + (swapped ? L('动态换层','Auto order') : part.bounds.w + ' × ' + part.bounds.h);
            }
        },
        get model() { return model; },
        get selectedId() { return selected?.id; },
        get hairActive() { return selected && group(selected) === 'hair'; },
        openHair() {
            category = 'hair';
            search.value = '';
            filter();
            select(sorted().find(p=>group(p)==='hair'),'front');
            $('inspector').scrollTop = 0;
        },
        leave() {
            showPivots(false);
            select(null);
            delete options.soloPartId;
            delete options.explodedView;
            sync();
        },
        get checkingPivots() { return !markers.hidden; },
        positionPivots({zoom,panX,panY}) {
            const w = stage.canvas.clientWidth, h = stage.canvas.clientHeight;
            const scale = .94 * zoom * Math.min(w/model.width,h/model.height);
            Object.assign(markers.style,{width:model.width*scale+'px',height:model.height*scale+'px',
                left:(1+panX)*50+'%',top:(1-panY)*50+'%'});
            for (const [handle,point] of handles) {
                handle.style.left = point.x*100+'%';
                handle.style.top = point.y*100+'%';
                handle.title = 'X ' + (point.x*model.width).toFixed(1) + ' · Y ' + (point.y*model.height).toFixed(1);
            }
        },
        get angle() {
            if (!direction) return;
            const [, ,angleX,angleY] = directions[direction];
            return {angleX,angleY,angleZ:0};
        },
        pivotChanges: () => Object.fromEntries([...handles].filter(([el,point])=>{
            const saved = stage.model.landmarks[el.className];
            return point.x !== saved.x || point.y !== saved.y;
        }).map(([el,point])=>[el.className,point])),
        snapshot: () => model.parts.map(part=>Object.fromEntries(fields.map(key=>[key,part[key]]))),
    };
}
