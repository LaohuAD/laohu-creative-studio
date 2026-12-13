import {rigPoint} from './pet-performance.js';
const el=id=>document.getElementById(id);

// Draw diagnostic points on an independent surface. PiP and recording read
// the companion canvas directly, so they never see these guides.
export function inspectMotion(pet,run,frame,clock) {
    if(run.index>=run.list.length) return;
    const {model,renderer,camera}=pet.model.stage;
    const parts=renderer.loadedByRole;
    const screen=el('petBones');
    screen.hidden=false;
    const area=pet.area.getBoundingClientRect();
    const view=pet.canvas.getBoundingClientRect();
    const scale=.94*camera.zoom*Math.min(view.width/model.width,view.height/model.height);
    const ctx=screen.getContext('2d');
    const ratio=Math.min(2,devicePixelRatio||1);
    const width=Math.round(area.width*ratio),height=Math.round(area.height*ratio);
    if(screen.width!==width || screen.height!==height) {
        screen.width=width;
        screen.height=height;
    }
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.clearRect(0,0,area.width,area.height);
    const pixel=p=>({x:(p.x-model.width/2)*scale+view.width*(1+camera.panX)/2,
        y:(p.y-model.height/2)*scale+view.height*(1-camera.panY)/2});
    ctx.translate(view.left-area.left,view.top-area.top);
    const L=pet.L;
    function line(...points) {
        const nodes=points.filter(Boolean).map(pixel);
        ctx.beginPath();
        for (const {x,y} of nodes) ctx.lineTo(x,y);
        ctx.strokeStyle='#193560bb'; ctx.lineWidth=5; ctx.stroke();
        ctx.strokeStyle='#83f4eb';ctx.lineWidth=2;ctx.stroke();
        for(const {x,y} of nodes) {
            if(!Number.isFinite(x+y)||x<0||y<0||x>view.width||y>view.height)
                run.issues.add(run.current.action+L(' · 关节出框',' · outside frame'));
            ctx.beginPath();ctx.arc(x,y,4,0,2*Math.PI);ctx.fillStyle='#ffdb74';ctx.fill();
            ctx.strokeStyle='#183558';ctx.stroke();
        }
    }
    function joint(role,u=.5,v=.5) {
        const part=parts.get(role);
        if(!part?.meta.visible) { run.issues.add(L('缺少或隐藏 ','Missing or hidden ')+role);return; }
        const b=part.bounds;
        return rigPoint(part,b.x+b.w*u,b.y+b.h*v);
    }
    const chest=joint('body',.5,.25);
    const skirt=parts.has('skirt');
    line(joint('head_base'),chest,joint(skirt?'skirt':'body',.5,.78));
    if (pet.hasFin) {
        const {forkX,forkY,tailEnd}=model.landmarks.costume;
        const fork=joint('whale_tail',forkX,forkY);
        line(joint('whale_tail',forkX-.13,tailEnd),fork,joint('whale_tail',forkX+.13,tailEnd));
    }
    for (const side of ['r','l']) {
        const arm=renderer.joints?.find(h=>h.side===(side==='r'?-1:1));
        if (arm) {
            line(chest,arm.shoulder,arm.elbow,arm.wrist);
            if (arm.error>1) run.issues.add(run.current.action+' · '+side+L(' 手腕超出臂长',' wrist out of reach'));
        } else {
            line(chest,joint('arm_'+side,.5,.12),joint('arm_'+side),joint('arm_'+side,.5,.88));
        }
        const foot=joint('leg_'+side,.5,.87);
        line(joint('leg_'+side,.5,.13),joint('leg_'+side),foot);
        if (run.index===0 && foot && pixel(foot).y<view.height*.78) run.issues.add(L('检查双脚落点','Check foot height'));
        joint('eye_'+side+'_iris');
    }
    joint('mouth_closed');
    joint('mouth_cavity');
    const {eyeLOpen,eyeROpen,mouthOpenY}=frame.params;
    if(Math.max(eyeLOpen,eyeROpen)<.14) run.closed=true;
    if(mouthOpenY>.45) run.spoke=true;
    if (run.index>2 && pet.special && !run.closed) run.issues.add(L('检查闭眼驱动','Check blink'));
    if (run.index>3 && pet.special && !run.spoke) run.issues.add(L('检查口型驱动','Check mouth'));
    run.frames++;
    if(clock<(run.refresh||0) && run.until-clock>.14) return;
    run.refresh=clock+.2;
    const fps=Math.round(run.frames/Math.max(.1,clock-run.start));
    const summary=[parts.size+L(' 个已加载部件',' loaded parts')+' · '+fps+' FPS',
        renderer.joints?L('肩、肘、腕 · 绑定点','Shoulder / elbow / wrist'):L('图层中心估算关节','Estimated joint positions'),
        ...run.issues];
    if(!run.issues.size) summary.push(L('已采样关节在画面内','Sampled joints in frame'));
    if(pet.special) summary.push(L('闭眼','Blink')+(run.closed?' ✓':' …')+'   '+L('张口','Mouth')+(run.spoke?' ✓':' …'));
    el('motionResult').textContent=summary.join('\n');
}
