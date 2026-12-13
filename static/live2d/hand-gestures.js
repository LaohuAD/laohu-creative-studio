// Hand landmarks stay on the device. Only pose controls and gesture names
// are shared with companion windows.
const clamp=x=>Math.max(0,Math.min(1,x));
const distance=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y);
function fingers(points) {
    const length=Math.max(.001,distance(points[0],points[9]));
    return [8,12,16,20].map(i=>clamp((distance(points[i],points[0])-distance(points[i-2],points[0]))/length*2.8));
}
export function classify(points) {
    if (!points || points.length!==21) return '';
    const [index,middle,ring,little]=fingers(points).map(v=>v>.42);
    if(index && middle && ring && little) return 'wave';
    if(index && middle && !ring && !little) return 'peace';
    if(index && !middle && !ring && !little) return 'attention';
    if(!index && !middle && !ring && !little) {
        if(points[4].y<points[3].y && distance(points[4],points[5])>.62*distance(points[0],points[9])) return 'thumb';
        return 'guard';
    }
    return '';
}

export function readHands(hands,mirror,labels=[],knownSides=new Map()) {
    const controls={};
    const preferred=hands.map((points,i)=>{
        const label=labels[i]?.[0];
        return label?.score>.65 ? knownSides.get(label.categoryName) : undefined;
    });
    if(hands.length===2 && (!preferred[0] || !preferred[1] || preferred[0]===preferred[1])) {
        const opposite=side=>side==='L'?'R':'L';
        if(preferred[0]) preferred[1]=opposite(preferred[0]);
        else if(preferred[1]) preferred[0]=opposite(preferred[1]);
        else {
            preferred[0]=((hands[0][0].x>hands[1][0].x)!==mirror)?'L':'R';
            preferred[1]=opposite(preferred[0]);
        }
    }
    for(const [i,points] of hands.entries()) {
        if(points.length!==21) continue;
        const wrist=points[0],center=points[9];
        const side=preferred[i] || (((wrist.x>.5)!==mirror)?'L':'R');
        const label=labels[i]?.[0];
        if(label?.score>.65) knownSides.set(label.categoryName,side);
        const spread=distance(points[5],points[17]);
        const kind=classify(points);
        const direction=kind==='thumb'?points[4]:kind==='attention'?points[8]:center;
        const base=kind==='thumb'?points[2]:wrist;
        const tilt=Math.atan2(direction.x-base.x,base.y-direction.y)*(mirror?-1:1);
        const lift=clamp((.94-wrist.y)/.5);
        const width=Math.max(.025,spread);
        const fan=clamp((distance(points[8],points[20])/width-.78)/1.45);
        const thumb=clamp((distance(points[4],points[5])/width-.38)/.85);
        // The open/closed classifier saturates on an extended finger. Use
        // the bend at each PIP joint for continuous motion within the pose.
        const bends=[6,10,14,18].map(i=>{
            const [a,b,c]=[points[i-1],points[i],points[i+2]];
            const u=[b.x-a.x,b.y-a.y,(b.z??0)-(a.z??0)];
            const v=[c.x-b.x,c.y-b.y,(c.z??0)-(b.z??0)];
            const length=Math.hypot(...u)*Math.hypot(...v);
            if(length<1e-6) return 0;
            const angle=Math.acos(signed((u[0]*v[0]+u[1]*v[1]+u[2]*v[2])/length));
            return clamp((angle-.07)/1.32);
        });
        controls[side]={arm:lift*.47,elbow:lift*.96,wrist:Math.sin(tilt)*(side==='L'?-1:1),
            point:{x:mirror?1-wrist.x:wrist.x,y:wrist.y,centerY:center.y},direction:Math.max(-1.45,Math.min(1.45,tilt)),
            fan,thumb,bends,size:.92+.165*clamp((spread-.09)/.17),kind};
    }
    return controls;
}

export function recognize(hands,history,time) {
    if(!hands.length) return '';
    const [a,b]=hands;
    const span=distance(a[0],a[9]);
    if(span<.02) return '';
    if(b && distance(a[8],b[8])<span*.84 && distance(a[4],b[4])<span*.9 &&
        distance(a[0],b[0])>span && (a[4].y+b[4].y-a[8].y-b[8].y)>span*.54) return 'heart';
    const pose=classify(a);
    if(pose!=='wave') return pose;
    const path=history.filter(p=>p.time>time-740 && p.open);
    if(path.length<3) return '';
    const horizontal=path.map(p=>p.x);
    if(Math.max(...horizontal)-Math.min(...horizontal)>span*.88) return 'wave';
    if(a[9].y-path[0].y>span*.65) return 'pat';
    if(time-path[0].time>470) return 'highfive';
    return '';
}

const signed=(x,limit=1)=>Math.max(-limit,Math.min(limit,x));
const visible=point=>point && (point.visibility??1)>.52 && point.x>-.06 && point.x<1.06 && point.y>-.08 && point.y<1.1;
const displayX=(point,mirror)=>mirror?1-point.x:point.x;

// Normalize against shoulder width, independent of camera distance. Keep
// partial upper-body shots usable even with both elbows below the frame.
export function upperBody(pose,mirror,aspect=4/3,hands=[]) {
    if(!visible(pose?.[11]) || !visible(pose[12])) return null;
    const [a,b]=displayX(pose[11],mirror)<displayX(pose[12],mirror)?[11,12]:[12,11];
    const width=Math.abs(pose[a].x-pose[b].x);
    if(width<.07) return null;
    // A close-up hand can be mistaken for an entire person. Reject a
    // skeleton smaller than the detected palm rather than driving both arms.
    if(hands.some(pts=>Math.hypot(pts[0].x-pts[9].x,(pts[0].y-pts[9].y)/aspect)>width*.88)) return null;
    const slope=(pose[b].y-pose[a].y)/(width*aspect);
    const result={width,aspect,lean:signed(Math.atan(slope)*180/Math.PI,12)};
    for(const i of [a,b]){
        const shoulder=pose[i],elbow=pose[i+2],wrist=pose[i+4];
        const side=i===a?'R':'L',dir=i===a?-1:1;
        const out=p=>dir*(displayX(p,mirror)-displayX(shoulder,mirror))/width;
        const down=p=>(p.y-shoulder.y)/(width*aspect);
        const arm={x:displayX(shoulder,mirror),y:shoulder.y};
        if(visible(elbow)) {
            arm.swing=Math.max(-.16,Math.min(1.15,Math.atan2(out(elbow),down(elbow))-.08));
            if(visible(wrist)) arm.wrist={x:displayX(wrist,mirror),y:wrist.y};
        }
        result[side]=arm;
    }
    return result;
}

export function solveArms(hands,mirror,labels,knownSides,body) {
    const targets=readHands(hands,mirror,labels,knownSides);
    // When one wrist crosses centre, associate it with the visible forearm.
    if(hands.length===1 && body) {
        const [side]=Object.keys(targets);
        if(side){
            const other=side==='L'?'R':'L',point=targets[side].point;
            const dist=k=>body[k].wrist ? distance(body[k].wrist,point) : Infinity;
            if(dist(other)<.13 && dist(other)+.045<dist(side)) {
                targets[other]=targets[side]; delete targets[side];
            }
        }
    }
    for(const side of ['L','R']) {
        const upper=body?.[side],hand=targets[side],dir=side==='L'?1:-1;
        const point=hand?.point ?? upper?.wrist;
        if(!point) {
            if(upper?.swing>.2) targets[side]={arm:upper.swing,elbow:0,wrist:0,swing:upper.swing,
                down:1.85,out:.3+upper.swing,size:1,kind:'',weight:1,visible:false};
            continue;
        }
        const out=upper ? dir*(point.x-upper.x)/body.width : dir*(point.x-.5)*1.55+.04;
        const down=upper ? (point.y-upper.y)/(body.width*body.aspect) : (point.centerY-.53)*2.25;
        const lift=clamp((1.62-down)/1.92);
        if(!hand && lift<.12 && upper.swing<.18) continue;
        const swing=upper?.swing ?? clamp(.12+out*.36+.19*lift);
        targets[side]={arm:swing,elbow:.94*lift,wrist:hand?.wrist??0,kind:hand?.kind??'',
            fan:hand?.fan??.48,thumb:hand?.thumb??.46,bends:hand?.bends,
            direction:hand?.direction??dir*.19,size:hand?.size??1,swing,down:Math.max(-1,Math.min(2,down)),
            out:signed(out,1.35),weight:1,visible:!!hand};
    }
    return targets;
}

// Filter on the display clock. Brief occlusion holds the previous hand,
// then fades its influence rather than snapping the sleeve to rest.
export function handFilter() {
    const smooth={},seen={},pending={};
    let last;
    return (targets,time)=>{
        const dt=Math.max(0,Math.min(80,time-(last??time-32)));
        last=time;
        for(const side of ['L','R']){
            const target=targets[side],old=smooth[side];
            if(target) seen[side]=time;
            if(!old && !target) continue;
            if(!target && time-seen[side]<105) continue;
            const next={...(target || old)};
            if(old?.visible && target && !target.visible && old.kind) {
                // A pose-only wrist has no evidence of a new finger shape.
                next.kind=old.kind;
            }
            const gain=1-Math.exp(-dt/(target?83:95));
            const values=target?.bends??old?.bends;
            if(values) next.bends=values.map((v,i)=>{const a=old?.bends?.[i]??v;return a+(v-a)*gain;});
            for(const k of ['arm','elbow','wrist','size','swing','out','down','weight','direction','fan','thumb']){
                const neutral=k==='size'?1:0;
                const a=old?.[k]??target?.[k]??neutral;
                const b=target?.[k]??(k==='weight'||k==='arm'||k==='elbow'||k==='wrist'?neutral:a);
                const start=!old && ['weight','arm','elbow','wrist'].includes(k)?0:a;
                const delta=b-start;
                const rate=k==='direction'?9:k==='out'||k==='down'?5:Infinity;
                next[k]=start+signed(gain*delta,rate===Infinity?Infinity:dt*rate/1000);
            }
            if(!target) next.visible=false;
            if(target && old && target.kind!==old.kind) {
                if(pending[side]?.kind!==target.kind) pending[side]={kind:target.kind,time};
                if(time-pending[side].time<(target.kind?83:180)) next.kind=old.kind;
            } else delete pending[side];
            if(!target && next.weight<.025) delete smooth[side];
            else smooth[side]=next;
        }
        return smooth;
    };
}

function trace(ctx,points,mirror,segments,color) {
    // HandLandmarker leaves visibility at 0 for every joint.
    const available=p=>points.length===21 ? !!p : visible(p);
    const x=p=>displayX(p,mirror)*ctx.canvas.width, y=p=>p.y*ctx.canvas.height;
    ctx.lineWidth=3;ctx.lineJoin='round';ctx.strokeStyle=color;
    for(const chain of segments) {
        ctx.beginPath();
        let pen=false;
        for(const index of chain){
            const p=points[index];
            if(!available(p)) {pen=false;continue;}
            if(pen) ctx.lineTo(x(p),y(p)); else ctx.moveTo(x(p),y(p));
            pen=true;
        }
        ctx.stroke();
    }
    ctx.fillStyle='#fff';
    for(const i of new Set(segments.flat())) {
        const p=points[i];
        if(!available(p)) continue;
        ctx.beginPath();ctx.arc(x(p),y(p),3.5,0,Math.PI*2);ctx.fill();
    }
}

export async function createGestures(onGesture) {
    const {HandLandmarker,PoseLandmarker,FilesetResolver}=await import('/static/vendor/avatar/vision_bundle.mjs');
    const files=await FilesetResolver.forVisionTasks('/static/vendor/avatar/wasm');
    const tracker=await HandLandmarker.createFromOptions(files,{
        baseOptions:{modelAssetPath:'/static/vendor/avatar/hand_landmarker.task',delegate:'CPU'},
        runningMode:'VIDEO',numHands:2,minHandDetectionConfidence:.55,minTrackingConfidence:.5
    });
    // Google MediaPipe Pose Landmarker Lite, float16 revision 1. Inference
    // and landmark drawing use the local stream only.
    let skeleton;
    try {
        skeleton=await PoseLandmarker.createFromOptions(files,{
            baseOptions:{modelAssetPath:'/static/vendor/avatar/pose_landmarker_lite.task',delegate:'CPU'},
            runningMode:'VIDEO',numPoses:1,outputSegmentationMasks:false
        });
    } catch { /* Hand-only tracking still works if pose inference is unavailable. */ }
    let last=-Infinity,bodyTime=-Infinity,lastSeen=-Infinity,prior='',count=0,fired='',cooldown=0;
    let raw=[],pose=[],labels=[],body,targets={},filter=handFilter(),lastMirror,lean=0;
    const history=[],knownSides=new Map();
    // Keep the landmark overlay registered to the exact frame used for
    // hand inference. Never include this local image in output controls.
    const frame=document.createElement('canvas');
    const capture=frame.getContext('2d',{alpha:false});
    return {
        close(){tracker.close();skeleton?.close();frame.width=frame.height=0;},
        get body(){return body;},
        get lean(){return lean;},
        get hasPose(){return !!skeleton;},
        draw(canvas,mirror,privacy=true){
            const ctx=canvas.getContext('2d');
            ctx.save();
            if(body) trace(ctx,pose,mirror,[[15,13,11,12,14,16]],'#4ee6cc');
            for(const pts of raw) trace(ctx,pts,mirror,[[0,1,2,3,4],[0,5,6,7,8],[5,9,10,11,12],[9,13,14,15,16],[13,17,18,19,20],[17,0]],'#ffba55');
            if(!privacy && raw.length && frame.width) {
                ctx.globalCompositeOperation='destination-over';
                if(mirror) {ctx.translate(canvas.width,0);ctx.scale(-1,1);}
                ctx.drawImage(frame,0,0,canvas.width,canvas.height);
            }
            ctx.restore();
        },
        step(video,time,mirror){
            if(video.readyState<2) return filter({},time);
            if(lastMirror!==mirror){
                knownSides.clear();history.length=0;filter=handFilter();lastMirror=mirror;
                last=bodyTime=-Infinity;raw=[];labels=[];pose=[];body=null;lean=0;
            }
            // Alternate CPU inference so the two models never run on one frame.
            if(time-last>=54 && (!skeleton || time-bodyTime<175 || last===-Infinity)) {
                if(frame.width!==video.videoWidth || frame.height!==video.videoHeight) {
                    frame.width=video.videoWidth;
                    frame.height=video.videoHeight;
                }
                capture.drawImage(video,0,0);
                const result=tracker.detectForVideo(frame,time);
                last=time;
                raw=result.landmarks||[];labels=result.handedness||[];
                if(body && raw.length) body=upperBody(pose,mirror,video.videoWidth/video.videoHeight || 4/3,raw);
                if(time-lastSeen>420) knownSides.clear();
                if(raw.length) {
                    lastSeen=time;
                    history.push({...raw[0][9],open:classify(raw[0])==='wave',time});
                }
                else history.length=0;
                while(history.length && history[0].time<time-760) history.shift();
                const next=recognize(raw,history,time);
                count=next===prior?count+1:1;
                prior=next;
                if(count>=2){
                    if(!next) fired='';
                    else if(next!==fired && time>cooldown){
                        fired=next;cooldown=time+1250;onGesture(next);
                    }
                }
            } else if(skeleton && time-bodyTime>=120) {
                bodyTime=time;
                try {pose=skeleton.detectForVideo(video,time).landmarks[0]||[];}
                catch {skeleton.close();skeleton=null;pose=[];}
                body=upperBody(pose,mirror,video.videoWidth/video.videoHeight || 4/3,raw);
                lean+=.52*((body?.lean??0)-lean);
            } else return filter(targets,time);
            targets=solveArms(raw,mirror,labels,knownSides,body);
            return filter(targets,time);
        }
    };
}
