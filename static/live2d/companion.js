import {inspectMotion} from './pet-check.js';
import {rigPoint,teaMotion,keyMotion} from './pet-performance.js';
// Runtime state only. No model calls, project writes or global mouse listeners.
const $ = id => document.getElementById(id);
const clamp = (v,lo,hi) => Math.max(lo,Math.min(v,hi));
const actions = {idle:'待机',wave:'挥手',jump:'跳跃',dance:'跳舞',sleep:'休息',think:'思考',work:'敲键盘',draw:'画画',
    write:'写作',film:'拍摄',music:'听音乐',celebrate:'庆祝',sad:'难过',attention:'提醒',pat:'摸头',stretch:'伸懒腰',
    run:'跑步',walk:'散步',land:'落地',drag:'拎起',search:'放大镜查找',tail:'回头摆尾',bubble:'鲸鱼泡泡',
    cheek:'托腮',piano:'弹琴',tea:'喝茶',phone:'看手机',raise:'举双手',heart:'比心',peace:'比耶',highfive:'击掌',
    guard:'握拳',thumb:'点赞',sit:'坐下',crouch:'蹲下',turn:'转头',look:'张望',blink:'眨眼',talk:'说话'};
const jobs = {thinking:'思考中',coding:'写代码',writing:'写作中',searching:'搜索中',image_generation:'生成图片',
    layer_decomposition:'拆分图层',video_generation:'生成视频',music_generation:'制作音乐',voice_generation:'生成配音',
    audio_generation:'制作音效',animation:'制作动画',approval_required:'等你确认',processing:'工作中'};
const everyday=['think','cheek','search','work','piano','tea','draw','write','film','phone','music'];
const interactive=['bubble','highfive','heart','peace','thumb','guard','pat','attention','celebrate','sad'];
const physical=['stretch','raise','sit','crouch','turn','look','walk','run','blink','talk','idle'];
const menu=[...everyday,...interactive,...physical];
const basic=['think','work','draw','write','film','music','celebrate','sad','attention','stretch','pat','idle'];
const durationFor=action=>({sleep:12,tea:4.8,dance:5,work:6,piano:7,draw:5,write:5,sit:7,phone:6,search:4.2,bubble:3.5}[action]||3);
const idleCycle=['look','stretch','cheek','tea','phone','sit','sleep'];
const ease=x=>clamp(x,0,1)**2*(3-2*clamp(x,0,1));
const strideSpeed = progress => ease(progress/.23)*ease((1-progress)/.21);
const sequence=['idle','turn','blink','talk','walk','run','land','wave','jump','crouch','sit','raise','think','cheek','search','work','piano','tea','draw','heart'];
function hasHandRig(rig) {
    const anchor=rig?.landmarks?.handRig;
    const roles=new Set(rig?.layers?.filter(l=>l.visible!==false || l.role.endsWith('_atlas')).map(l=>l.role));
    return anchor && [anchor.x,anchor.y,anchor.unit,anchor.shoulder,anchor.upper,anchor.lower].every(n=>Number.isFinite(n)&&n>0)
        && ['body','arm_l','arm_r','mouth_closed','hand_atlas','sleeve_atlas'].every(role=>roles.has(role));
}

const now = () => performance.now()/1000;

// Layered pets use the same mesh deformation, occlusion, eyelid masks and
// secondary motion as the presenter. Never reuse the presenter's framing.
const gestures={wave:'wave',jump:'bounce',celebrate:'bounce',think:'tilt',
    work:'petType',write:'petWrite',draw:'petDraw',film:'explain',music:'petMusic',dance:'petDance',
    sad:'tilt',attention:'present',pat:'nod',stretch:'petStretch',sleep:'petNap',drag:'tilt',land:'nod'};

class LayeredCompanion {
    constructor(stage,rig) {
        this.stage=stage;
        this.settings=rig.settings||{};
        this.articulated=hasHandRig(rig);
        const leg = rig.layers.find(part=>part.role==='leg_l');
        this.legRatio = leg?.bounds?.h / rig.height || 0;
        this.portrait=rig.landmarks?.headProjection;
        this.idleSmile=rig.landmarks?.idleSmile?.amount;
        this.aspect=rig.width/rig.height;
        this.ready=stage.load(rig);
        this.wrists=new Map();
        this.target={pose:'idle',expression:'neutral',time:0};
        this.x=this.y=this.turn=this.nod=0;
    }
    touchAction(x,y) {
        const {camera,canvas,model,renderer}=this.stage;
        if(!camera || !this.articulated || !Number.isFinite(x+y)) return null;
        const scale=.94*camera.zoom*Math.min(canvas.width/model.width,canvas.height/model.height);
        const mx=(x-(1+camera.panX)/2)*canvas.width/scale + model.width/2;
        const my=(y-(1-camera.panY)/2)*canvas.height/scale + model.height/2;
        const pin=renderer.loadedByRole.get('fin_pin');
        if(pin?.meta.visible) {
            const b=pin.bounds;
            const p=rigPoint(pin,b.x+b.w/2,b.y+b.h/2);
            if(Math.hypot(mx-p.x,my-p.y)<b.w*.79) return 'bubble';
        }
        const tail=renderer?.loadedByRole.get('whale_tail');
        const bind=model?.landmarks?.costume;
        if (!tail?.meta.visible || !bind) return null;
        // Sample the actual bent fork, even in a tall narrow native window.
        const b=tail.bounds;
        const fork=rigPoint(tail,b.x+b.w*bind.forkX,b.y+b.h*(.65*bind.forkY+.35*bind.tailEnd));
        return Math.hypot((mx-fork.x)/(b.w*.205),(my-fork.y)/(b.h*.235))<1?'tail':null;
    }
    render(t,control,capture) {
        const {action,expression,actionTime,facing,intensity}=control;
        const pose=gestures[action]||(action==='idle'?this.settings.pose:null)||'idle';
        const mood=action==='idle' && expression==='neutral'?this.settings.expression||expression:expression;
        const dt=this.time==null?0:clamp(t-this.time,0,.1);
        this.time=t;
        if (this.target.action!==action || this.target.expression!==mood) {
            this.previous=this.target;
            this.target={action,pose,expression:mood,time:t};
        }
        const glance=this.portrait && this.settings.sway!==false && action==='idle' && !control.gazeX && !control.gazeY;
        const lookX=facing || control.gazeX || (glance ? .47*Math.sin(t*.91)*Math.sin(t*.49)**4 : 0);
        const lookY=control.gazeY || (glance ? -.24*Math.sin(t*.91)**6 : 0);
        // Let the eyes find the target before the heavier head catches up.
        const focus=1-Math.exp(-dt*15), follow=1-Math.exp(-dt*5);
        this.x+=(lookX-this.x)*focus;
        this.y+=(lookY-this.y)*focus;
        this.turn+=(this.x-this.turn)*follow;
        this.nod+=(this.y-this.nod)*follow;
        const asleep=action==='sleep', stepping=action==='walk'||action==='run';
        const speed = control.speed ?? 1;
        if (!stepping) this.stepPhase=0;
        else this.stepPhase=control.stepPhase ?? ((this.stepPhase || 0)+dt*(action==='run'?12:7)*speed);
        const phase=this.stepPhase;
        const pulse=stepping?Math.sin(phase)*speed:0;
        const args={...this.settings,liveHair:true,pose,expression:mood,previousPose:this.previous?.pose,
            previousExpression:this.previous?.expression,poseMix:clamp((t-this.target.time)/.38,0,1),
            expressionMix:clamp((t-this.target.time)/.25,0,1),poseTime:actionTime,
            previousPoseTime:t-(this.previous?.time??t),intensity:intensity*(this.settings.intensity??1),
            gazeX:this.x,gazeY:this.y,angleX:21*this.turn,angleY:-15*this.nod,
            angleZ:2*pulse,
            panX:0,panY:0,zoom:1,fixedGestureFrame:true};
        if (this.portrait) {
            // Feet meet the native window's movement anchor in portrait outputs.
            const viewport=this.stage.canvas;
            const fit=Math.min(1,viewport.width/viewport.height/this.aspect);
            const room=Math.max(0,.84-.94*fit);
            args.panY-=room*(1-control.jump);
            args.angleZ+=2.6*this.turn;
            args.gazeX-=.36*this.turn;
            args.gazeY-=.35*this.nod;
        }
        if (this.idleSmile && !capture.face && capture.mouth==null) {
            if (action==='idle' && mood==='neutral') {
                const smile=Math.max(0,Math.cos(t*1.08-.65))**3;
                args.mouth=smile*this.idleSmile;
                args.mouthForm=.65+.24*smile;
            } else if (action==='wave' || action==='dance') {
                // Smile with open eyes after the initial delighted squint.
                const open=clamp((actionTime-.64)/.31,0,1);
                args.eyeLOpen=args.eyeROpen=1-args.poseMix*(1-open);
            }
        }
        if (stepping) {
            args.armL=pulse*.22;
            args.armR=-pulse*.22;
            args.stride={phase, facing:facing || 1, speed:(action==='run' ? 1 : .6)*speed};
        }
        if(this.articulated) {
            const mix=ease(args.poseMix);
            if(action==='bubble' && !capture.face) {
                const up=ease((actionTime-.86)/1.22);
                const focus=mix*(1-ease((actionTime-2.6)/.83));
                args.gazeX=focus*(-.87*up);
                args.gazeY=focus*(.78-1.4*up);
                args.angleX=-16*up*focus;
                args.angleY=focus*(-8+21*up);
                args.angleZ=focus*(2-9*up);
                args.blink=Math.sin(Math.PI*clamp((actionTime-2.42)/.32,0,1))**2;
                if(capture.mouth==null) args.mouth=focus*(.18+.43*up);
            }
            if(action==='tail') {
                const glance=ease(actionTime/.19)*(1-ease((actionTime-1.08)/.51));
                const turn=ease((actionTime-.08)/.33)*(1-ease((actionTime-1.17)/.57));
                const flick=Math.max(0,actionTime-.19);
                args.tailFlick=Math.sin(11*flick)*Math.exp(-1.65*flick)*ease((1.88-actionTime)/.32);
                if(!capture.face) {
                    args.angleX+=turn*(23-args.angleX);
                    args.angleY+=turn*(-10-args.angleY);
                    args.angleZ+=turn*6;
                    args.gazeX+=glance*(.83-args.gazeX);
                    args.gazeY+=glance*(.54-args.gazeY);
                    args.blink=Math.sin(Math.PI*clamp((actionTime-.83)/.24,0,1))**2;
                }
            }
            const drop=key=>({sit:1,sleep:1,crouch:.75}[key]||0);
            args.crouch=drop(this.previous?.action)*(1-mix)+drop(action)*mix;
            if(action==='land') {
                args.crouch+=.34*Math.sin(Math.PI*clamp(actionTime/.32,0,1));
                if(!capture.face) args.blink=Math.sin(Math.PI*clamp((actionTime-.13)/.2,0,1))**2;
            }
            if(action==='jump') args.crouch+=.28*(1-ease(actionTime/.16));
            if(action==='drag') args.stride={phase:actionTime*15,facing:1,speed:1.4};
            if(stepping) {
                args.angleX+=7*this.turn*speed;
                args.angleZ+=this.turn*(action==='run'?5:3)*speed;
                args.crouch+=.13*pulse*pulse+.19*speed*(1-speed);
            }
            const elapsed=t-this.target.time;
            const release=this.previous?.action!==action &&
                ['bubble','search','tea','work','piano','draw','write','phone','film'].includes(this.previous?.action);
            const outgoing=release ? elapsed<.17 :
                action==='idle' && this.previous?.action && this.previous.action!=='idle' && mix<1;
            const amount=release ? (outgoing ? 1-ease(elapsed/.17) : ease((elapsed-.17)/.28)) :
                outgoing ? 1-mix : mix;
            args.performanceRig={action:outgoing?this.previous.action:action,
                time:outgoing?t-this.previous.time:actionTime,amount,
                step:phase,jump:control.jump,wrists:this.wrists,dt};
            if(!capture.face) {
                if(action==='search') {
                    const scan=Math.sin(2.25*actionTime);
                    args.angleX=scan*8*mix;
                    args.angleY=-4*mix;
                    args.angleZ=4*mix*Math.cos(2.25*actionTime);
                    args.gazeX=.55*mix*Math.sin(2.25*actionTime+.28);
                    args.gazeY=.16*mix;
                }
                if(['tea','piano','work','draw','write','phone','film','heart','cheek','think'].includes(action)){
                    args.angleX*=1-.91*mix;
                    args.angleY*=1-.85*mix;
                    args.gazeX*=1-.9*mix;
                    args.gazeY=mix*(action==='think'?-.42:action==='cheek'?0:.36);
                    if(action==='work'||action==='piano') {
                        const piano=action==='piano';
                        const ahead=keyMotion(piano,actionTime+.16,1);
                        const rhythm=Math.sin(actionTime*(piano?6.44:5.72));
                        const glance=piano?0:ease((actionTime%3.3-2.77)/.17)*(1-ease((actionTime%3.3-3.07)/.22));
                        args.gazeX=mix*(ahead.x/180-.44);
                        args.gazeY=mix*(.49-.81*glance);
                        args.angleY=mix*(-6+1.2*rhythm+8*glance);
                        args.angleZ=mix*(piano?4*Math.sin(3*actionTime):1.8*rhythm);
                        args.angleX=mix*4*Math.sin(2*actionTime-.45);
                    }
                    if(action==='cheek'){
                        args.angleY-=mix*(5+1.1*Math.sin(actionTime*2.6));
                        args.angleZ+=4*mix*Math.sin(actionTime*1.94);
                        args.mouthForm=.86*mix;
                        args.blink=ease((actionTime-.68)/.22)*(1-ease((actionTime-1.35)/.32));
                    }
                    if(action==='think'){
                        args.gazeX=mix*(.53-.74*ease((actionTime-1.55)/.18));
                        args.angleY+=mix*(3+2*Math.sin(2.7*actionTime));
                    }
                    if(action==='tea') {
                        const m=teaMotion(actionTime);
                        args.gazeY=mix*(.51-.42*m.lift);
                        args.angleY=mix*(-6+6*m.lift+6*m.sip-2*m.settle);
                        args.angleZ=mix*(1.7*m.lift+3.7*m.smile);
                        args.blink=Math.max(m.eyes,.91*m.smile);
                        if(capture.mouth==null) args.mouth=.11*m.sip+.29*m.smile;
                        args.mouthForm=m.smile;
                    }
                    if(action==='heart') args.angleZ+=6*mix;
                }
                if(action==='wave'||action==='peace'||action==='highfive'){
                    const hello=ease((actionTime-.08)/.48)*(1-ease((actionTime-2.22)/.63));
                    args.angleZ-=hello*4.5;
                    args.angleX+=hello*5.4;
                    args.gazeX+=.54*Math.sin(Math.PI*ease(actionTime/.84));
                    if(action==='highfive') {
                        const hit=ease((actionTime-.48)/.14)*(1-ease((actionTime-.68)/.25));
                        args.angleY-=hit*6;
                        if(capture.eyeLOpen==null) args.blink=hit;
                        if(capture.mouth==null) args.mouth=.26*hit;
                    }
                    if(action==='peace' && capture.eyeLOpen==null) args.eyeLOpen=1-ease((actionTime-.45)/.18)*(1-ease((actionTime-1.14)/.29));
                }
                if(action==='pat') {
                    args.blink=mix;
                    args.angleZ+=6*Math.sin(actionTime*6);
                    args.angleY-=9*mix;
                }
                if(action==='blink') args.blink=Math.max(0,Math.sin(actionTime*5))**3;
                if(action==='talk' && capture.mouth==null) args.mouth=.2+.7*Math.sin(actionTime*9)**2;
                if(action==='look'||action==='turn') {
                    args.angleX=26*Math.sin(actionTime*2.2)*mix;
                    args.gazeX=.64*Math.sin(actionTime*2.2+.47);
                }
            }
        }
        if (asleep) args.blink=clamp(actionTime/.3,0,1);
        else if (this.previous?.action==='sleep' && args.poseMix<1) args.blink=1-args.poseMix;
        for (const k of ['face','eyeLOpen','eyeROpen','mouth','mouthForm','vowel','blink','angleX','angleY','angleZ']) {
            if (capture[k]!=null) args[k]=capture[k];
        }
        if (capture.face) args.autoBlink=false;
        return this.stage.render(t,args);
    }
    destroy() { this.stage.destroy(); }
}

export class Companion {
    constructor({overlay,L,request,report,id}) {
        Object.assign(this,{overlay,L,request,report,id});
        this.canvas=$('companion');
        this.area=$('workspace');
        this.pos={x:.5,y:.68};
        this.gaze={x:0,y:0};
        this.epoch=0;
        this.linked=localStorage.getItem('pet-link:'+id)==='on';
        this.native=window.petMotion;
        this.remove=this.native?.onEvent(e=>{
            if (!this.active) return;
            if (e.action==='leave') this.localGaze=null;
            if (['hover','leave','pick','cancel'].includes(e.action)) return;
            this.wake();
            const touched=e.action==='pat' && this.model?.touchAction?.(e.hitX,e.hitY);
            if(touched) {
                this.nativeAction=null;
                this.perform(touched,touched==='bubble'?3.5:1.9);
                return;
            }
            if(e.action==='perform') {
                if(menu.includes(e.name)||['wave','dance','sleep','jump'].includes(e.name)) this.perform(e.name,durationFor(e.name));
                return;
            }
            this.nativeAction={...e,until:now()+(e.action==='drag'?120:(e.durationMs||850)/1000)};
            if (e.action==='idle') this.nativeAction=null;
        });
        if (this.native) {
            this.area.addEventListener('pointermove',e=>{
                if (this.active && !e.buttons) this.trackPointer(e);
            });
            this.area.addEventListener('pointerleave',()=>{this.localGaze=null;});
        }
        this.wake();
        if (overlay) return;
        const groups=[interactive,everyday,physical];
        const tabs=document.createElement('div');
        tabs.className='pet-categories';
        $('petMenu').append(tabs);
        this.showCategory=index=>{
            this.category=index;
            tabs.hidden=!this.special;
            [...tabs.children].forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
            for (const b of $('petMenu').querySelectorAll('[data-act]'))
                b.hidden=!(this.special?groups[index]:basic).includes(b.dataset.act);
        };
        [L('互动','Play'),L('日常','Daily'),L('姿态','Poses')].forEach((label,i)=>{
            const tab=document.createElement('button');
            tab.textContent=label;
            tab.onclick=()=>this.showCategory(i);
            tabs.append(tab);
        });
        for (const key of menu) {
            const b=document.createElement('button');
            b.dataset.act=key;
            b.textContent=L(actions[key],key);
            b.hidden=!basic.includes(key);
            $('petMenu').append(b);
        }
        $('morePet').onclick=()=>this.menu($('petMenu').hidden);
        document.addEventListener('pointerdown',e=>{ if (!e.target.closest('#petActions')) this.menu(false); });
        document.addEventListener('keydown',e=>{if (e.key==='Escape') this.menu(false);});
        $('petActions').onclick=e=>{
            const action=e.target.closest('[data-act]')?.dataset.act;
            if (!action) return;
            this.menu(false);
            this.perform(action,durationFor(action));
        };
        $('linkWork').onclick=()=>{
            this.linked=!this.linked;
            localStorage.setItem('pet-link:'+id,this.linked?'on':'off');
            this.watch();
        };
        this.area.addEventListener('pointermove',e=>{if (this.active) this.trackPointer(e);});
        this.area.addEventListener('pointerleave',()=>{this.gaze={x:0,y:0};});
        this.area.addEventListener('pointerdown',e=>{
            if(!this.active || e.button!==0 || this.press) return;
            const rect=this.canvas.getBoundingClientRect();
            const x=(e.clientX-rect.left)/rect.width, y=(e.clientY-rect.top)/rect.height;
            const touched=e.target===this.canvas && this.model?.touchAction?.(x,y);
            const onPet=touched || (e.target===this.canvas && Math.abs(x-.5)<.38 && y>.04 && y<.96);
            this.wake();
            if(!onPet) {
                const r=this.area.getBoundingClientRect();
                this.move((e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height,e.shiftKey?'walk':'run');
                return;
            }
            this.path=null;
            $('petTarget').hidden=true;
            this.press={id:e.pointerId,x:e.clientX,y:e.clientY,origin:{...this.pos},hit:touched || (y<.52?'pat':x>.62?'highfive':'wave')};
            this.area.setPointerCapture(e.pointerId);
        });
        this.area.addEventListener('pointermove',e=>{
            const p=this.press;
            if(!p || p.id!==e.pointerId) return;
            const dx=e.clientX-p.x, dy=e.clientY-p.y;
            if(!p.drag && Math.hypot(dx,dy)>6) {
                p.drag=true;
                this.perform('drag',120);
            }
            if(p.drag) this.pos={x:clamp(p.origin.x+dx/this.area.clientWidth,0,1),y:clamp(p.origin.y+dy/this.area.clientHeight,0,1)};
        });
        const release=e=>{
            const p=this.press;
            if(!p || p.id!==e.pointerId) return;
            this.press=null;
            if(!this.active) return;
            const action=p.drag?'land':this.special?p.hit:'pat';
            this.perform(action,action==='land'?.42:action==='bubble'?3.5:1.9);
        };
        for(const type of ['pointerup','pointercancel','lostpointercapture']) this.area.addEventListener(type,release);
        $('checkMotion').onclick=()=>this.check(!this.checking);
    }
    check(start) {
        const button=$('checkMotion');
        const report=$('motionReport');
        this.checking=null;
        this.wake();
        $('petBones').hidden=true;
        button.setAttribute('aria-pressed',String(start));
        report.hidden=!start;
        button.querySelector('span').textContent=start?this.L('结束检查','End check'):this.L('动作检查','Motion check');
        if (!start) return;
        this.manual=this.path=null;
        $('petTarget').hidden=true;
        this.menu(false);
        this.checking={index:-1,until:0,issues:new Set(),start:now(),frames:0,
            list:this.special?[...sequence,'bubble',...(this.hasFin?['tail']:[])]:['idle','walk','run','wave','jump','think','work','draw','sleep']};
        $('motionTitle').textContent=this.L('正在读取关节','Loading joints');
        $('motionResult').textContent='';
        $('copyMotion').onclick=async()=>{
            const text=[$('name').textContent,this.id,$('motionTitle').textContent,$('motionResult').textContent].join('\n');
            try {
                await navigator.clipboard.writeText(text);
                $('copyMotion').textContent=this.L('已复制','Copied');
            } catch { $('copyMotion').textContent=this.L('复制失败，重试','Retry'); }
            setTimeout(()=>{$('copyMotion').textContent=this.L('复制给 Agent','Copy for Agent');},1400);
        };
    }
    checkStep(clock) {
        const run=this.checking;
        if(!this.model) return {action:'idle'};
        if(clock>=run.until) {
            run.index++;
            const action=run.list[run.index];
            run.until=action?clock+(['tea','bubble'].includes(action)?3.5:1.5):Infinity;
            $('motionTitle').textContent=action?
                this.L('动作检查','Motion check')+'  '+(run.index+1)+' / '+run.list.length+' · '+this.L(actions[action],action):
                this.L('检查结束','Check complete')+' · '+run.list.length;
            run.current={action:action||'idle',facing:['walk','run'].includes(action)?1:0};
        }
        return run.current;
    }
    wake() {
        this.quietSince=now();
        this.autonomy=null;
    }
    spontaneous(clock) {
        if (!this.special || this.checking || this.absent || clock-this.quietSince<22) return null;
        if (!this.autonomy) {
            this.idleIndex=((this.idleIndex??-1)+1)%idleCycle.length;
            const action=idleCycle[this.idleIndex];
            this.autonomy={action,until:clock+durationFor(action)};
        }
        if (clock>this.autonomy.until) this.wake();
        return this.autonomy;
    }
    presence(detected) {
        if(!this.active || !this.special || this.overlay) return;
        if(detected) {
            if(this.absent) this.perform('wave',2.6);
            this.missingSince=null;
            this.absent=false;
        } else {
            this.missingSince??=now();
            this.absent=now()-this.missingSince>4;
        }
    }
    trackPointer(event) {
        this.wake();
        const r=this.canvas.getBoundingClientRect();
        const x=clamp((event.clientX-r.left)/r.width*2-1,-1,1);
        const y=clamp((event.clientY-r.top)/r.height*2-1,-1,1);
        if (this.native) this.localGaze={x,y};
        else this.gaze={x,y};
    }
    menu(open) {
        $('morePet').setAttribute('aria-expanded',open);
        $('petMenu').hidden=!open;
    }
    perform(action,duration=2) {
        this.wake();
        if(this.checking) this.check(false);
        this.manual={action,until:now()+duration,seq:Date.now(),duration};
    }
    greet() {
        const x=this.pos.x>.55?.4:.6;
        this.move(x,.91,'run');
        if(this.path) this.path.arrival='highfive';
    }
    move(x,y,movement) {
        if (this.overlay) return;
        this.wake();
        if(this.checking) this.check(false);
        this.manual=null;
        const a=this.area, c=this.canvas;
        const px=c.clientWidth*.49/a.clientWidth, py=c.clientHeight/a.clientHeight;
        const to={x:clamp(x,px,1-px),y:clamp(y,.92*py,1-.08*py)};
        const from={x:clamp(this.pos.x,px,1-px),y:clamp(this.pos.y,.92*py,1-.08*py)};
        const distance=Math.hypot((to.x-from.x)*a.clientWidth,(to.y-from.y)*a.clientHeight);
        const walking=movement==='walk';
        const leg=this.model?.legRatio*.94*Math.min(c.clientHeight,c.clientWidth/(this.aspect||1));
        const span=leg*.64*(walking?.6:1);
        const steps=span>0 ? distance/span : 0;
        const seconds=steps ? steps/(walking?2.5:4.4) : distance/(walking?220:480);
        this.path={from,to,start:now(),duration:clamp(seconds,.32,4),movement,steps,
            initialPhase:this.model?.stepPhase || 0};
        Object.assign($('petTarget').style,{left:to.x*100+'%',top:to.y*100+'%'});
        $('petTarget').hidden=false;
    }
    resize() {
        if (!this.active) return;
        const c=this.canvas, a=this.area, scale=Math.min(devicePixelRatio||1,2);
        const aspect=this.aspect || .75;
        const h=this.overlay ? a.clientHeight : this.layered
            ? Math.min(a.clientHeight*.93, a.clientWidth*.95/aspect)
            : Math.min(a.clientHeight*.66,a.clientWidth*.95,570);
        const w=this.overlay?a.clientWidth:h*aspect;
        if (!this.overlay) Object.assign(c.style,{width:w+'px',height:h+'px'});
        if (this.ground) this.ground.style.width=(w*.51)+'px';
        const width=Math.max(1,Math.round(w*scale)),height=Math.max(1,Math.round(h*scale));
        if (c.width!==width) c.width=width;
        if (c.height!==height) c.height=height;
    }
    async configure(config,poster=false) {
        const key=poster?'poster':config?JSON.stringify(config):'';
        if (key===this.key) return;
        this.key=key;
        this.active=!!config;
        this.special=!!hasHandRig(config?.rig);
        this.hasFin=this.special && Number.isFinite(config.rig.landmarks?.costume?.forkX) &&
            config.rig.layers.some(p=>p.role==='whale_tail' && p.visible!==false);
        this.press=null;
        this.playing=null;
        this.absent=false;
        this.missingSince=null;
        this.wake();
        if (!this.overlay) {
            this.check(false);
            $('checkMotion').hidden=!config?.rig;
            this.showCategory(this.category??0);
        }
        // A canvas cannot change WebGL/2D context type or initial GL attributes.
        if (config && this.layered!==undefined && this.layered!==!!config.rig) {
            const fresh=this.canvas.cloneNode(false);
            this.canvas.replaceWith(fresh);
            this.canvas=fresh;
        }
        if (config && this.layered!==!!config.rig) {
            this.layered=!!config.rig;
            this.pos={x:.5,y:this.layered ? .9 : .68};
        }
        this.aspect=config?.rig ? clamp(config.rig.width/config.rig.height,.55,1.45) : .75;
        if (!this.overlay) {
            this.ground=$('petGround');
            this.ground.hidden=!config?.rig?.landmarks?.ground;
        }
        this.poster=poster;
        this.localGaze=null;
        this.canvas.style.translate='';
        const token=++this.epoch;
        this.pending?.destroy();
        this.pending=null;
        this.model?.destroy();
        this.model=null;
        this.manual=this.path=this.nativeAction=this.job=null;
        this.lastAction='';
        this.canvas.hidden=!config;
        $('petTarget').hidden=true;
        this.native?.setEnabled(false);
        this.menu(false);
        this.watch();
        if (!config) return;
        this.resize();
        try {
            const engine=config.rig?await import('./stage.js'):await import('./pet3d.js');
            if(token!==this.epoch) return;
            const model=config.rig?new LayeredCompanion(new engine.Live2DStage(this.canvas),config.rig):
                new engine.Pet3D(this.canvas,config);
            this.pending=model;
            try { await model.ready; }
            catch (err) { model.destroy();throw err; }
            finally { if (this.pending===model) this.pending=null; }
            if(token!==this.epoch) return;
            this.model=model;
            this.native?.setEnabled(true,this.special,model.legRatio*.94/model.aspect || 0);
        } catch(e) {
            if(token!==this.epoch) return;
            this.key=null;
            this.model?.destroy();
            this.model=null;
            this.active=false;
            this.watch();
            this.report(e);
        }
    }
    watch() {
        clearTimeout(this.timer);
        this.watcher?.abort();
        this.job=null;
        this.offline=false;
        $('linkWork').setAttribute('aria-pressed',this.linked);
        $('linkWork').title=this.L('只读取工作台和已接入 Agent 的任务状态，不调用模型','Read local task state only. No model calls.');
        $('desktopWork').hidden=true;
        if ((!this.active && !this.poster) || !this.linked) return;
        const watcher=this.watcher=new AbortController();
        const read=async()=>{
            try {
                const data=await this.request('/activity','GET',watcher.signal);
                if (watcher.signal.aborted) return;
                this.offline=false;
                if (this.active && data.action==='move_to' && data.sequence!==this.lastMove) {
                    this.lastMove=data.sequence;
                    if (this.native) this.native.moveTo(data.x,data.y,data.movement);
                    else this.move(data.x,data.y,data.movement);
                }
                this.job=data;
            } catch {
                if (watcher.signal.aborted) return;
                this.offline=true;
                this.job=null;
            }
            this.timer=setTimeout(read,this.offline?4000:700);
        };
        read();
    }
    sample() {
        return {linked:this.linked,gaze:this.gaze,manual:this.manual?.until>now()?this.manual:null,
            absent:this.absent?now()-this.missingSince:0,
            playing:this.playing||null};
    }
    render(t,v,remote) {
        if (!this.active && !this.poster) return;
        const clock=now();
        if (remote && remote.linked!==this.linked) { this.linked=remote.linked; this.watch(); }
        if (this.poster || this.native) {
            const {state,activity,source,active_count}=this.job||{};
            const states={completed:['完成了','Complete'],failed:['任务失败','Task failed'],waiting:['等你确认','Waiting for you'],
                cancelled:['已取消','Cancelled']};
            let label=states[state]?this.L(...states[state]):this.L(jobs[activity]||'工作中',activity?.replaceAll('_',' ')||'Working');
            if (active_count>1) label+=' × '+active_count;
            const show=this.linked && state && state!=='idle' && source!=='manual';
            const tag=$('desktopWork');
            tag.hidden=!this.native || !show;
            if(!tag.hidden && tag.textContent!==label) tag.textContent=label;
            if(this.poster && !this.overlay){
                const text=this.offline?this.L('联动断开','Disconnected'):show?label:this.linked?this.L('已联动 · 待机','Linked · Idle'):this.L('静态立绘','Still artwork');
                if ($('activityLabel').textContent!==text) $('activityLabel').textContent=text;
            }
            if (this.poster) return;
        }
        if (remote?.manual && remote.manual.seq!==this.lastSeq) {
            this.lastSeq=remote.manual.seq;
            this.perform(remote.manual.action,remote.manual.duration);
        }
        let motion=this.nativeAction?.until>clock?this.nativeAction:null;
        if (motion?.durationMs && ['run','walk'].includes(motion.action)) {
            const progress=1-(motion.until-clock)*1000/motion.durationMs;
            motion={...motion,speed:strideSpeed(progress)};
            if (motion.steps) motion.stepPhase=Math.PI*motion.steps*ease(progress);
        }
        if (this.path) {
            const {start,duration,to,from,movement,steps,initialPhase}=this.path;
            const p=clamp((clock-start)/duration,0,1);
            const u=p*p*(3-2*p);
            this.pos={x:from.x+(to.x-from.x)*u,y:from.y+(to.y-from.y)*u};
            motion={action:movement,facing:Math.sign(to.x-from.x),speed:strideSpeed(p)};
            if (steps) motion.stepPhase=initialPhase+Math.PI*steps*u;
            if (p>=1) {
                const arrival=this.path.arrival;
                this.path=null;
                $('petTarget').hidden=true;
                this.perform(arrival||'land',arrival?2.2:.38);
            }
        }
        if(!this.overlay){
            const xMargin=this.canvas.clientWidth*.49/Math.max(1,this.area.clientWidth);
            const yMargin=this.canvas.clientHeight/Math.max(1,this.area.clientHeight);
            this.canvas.style.left=clamp(this.pos.x,xMargin,1-xMargin)*100+'%';
            this.canvas.style.top=clamp(this.pos.y,yMargin*.92,1-yMargin*.08)*100+'%';
            if (!this.ground.hidden) {
                this.ground.style.left=this.canvas.style.left;
                this.ground.style.top=this.canvas.style.top;
            }
        }
        let job=this.job;
        if(this.special && job?.source!=='manual' && job?.activity==='searching' && job.state==='working')
            job={...job,action:'search'};
        if(this.special && job?.source!=='manual' && job?.activity==='music_generation' && job.state==='working')
            job={...job,action:'piano'};
        if(this.special && job?.state==='waiting' && job.activity!=='approval_required')
            job={...job,action:'tea',expression:'neutral'};
        const absent=remote?.absent??(this.absent?clock-this.missingSince:0);
        const present=absent ? {action:absent>12?'sleep':'look'}:null;
        const activeJob=job?.state==='idle'?null:job;
        const remotelyActive=remote?.playing && remote.playing.action!=='idle'?remote.playing:null;
        const choice=this.checking?this.checkStep(clock):motion || (this.manual?.until>clock?this.manual:activeJob) || remotelyActive ||
            present || (v.face || v.mouth!=null ? null : this.spontaneous(clock));
        let action=choice?.action || 'idle';
        if (action==='tail' && !this.hasFin) action='pat';
        if (action==='bubble' && !this.special) action='celebrate';
        if (action==='move_to') action='idle';
        if(!this.special) action=({search:'think',cheek:'think',tea:'think',piano:'work',phone:'write',heart:'celebrate',
            peace:'wave',highfive:'wave',thumb:'celebrate',guard:'attention',raise:'stretch',turn:'think',
            sit:'sleep',crouch:'land',look:'think',blink:'idle',talk:'attention'})[action]||action;
        const seq=choice?.seq??choice?.sequence;
        if (action!==this.lastAction || (seq && seq!==this.prevSeq)){
            this.lastAction=action;
            if (!this.overlay) for(const button of $('petActions').querySelectorAll('[data-act]'))
                button.setAttribute('aria-pressed',String(button.dataset.act===action));
            this.prevSeq=seq;
            this.started=clock;
        }
        if (!this.overlay) {
            const busy=choice===job && job?.state==='working';
            const label=busy && jobs[this.job.activity]?this.L(jobs[this.job.activity],this.job.activity.replaceAll('_',' ')):this.L(actions[action],action);
            const link=this.offline?this.L('联动断开','Disconnected'):this.linked?this.L('已联动','Linked'):this.L('独立模式','Solo');
            const count=busy && this.job.active_count>1?' × '+this.job.active_count:'';
            const text=link+' · '+label+count;
            if ($('activityLabel').textContent!==text) $('activityLabel').textContent=text;
        }
        const expression=(choice?.source==='manual' && choice.expression==='neutral'?null:choice?.expression)||(['wave','jump','dance','celebrate','pat'].includes(action)?'happy':
            action==='sleep'?'sleepy':action==='sad'?'sad':action==='attention'?'surprised':'neutral');
        const face=expression==='shy_puff'?'sad':expression==='smirk'?'wink':expression;
        const gaze=this.localGaze??remote?.gaze??this.gaze;
        const actionTime=clock-this.started;
        if (!this.overlay) this.playing=this.checking?null:{action,expression,facing:choice?.facing||0,speed:choice?.speed,stepPhase:choice?.stepPhase};
        const hop=action==='jump' || action==='celebrate';
        const phase=clamp((actionTime-.15)/.65,0,1);
        const jump=hop?4*phase*(1-phase):0;
        if (!this.overlay && this.layered) {
            this.canvas.style.translate=jump ? '0 '+(-6*jump)+'%' : '';
            this.ground.style.setProperty('--lift',String(jump));
        }
        const frame=this.model?.render(t,{action,actionTime,jump,expression:this.layered?expression:face,intensity:choice?.intensity??1,
            facing:choice?.facing||0,speed:choice?.speed,stepPhase:choice?.stepPhase,gazeX:v.gazeX??gaze.x,gazeY:v.gazeY??gaze.y,
            yaw:v.angleX==null?undefined:v.angleX*Math.PI/180,mouth:v.mouth,blink:v.eyeLOpen==null?v.blink:1-(v.eyeLOpen+v.eyeROpen)/2},v);
        if(this.checking && frame) inspectMotion(this,this.checking,frame,clock);
        return frame;
    }
    destroy() {
        this.configure(null);
        this.remove?.();
    }
}
