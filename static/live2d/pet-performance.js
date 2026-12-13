import {gradient,shape,oval,keyboard,tea,pen,sketch,camera,phone,effects,penTip,magnifier,tideBubble} from './pet-props.js';

const clamp = x=>Math.min(1,Math.max(0,x));
const smooth = x=>clamp(x)**2*(3-2*clamp(x));
const mix = (a,b,t)=>a+(b-a)*t;
const point = (x,y)=>({x,y});
const blend = (a,b,f)=>point(mix(a.x,b.x,f),mix(a.y,b.y,f));
const pi=Math.PI;
const rest = side=>({x:side*91,y:91,angle:side*.48,kind:'soft',size:.93});
const target = (x,y,angle,kind='soft',size=1)=>({x,y,angle,kind,size});

// A two-link arm is solved from the target back to the shoulder. The elbow
// stays outside the torso. Foreshortening absorbs the unused length in depth.
function solve(shoulder,goal,side,upper,lower) {
    const dx=goal.x-shoulder.x, dy=goal.y-shoulder.y;
    const length=Math.max(.01,Math.hypot(dx,dy));
    const distance=Math.min(upper+lower,length);
    const fore=Math.min(lower,distance*.54);
    const along=distance-fore;
    const bend=Math.min(Math.sqrt(Math.max(0,upper**2-along**2)),Math.sqrt(Math.max(0,lower**2-fore**2)),78);
    // The elbow hangs below a lifted hand, then moves out as it comes down.
    // This prevents two compressed sleeve segments stacking at the cheek.
    const lift=smooth((.82*upper-dy)/(1.1*upper));
    const elbow=point(shoulder.x+dx*along/length+side*bend*(.43+.14*(1-lift)),
        shoulder.y+dy*along/length+bend*(.23+.71*lift));
    const wrist=blend(shoulder,goal,distance/length);
    // Project the elbow back inside both bone lengths after choosing the pole.
    const limit=(p,anchor,max)=>{
        const d=Math.hypot(p.x-anchor.x,p.y-anchor.y);
        if(d>max) Object.assign(p,blend(anchor,p,max/d));
    };
    for(let i=0;i<4;i++) {limit(elbow,shoulder,upper);limit(elbow,wrist,lower);}
    return {shoulder,elbow,wrist,error:Math.max(0,length-distance)};
}

// Pivots are measured at the cuff seam, not at the centre of a sprite.
// The fingers extend toward -Y. Pose angles are measured from the hanging arm.
const handCells={
    soft:[0,181,305],open:[1,182,305],point:[2,181,305],peace:[3,181,305],
    fist:[4,182,294],thumb:[5,182,294],keys:[6,181,294],pinch:[7,170,294],
    cheek:[8,185,290],hold:[9,182,290],offer:[10,182,291],tap:[11,189,290],
};

function palm(c,atlas,hand) {
    const {wrist,angle,size,side,kind}=hand;
    const [index,x,y]=handCells[kind]||handCells.soft;
    const cell=atlas.width/4;
    c.save();
    c.translate(wrist.x,wrist.y);
    c.rotate(angle+pi);
    const scale=.31*size*362/cell;
    c.scale((kind==='open'?-side:side)*scale,scale);
    c.drawImage(atlas,index%4*cell,Math.floor(index/4)*cell,cell,cell,-x,-y,cell,cell);
    c.restore();
}

// The upper sleeve seats under the shoulder seam. The wider gathered sleeve
// covers the rotating elbow and ends underneath the wristband.
function sleeve(c,{shoulder,elbow,wrist,side},source) {
    const segment=(a,b,srcY,srcHeight,width,cap,overlap)=>{
        const dx=b.x-a.x,dy=b.y-a.y;
        const length=Math.max(1,Math.hypot(dx,dy));
        c.save();
        c.translate(a.x,a.y);
        c.rotate(Math.atan2(-dx,dy));
        c.scale(side,1);
        c.drawImage(source,30,srcY,625,srcHeight,-width/2,-cap,width,length+cap+overlap);
        c.restore();
    };
    // Tuck the shoulder inside the bodice and carry an unbroken dark
    // silhouette underneath the highlights on both pieces of cloth.
    c.save();
    c.strokeStyle='#212348';c.lineWidth=39;c.lineJoin=c.lineCap='round';
    c.beginPath();c.moveTo(shoulder.x,shoulder.y);c.lineTo(elbow.x,elbow.y);
    c.lineTo(wrist.x,wrist.y);c.stroke();c.restore();
    // Seat the broad part of the puff at the dress seam. Overlap the
    // gathered end with the forearm rather than meeting two pointed tips.
    segment(shoulder,elbow,36,825,79,34,19);
    const reach=Math.hypot(wrist.x-elbow.x,wrist.y-elbow.y);
    segment(elbow,wrist,36,825,69+10*smooth(reach/102),29,10);
}

// The palm, thumb and four fingers share a painted 512px cell. Each
// digit pivots at its knuckle. Flex shortens the projected phalanges.
const fingers=[
    [183,263,[[80,153],[186,149],[207,262],[161,300],[80,300]]],
    [231,204,[[193,180],[198,36],[257,36],[253,166],[250,203],[213,209]]],
    [269,200,[[250,203],[253,166],[258,12],[330,12],[289,206]]],
    [307,215,[[289,206],[330,40],[391,40],[369,124],[326,234]]],
    [337,244,[[326,234],[369,124],[417,121],[405,241],[346,260]]]
];
function contour(c,vertices) {
    for(const [i,[x,y]] of vertices.entries()) i?c.lineTo(x,y):c.moveTo(x,y);
    c.closePath();
}
function openPalm(c,atlas,pose) {
    const paint=()=>c.drawImage(atlas,0,0,512,478,0,0,512,478);
    c.save();
    c.beginPath();
    c.rect(0,0,512,480);
    for(const [,,area] of fingers) contour(c,area);
    c.clip('evenodd');
    paint();c.restore();
    for(const [i,[x,y,area]] of fingers.entries()) {
        const curl=clamp(pose.bends?.[i-1]??0);
        const spread=i===0 ? (.48-(pose.thumb??.5))*.38 :
            ((pose.fan??.5)-.52)*[-1,-.26,-.085,.105,.305][i];
        c.save();
        c.translate(x,y);
        c.rotate(spread+curl*(2-i)*.055);
        c.scale(1,Math.cos(curl*.92));
        c.translate(-x,-y+1.5);
        c.beginPath();contour(c,area);c.clip();
        paint();c.restore();
    }
}

// The ruffle overlaps the base of the wrist. Its angle follows the sleeve
// while the fingers can swivel independently above the cuff.
function lace(c,front) {
    if(!front) {
        oval(c,0,4,51,15,'#282445','#504766',2);
        return;
    }
    const silk=gradient(c,-53,0,106,0,'#afa6c7','#f8efff','#fdf9ff','#cbc3df','#eee8f5');
    shape(c,'M-51 0 Q-45 4 -38 3 Q-28 0 -24 7 Q-14 6 -9 10 Q0 6 8 10 Q18 5 25 7 Q34 1 41 4 L51 0 L42 26 Q31 24 24 29 Q14 26 7 30 Q-5 26 -13 29 L-28 25 L-39 25 Z',silk,'#544365',1.4);
    for(const x of [-38,-24,-9,8,25,41]) {
        const y=10-6*(x/45)**2;
        shape(c,'M'+x+' '+y+'l'+(-x*.18-3)+' 16l7 1Z','#8379ab60',null);
    }
    shape(c,'M-40 24 Q0 34 40 24 L38 35 Q0 45 -38 35Z','#292747','#282141',1.5);
    shape(c,'M-38 32 Q0 41 38 32',null,'#dfb767',2);
}
export function presenterPalms(c,parts,control) {
    const atlas=parts.get('hand_atlas').source;
    const cells={open:[0,259,459],point:[1,224,459],peace:[2,245,459],
        offer:[3,243,450],guard:[4,240,450],thumb:[5,212,450]};
    for(const [side,pose] of Object.entries(control.palms)) {
        const arm=parts.get('arm_'+side.toLowerCase());
        const right=side==='R';
        const joint=control.landmarks?.['wrist'+side];
        const wrist=anchor(arm,joint?.u ?? (right?.293:.692),joint?.v ?? (right?.734:.744));
        const lower=anchor(arm,joint?.lowerU ?? (right?.362:.635),joint?.lowerV ?? .668);
        const [index,x,y]=cells[pose.kind]||cells.open;
        const registered=control.landmarks?.registeredPortrait===true;
        const scale=pose.size*(joint?.handScale ?? arm.bounds.h*.000498)*(registered ? .91:1);
        c.save();
        c.translate(wrist.x,wrist.y);
        const angle=Math.atan2(wrist.x-lower.x,lower.y-wrist.y);
        const twist=Number.isFinite(pose.direction)
            ? Math.atan2(Math.sin(pose.direction-angle),Math.cos(pose.direction-angle)) : pose.rotation;
        const cuff=(joint?.handScale??.492)/.492;
        c.rotate(angle);
        if(registered) {
            c.save();c.scale(cuff,cuff);lace(c,false);c.restore();
        }
        c.save();
        const range=registered ? .71:1.12;
        c.rotate(Math.max(-range,Math.min(range,twist)));
        c.scale(right?-scale:scale,scale);
        c.translate(-x,-y);
        if(registered && pose.kind==='open') openPalm(c,atlas,pose);
        else c.drawImage(atlas,index%3*512,Math.floor(index/3)*512,512,y+22,0,0,512,y+22);
        c.restore();
        if(registered) {
            c.scale(cuff,cuff);
            lace(c,true);
        }
        c.restore();
    }
}
export function teaMotion(t) {
    const s=t%4.8;
    const pulse=(a,b,c,d)=>smooth((s-a)/(b-a))*(1-smooth((s-c)/(d-c)));
    const lift=pulse(.48,1.64,2.66,3.83);
    const sip=pulse(1.52,1.97,2.3,2.79);
    const settle=pulse(3.44,3.84,3.87,4.15);
    return {lift,sip,settle,eyes:pulse(1.37,1.62,2.45,2.79),
        smile:pulse(3.1,3.5,4.09,4.56),grip:pulse(.04,.43,4.16,4.74)};
}

// The key moves only when the fingertip lands. The next note is reached
// during release. The left hand plays a slower bass pattern.
export function keyMotion(piano,t,side) {
    const right=side===1;
    const notes=piano?(right?[2,4,6,5,3,2,4,5,7,6,4,3]:[-6,-4,-5,-3,-7,-4]):
        (right?[1,2,3,1,4,2,1,3]:[-3,-2,-4,-3,-1,-4,-2,-3]);
    const beat=t*(piano?(right?4.1:2.05):3.65)+(right?0:.48);
    const index=Math.floor(beat),u=beat-index;
    const glide=smooth((u-.56)/.43);
    const note=mix(notes[index%notes.length],notes[(index+1)%notes.length],glide);
    const press=smooth(u/.17)*(1-smooth((u-.27)/.35));
    const rest=!piano && t%3.3>2.85 ? Math.sin(Math.PI*(t%3.3-2.85)/.45)**2 : 0;
    // Lift before crossing to the next key. During a typing pause the
    // additional wrist lift must also release the key under the finger.
    const travel=12*(1-press*(1-rest))+9*rest;
    const depth=clamp(1-travel/7);
    const width=piano?460:370,keys=piano?21:14;
    const x=(note+(piano?0:.5))*(width-22)/keys;
    return {x,y:(piano?154:142)-travel,down:depth>.53,depth,glide};
}

function routine(action,t,side,mouth,phase) {
    const beat=Math.sin(t*4), bob=Math.cos(t*3);
    const raised=side>0;
    const faceX=mouth.x, faceY=mouth.y;
    switch(action) {
        case 'wave': {
            const s=t%3.2;
            const hello=smooth(s/.46)*(1-smooth((s-2.03)/.88));
            const beat=6.55*s+.22*Math.sin(s*3);
            return raised?target(165+hello*(14+23*Math.sin(beat)),-26-hello*(26-8*Math.cos(beat-.5)),
                pi-.18+hello*(.18+.39*Math.sin(beat-.76)),'open',1.06):target(-82,84,-.62+.09*beat);
        }
        case 'highfive': {
            const push=smooth((t-.28)/.33)*(1-smooth((t-.85)/.42));
            const rebound=Math.sin(pi*smooth((t-.62)/.3));
            return raised?target(185-47*push,-28-42*push+9*rebound,pi+.17*(1-push),
                'open',1.05+.45*push-.06*rebound):target(-113-11*push,71+17*push,-.52);
        }
        case 'attention':return raised?target(185,-50,pi+.18*beat,'point'):rest(side);
        case 'peace':return raised?target(161,-53,pi-.22,'peace',1.13):target(-146,82,.55);
        case 'thumb':return raised?target(146,11,pi,'thumb',1.1):rest(side);
        case 'guard':return target(side*(90+13*beat),-12+side*8*bob,pi+side*.3,'fist',1.17);
        case 'heart':return target(side*66,59,side*(pi-.57),'pinch',1.02);
        case 'bubble': {
            const release=smooth((t-.92)/.75);
            const lift=Math.sin(pi*smooth((t-.42)/.98));
            const relax=smooth((t-2.35)/.8);
            return target(side*(104+61*release-69*relax),65-57*lift+18*relax,side*(1.83+.45*lift-.76*relax),'offer');
        }
        case 'cheek': {
            const press=smooth((t-.46)/.44)*(1-smooth((t-1.4)/.4));
            const tilt=Math.sin(t*1.94);
            return target(faceX+side*(101-5*press),faceY+68+side*8*tilt-4*press,
                side*(pi-.15)+.12*tilt,'cheek',1.07);
        }
        case 'think': {
            const tap=Math.sin(pi*smooth((t%2.8-1.15)/.51));
            return raised?target(faceX+52+9*tap,faceY+87+10*tap,pi-.28+.14*tap,'point',.91):
                target(-46,52+2*bob,-1.53,'soft');
        }
        case 'search':return raised?target(phase.lens.x+73,phase.lens.y+125,pi-.51,'hold'):target(-68,74,-1.1,'soft');
        case 'tea': {
            // Work in cup space. Both grips rotate with the rim.
            const {x,y,angle}=phase.cup;
            const dx=raised?78:-69,dy=raised?69:74;
            return target(x+dx*Math.cos(angle)-dy*Math.sin(angle),y+dy*Math.cos(angle)+dx*Math.sin(angle),
                angle+(raised?pi-.21:-pi+.25),raised?'hold':'cheek',.94);
        }
        case 'piano': case 'work': {
            const k=phase.contacts[raised?1:0];
            const roll=side*(.08+.09*k.depth);
            const size=.86+.035*k.depth;
            // The middle fingertip on the relaxed hand lies at (210,36).
            const dx=-side*29*.31*size,dy=269*.31*size;
            return target(k.x-dx*Math.cos(roll)+dy*Math.sin(roll),k.y-dy*Math.cos(roll)-dx*Math.sin(roll),roll,'soft',size);
        }
        case 'draw': case 'write':return raised?target(121,82,.24):target(phase.tip.x-50,phase.tip.y-87,-.53,'pinch',.98);
        case 'film':return target(side*129,69,side*1.57,'hold');
        case 'phone':return target(side*73,87+side*3*beat,side*1.5,'hold');
        case 'music':return target(side*177,-22+side*10*bob,side*(pi-.2),'cheek');
        case 'stretch':case 'raise':case 'celebrate': return target(side*(175+11*beat),-94+8*bob,side*(pi+.35),'open');
        case 'drag':return target(side*219,25+side*25*beat,-side*1.13,'open');
        case 'dance':return target(side*(166+27*beat),side*90*bob,-side*(1.57-1.2*side*bob),'open');
        case 'jump':return target(side*217,28-50*phase.jump,-side*1.4,'open');
        case 'run':case 'walk':{
            const drive=Math.sin(phase.step-.18)*side,run=action==='run';
            return target(side*(120+drive*(run?44:22)),(run?27:69)-drive*(run?52:21),
                side*(run?2.55+.34*drive:.44+.23*drive),run?'fist':'soft',.96+.06*drive);
        }
        case 'sleep':case 'sit':case 'crouch': return target(side*59,92,side*.74,'soft');
        case 'sad':return target(side*88,-42,side*2.75,'fist');
        case 'pat':return target(side*77,91,side*.87,'soft');
        default:return rest(side);
    }
}

function anchor(gpu,u=.5,v=.5) {
    const {cols,rows,deformedPositions:xy}=gpu;
    const x=clamp(u)*cols,y=clamp(v)*rows;
    const i=Math.min(cols-1,Math.floor(x)),j=Math.min(rows-1,Math.floor(y));
    const k=2*(j*(cols+1)+i),stride=2*(cols+1);
    const at=n=>mix(mix(xy[k+n],xy[k+n+2],x-i),mix(xy[k+n+stride],xy[k+n+stride+2],x-i),y-j);
    return point(at(0),at(1));
}

export function rigPoint(part,x,y) {
    const b=part.bounds;
    return anchor(part,(x-b.x)/b.w,(y-b.y)/b.h);
}

export function composeHands(c,model,parts,control) {
    const {action,time:t,jump,step,amount}=control;
    const rig=model.landmarks.handRig;
    const body=parts.get('body');
    const origin=rigPoint(body,rig.x*model.width,rig.y*model.height);
    const unit=model.width*rig.unit;
    const lip=anchor(parts.get('mouth_closed'));
    const mouth=point((lip.x-origin.x)/unit,(lip.y-origin.y)/unit);
    const drink=teaMotion(t);
    const cup={x:mix(0,mouth.x,drink.lift)-11*Math.sin(drink.lift*pi),
        y:mix(38,mouth.y+6,drink.lift)+3*drink.settle-4*drink.sip,
        angle:-.035*drink.lift-.065*drink.sip,sip:drink.sip};
    const piano=action==='piano';
    const contacts=[-1,1].map(side=>keyMotion(piano,t,side));
    const tip=penTip(action,t);
    const phase={cup,contacts,tip,jump,step};
    if (action==='search') {
        const eye=anchor(parts.get('eye_l_iris') || parts.get('head_base') || body);
        phase.lens=point((eye.x-origin.x)/unit+Math.sin(2.25*t)*11,(eye.y-origin.y)/unit+4);
    }
    const hands=[-1,1].map(side=>{
        // Pin the sleeve to the same moving bodice mesh as the collar.
        const root=rigPoint(body,(rig.x+side*rig.shoulder*rig.unit)*model.width,rig.y*model.height-13*unit);
        const shoulder=point((root.x-origin.x)/unit,(root.y-origin.y)/unit);
        const pose=routine(action,t,side,mouth,phase);
        const base=rest(side);
        const grip=action==='tea'?Math.min(amount,drink.grip):amount;
        const wrist=blend(base,pose,grip);
        const arcLift=Math.sin(pi*grip);
        wrist.x+=side*17*arcLift;wrist.y-=13*arcLift;
        if (action==='idle') {
            wrist.x+=side*3*Math.cos(t*1.48);
            wrist.y+=4*Math.sin(t*1.48+side*.24);
        }
        const prior=control.wrists.get(side);
        // Release a prior grip over a few frames, even if its action is interrupted.
        const planted=['piano','work','tea','cheek','think','draw','write'].includes(action);
        const position=prior && !(planted && grip>.98) ? blend(prior.wrist,wrist,1-Math.exp(-control.dt*24)) : wrist;
        const arm=solve(shoulder,position,side,rig.upper,rig.lower);
        const rotation=pose.angle-base.angle;
        const arc=Math.atan2(Math.sin(rotation),Math.cos(rotation));
        const goal=base.angle+arc*grip;
        const angle=prior && !(planted && grip>.98) ? prior.angle+Math.atan2(Math.sin(goal-prior.angle),Math.cos(goal-prior.angle))*(1-Math.exp(-control.dt*21)):goal;
        const hand={...arm,side,kind:grip>.32?pose.kind:'soft',angle,size:mix(base.size,pose.size,grip)};
        control.wrists.set(side,hand);
        return hand;
    });
    c.save();
    c.translate(origin.x,origin.y);
    c.scale(unit,unit);
    c.lineJoin='round';
    c.lineCap='round';
    const source=parts.get('sleeve_atlas').source;
    for(const hand of hands) sleeve(c,hand,source);
    c.save();
    c.globalAlpha=amount;
    if (action==='work'||piano) keyboard(c,piano,amount>.98 ? contacts : [],t);
    if (action==='tea') {
        c.save();c.globalAlpha*=smooth(drink.grip/.85);tea(c,cup,t);c.restore();
    }
    if (action==='bubble') tideBubble(c,t,hands);
    if (action==='search') {
        // The handle and palm move together during pick-up and release.
        const grip=hands[1].wrist;
        magnifier(c,point(grip.x-73,grip.y-125));
    }
    if (action==='film') camera(c,t);
    if (action==='phone') phone(c);
    if (action==='write'||action==='draw') {
        sketch(c,action==='draw',t);
        pen(c,tip,action==='draw');
    }
    effects(c,action,t);
    c.restore();
    const atlas=parts.get('hand_atlas').source;
    if(action==='heart' && amount>.78) {
        const center=(hands[0].wrist.y+hands[1].wrist.y)/2;
        const size=(hands[1].wrist.x-hands[0].wrist.x)/672;
        c.drawImage(source,760,185,1000,570,-500*size,center-425*size,1000*size,570*size);
    } else {
        for(const hand of hands) palm(c,atlas,hand);
    }
    c.restore();
    const world=p=>point(origin.x+p.x*unit,origin.y+p.y*unit);
    return hands.map(h=>({side:h.side,shoulder:world(h.shoulder),elbow:world(h.elbow),wrist:world(h.wrist),error:h.error}));
}
