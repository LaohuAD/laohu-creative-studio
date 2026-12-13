// Meshes traced from registered paint passes share one coordinate system.
// Adjacent locks and the face use the same depth field at every seam.
const limit = x => Math.max(0,Math.min(1,x));
const mix = (a,b,t) => a+(b-a)*t;
const ease = x => {const t=limit(x);return t*t*(3-2*t);};
const falloff = (r,core=.25) => 1-ease((Math.abs(r)-core)/(1-core));

function limb({lm,role,p,W,H,transformBodyPoint,breath,phys,tracking}) {
    const side=role.endsWith('_l')?'L':'R', dir=side==='L'?1:-1;
    const shoulder=lm['shoulder'+side], elbow=lm['elbow'+side], wrist=lm['wrist'+side];
    if(!shoulder || !elbow || !wrist) return null;
    const sx=shoulder.x*W, sy=shoulder.y*H, ex=elbow.x*W, ey=elbow.y*H;
    const dx=wrist.x*W-ex, dy=wrist.y*H-ey;
    const length=Math.hypot(dx,dy);
    if (!(length>0)) return null;
    const lift=p['arm'+side], bend=p['elbow'+side], twist=p['wrist'+side];
    const raise=limit(bend);
    const target=tracking?.[side];
    const influence=limit(target?.weight ?? 0);
    // Solve on one side of the elbow throughout the lift. A Cartesian
    // interpolation through zero would invert the sleeve in a single frame.
    const base=lift*.50+raise*.12+(breath-.5)*.022-dir*(phys['arm'+side]||0)*.033;
    const aim=Number.isFinite(target?.down) && Number.isFinite(target?.out) && lm.shoulderL && lm.shoulderR;
    const swing=-dir*mix(base,aim ? .51*Math.tanh((target.swing||0)/.55):base,influence);
    const sin=Math.sin(swing),cos=Math.cos(swing);
    const shoulderSpace=(x,y)=>transformBodyPoint(sx+(x-sx)*cos-(y-sy)*sin,sy+(y-sy)*cos+(x-sx)*sin);
    if(role.startsWith('sleeve_')) return shoulderSpace;
    const [ox,oy]=shoulderSpace(ex,ey);
    const reach=ease((raise-.03)/.86);
    const hold=Math.sin(Math.PI*reach);
    const start=Math.atan2(dir*dx,dy)+lift*.3;
    const arc=mix(start,2.98-lift*.18,reach);
    const radius=length*(1-.35*reach-.38*hold+.06*Math.max(0,-bend));
    let tx=dir*Math.sin(arc)*radius,ty=Math.cos(arc)*radius;
    if(influence>0 && aim) {
        const [ax,ay]=transformBodyPoint(sx,sy);
        const span=Math.abs(lm.shoulderL.x-lm.shoulderR.x)*W;
        const margin=(.13+.09*Math.abs(Math.sin(target.direction||0)))*W;
        const x=Math.max(margin,Math.min(W-margin,ax+dir*target.out*span));
        const forward=ease((1.1-target.down)/.94);
        const y=Math.max(H*.18,Math.min(H*.83,ay+span*(target.down-.13*forward)));
        const vx=x-ox,vy=y-oy;
        // Resolve a raised palm near the camera as a bent elbow in depth.
        // Keep space for the wrist and ruffle, even with a cropped elbow.
        const clearance=length*(.34+.11*forward);
        const minRise=Math.sqrt(Math.max(0,clearance**2-vx**2));
        const up=ease((1.24-target.down)/.68);
        const rise=vy-up*Math.max(0,vy+minRise);
        const raisedAngle=Math.atan2(dir*vx,-Math.min(-.01,rise));
        const angle=mix(Math.max(.28,Math.atan2(dir*vx,Math.max(1,vy))),Math.PI-raisedAngle,up);
        const r=Math.min(length*1.02,Math.max(clearance,Math.hypot(vx,rise)));
        const polar=mix(arc,angle,influence);
        const distance=mix(radius,r,influence);
        tx=dir*Math.sin(polar)*distance;
        ty=Math.cos(polar)*distance;
    }
    // During the arc the forearm can point sideways. Preserve the projected
    // length by lifting the wrist as it approaches the side of the frame.
    const free=dir===1?W-ox:ox;
    const room=Math.max(length*.21,free-W*.16);
    if(dir*tx>room) {
        const over=dir*tx-room;
        tx=dir*(room+Math.tanh(over/32)*32);
        ty-=ease(over/130)*length*.16;
    }
    const a=Math.atan2(-tx,ty)-Math.atan2(-dx,dy);
    const ca=Math.cos(a),sa=Math.sin(a);
    const stretch=Math.hypot(tx,ty)/length;
    const direction=Math.atan2(tx,-ty);
    const offset=Number.isFinite(target?.direction)?target.direction-direction:0;
    const follow=Math.atan2(Math.sin(offset),Math.cos(offset));
    const turn=mix(-dir*.21*twist,Math.max(-.42,Math.min(.42,follow*.48)),influence);
    return (x,y)=>{
        const u=x-ex, v=y-ey;
        const t=(u*dx+v*dy)/(length*length);
        // Preserve cuff and elbow volume when the forearm foreshortens.
        const section=limit(t);
        const k=(stretch-1)*(section+.31*section*(1-section)*(2*section-1));
        const px=u+k*dx,py=v+k*dy;
        const wx=px*ca-py*sa, wy=px*sa+py*ca;
        const rot=turn*ease((t-.63)/.36);
        const c=Math.cos(rot),s=Math.sin(rot);
        return [ox+tx+(wx-tx)*c-(wy-ty)*s,oy+ty+(wx-tx)*s+(wy-ty)*c];
    };
}

export function registeredSurface(context) {
    const {lm,role,p,phys,power,W,H,B,scale,transformBodyPoint,transformHeadPoint,breath,nowSec}=context;
    if (/^(arm|sleeve)_[lr]$/.test(role)) return limb(context);
    const mx=lm.headCenter.x*W, my=lm.headCenter.y*H;
    const rx=lm.faceRadius.rx*W, ry=lm.faceRadius.ry*H;
    const throat=lm.neckPivot.y*H;
    const waist=limit(lm.waist?.y ?? .6)*H;
    const eyeL=lm.eyeL,eyeR=lm.eyeR;
    const openL=p.eyeLOpen,openR=p.eyeROpen;
    const hair=role.includes('hair');
    const eyeRegion=role.startsWith('eye_') && !role.endsWith('_closed');
    const eye=role.startsWith('eye_l')?eyeL:eyeR;
    const baseLayer=role==='body' || role==='skirt' || role==='whale_tail' || role==='stockings';
    return (x,y,u,v)=>{
        const dx=(x-mx)/rx,dy=(y-my)/ry;
        const side=dx>0?1:-1;
        const radius=Math.hypot(dx,dy);
        const depth=.35+.38*falloff(radius/1.5,.41);
        const collar=1-ease((y-throat+ry*.37)/(ry*.65));
        const fall=ease((y-my-ry*.33)/(ry*1.58));
        const outside=ease((Math.abs(dx)-.82)/.68);
        const attach=mix(collar,1-fall,outside);
        // Long hair starts with the skull, travels behind the upper arm and
        // develops an independent bend towards each tip.
        const free=outside*ease((y-my-ry*.6)/(H*.32));
        const phase=side*.81+nowSec*1.51-(y-my)/ry;
        const chain=mix(phys.hairBack1,phys.hairBack2,free);
        const swing=power*free*(chain*rx*.31+Math.sin(phase)*rx*.033*(p.wind+.38));
        const shoulder=lm.bustCenter.y*H;
        const chest=falloff((y-shoulder)/(H*.22),0)*falloff(dx/1.7,.45);
        const lower=ease((y-waist)/Math.max(1,H-waist));
        const [bx,by]=transformBodyPoint(x+swing+chest*dx*breath*4*scale+lower*phys.hairBack2*power*rx*.18,
            y-chest*breath*3.8*scale);
        if(baseLayer && !attach) return [bx,by];
        // Every coincident mesh samples the same local displacement, even
        // where a strand or pendant overlaps the base portrait.
        const fringe=falloff(dx/.4,.14)*falloff((dy+.09)/.63,.15);
        let px=x+fringe*power*rx*(phys.hairFront*.13+.012*Math.sin(phase)),py=y;
        if (lm.charm) {
            const tip=(y-lm.charm.y*H)/ry;
            const weight=ease(tip/.26)*falloff(tip/.58,.55)*falloff((x-lm.charm.x*W)/(rx*.26),.33);
            px+=weight*power*rx*(phys.accessory*.24+.014*Math.sin(phase));
        }
        if(eyeRegion) {
            const ex=eye.x*W,ey=eye.y*H,w=eye.w*W,h=eye.h*H;
            const aperture=eye===eyeL?openL:openR;
            const weight=falloff((x-ex)/(w*.54),.36)*falloff((y-ey)/(h*.56),.25);
            px+=weight*(w*.088*p.eyeBallX+phys.eyeJellyX*.23*scale);
            py-=weight*(h*.114*p.eyeBallY-phys.eyeJellyY*.21*scale);
            const closed=ey+h*(.19+.22*((x-ex)/w)**2);
            const openness=aperture<1 ? aperture*(1.72-.72*aperture) : Math.min(aperture,1.12);
            py=mix(closed,py,openness);
        }
        if(role==='mouth_cavity' || role==='mouth_closed') {
            const cx=lm.mouth.x*W,cy=lm.mouth.y*H;
            const mx=(px-cx)/(lm.mouth.w*W*.5),my=(py-cy)/(lm.mouth.h*H);
            const fall=falloff(mx/1.55,.65)*falloff(my/1.05,.46);
            if(role==='mouth_cavity'){
                py=cy+(py-cy)*(.12+.88*limit(p.mouthOpenY));
                px=cx+(px-cx)*(1-.48*Math.max(p.mouthPucker,p.mouthFunnel));
            }
            px+=fall*(p.mouthX*4.1*scale+(px-cx)*.065*p.mouthForm);
            py-=fall*(p.mouthForm*5.2*scale*mx*mx+p.mouthX*mx*2.5*scale);
        }
        const brow=dx>0?lm.browL:lm.browR;
        const local=(x-brow.x*W)/(rx*.25),height=(y-brow.y*H)/(ry*.163);
        const weight=falloff(local/1.24,.23)*falloff(height,.23);
        const raise=dx>0?p.browLY:p.browRY,angle=dx>0?p.browLAngle:p.browRAngle;
        py+=scale*weight*(side*local*angle*7-raise*8);
        const [hx,hy]=transformHeadPoint(px,py,depth,depth*.93);
        let X=mix(bx,hx,attach),Y=mix(by,hy,attach);
        if(hair && free>0) {
            const lock=role.includes('outer')?1:role.includes('inner')?-.6:0;
            X+=lock*power*free*Math.sin(phase)*ry*.039;
        }
        if(role==='ahoge'){
            const drift=.09*Math.tanh(phys.hairFront*1.6+Math.sin(phase)*.38+phys.accessory*1.5)*power;
            // Bind the curled lock at its crown and let the free end swing.
            const t=1-ease((u-.28)/.58)*ease(v/.43);
            X+=B.w*t*drift;
            Y+=B.h*t*drift*(.5-u);
        }
        if(role==='whale_tail') {
            const tip=ease((u-.1)/.81);
            const arc=power*tip*(.092*Math.sin(nowSec*1.85-1.55*u)+phys.accessory*.28);
            X-=arc*(y-B.y); Y+=arc*(x-B.x);
        }
        return [X,Y];
    };
}
