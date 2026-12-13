// Accessory coordinates share the character's local frame. The same key and
// cup coordinates drive the contacts and the artwork, including in OBS.
export const ink = '#23264c';
const gold = '#f2c37a';
export function gradient(c, x, y, dx, dy, ...colors) {
    const paint = c.createLinearGradient(x, y, x+dx, y+dy);
    colors.forEach((color, i) => paint.addColorStop(i/(colors.length-1), color));
    return paint;
}
export function shape(c, path, fill, stroke=ink, width=2) {
    const p = typeof path === 'string' ? new Path2D(path) : path;
    if (fill) { c.fillStyle=fill; c.fill(p); }
    if (stroke) { c.strokeStyle=stroke; c.lineWidth=width; c.stroke(p); }
}
export function box(c,x,y,w,h,r,fill,stroke=ink,width=2) {
    const p=new Path2D();
    p.roundRect(x,y,w,h,r);
    shape(c,p,fill,stroke,width);
}
export function oval(c,x,y,w,h,fill,stroke=null,width=2) {
    const p=new Path2D();
    p.ellipse(x,y,w,h,0,0,Math.PI*2);
    shape(c,p,fill,stroke,width);
}
function note(c,x,y,scale) {
    c.save();
    c.translate(x,y);
    c.scale(scale,scale);
    shape(c,'M0 0V-29L23 -36V-8M0 -23L23 -30',null,'#4268b8',5);
    oval(c,-6,0,9,6,'#4268b8');
    oval(c,17,-8,9,6,'#4268b8');
    c.restore();
}
export function keyboard(c, piano, contacts, time) {
    const width=piano?460:370;
    const edge=-width/2;
    const shell=gradient(c,edge,0,width,0,'#22274d','#535d92','#232849');
    box(c,edge,103,width,101,17,shell);
    box(c,edge,104,width,76,14,gradient(c,0,104,0,76,'#7d89be','#3e4773','#222850'));
    box(c,edge+8,114,width-16,57,6,'#191d3a');
    shape(c,'M'+(edge+9)+' 185h'+(width-18),null,gold,2.5);
    for (const x of [edge+24,-edge-36]) box(c,x,202,14,15,4,ink);
    const cols=piano?21:14;
    const step=(width-22)/cols;
    const active=new Map(contacts.filter(p=>p.down).map(p=>[Math.floor((p.x-edge-11)/step),p.depth]));
    if (piano) {
        for (let i=0;i<cols;i++) {
            const x=edge+11+i*step;
            const depth=active.get(i)||0;
            box(c,x,115,step-1,55-depth*4,3,gradient(c,0,115,0,55,'#aaaed3','#fffaff',depth>.45?'#98ecff':'#e5e5fb'),ink,1);
            if(depth>.52) {
                c.save();c.globalAlpha*=depth;oval(c,x+step/2,163,step*.27,2,'#4fbcee');c.restore();
            }
        }
        for (let i=0;i<cols-1;i++) {
            if ([2,6].includes(i%7)) continue;
            box(c,edge+5+(i+1)*step,114,12,32,2,gradient(c,0,114,0,32,'#111730','#434670','#181a39'));
        }
        for (let i=0;i<3;i++) {
            const phase=(time*.62+i/3)%1;
            c.save();
            c.globalAlpha*=Math.sin(Math.PI*phase);
            note(c,(i%2?-1:1)*(210+35*Math.sin(phase*3)),100-145*phase,.75+phase*.3);
            c.restore();
        }
    } else {
        for (let j=0;j<3;j++) {
            for (let i=0;i<cols;i++) {
                if (j===2 && i>=5 && i<=8) continue;
                const down=(active.get(i)||0)>.53 && j===1;
                const x=edge+11+i*step;
                const color=down?'#7ef4ff':i===0 || i===cols-1?'#93b8fb':'#e2e7ff';
                box(c,x,115+j*18+(down?3:0),step*(j===2&&i===4?5:1)-2,16,3,color,ink,1);
                box(c,x+5,120+j*18,6,2,1,'#7f82ac',null);
            }
        }
        for (let i=0;i<3;i++) oval(c,edge+17+i*11,108,3,2.5,i===0?gold:'#81efe4');
    }
    shape(c,'M-12 191Q0 203 12 191Q0 196 -12 191',gold,gold);
}
export function magnifier(c, lens) {
    c.save();
    c.translate(lens.x,lens.y);
    c.rotate(-.5);
    box(c,-10,53,20,108,9,gradient(c,-10,0,20,0,'#152046','#6074ae','#152046'),ink,3);
    box(c,-13,67,26,12,3,gold);
    box(c,-12,145,24,9,4,gold);
    oval(c,0,0,63,63,gradient(c,-40,-54,84,110,'#ebfcff66','#77e1ff12','#62aff744'),ink,13);
    oval(c,0,0,63,63,null,gradient(c,0,-60,0,120,'#fff4d6','#b57c45','#ffe8a8'),6);
    shape(c,'M-49 -12 A51 51 0 0 1 -18 -47 M31 39 Q43 29 47 16',null,'#fffaffde',5);
    c.restore();
}
export function tea(c, cup, time) {
    c.save();
    c.translate(cup.x,cup.y);
    c.rotate(cup.angle);
    const sip=cup.sip||0;
    const china=gradient(c,-58,0,116,0,'#8e9dce','#d3e0f8','#fcfcff','#eff6ff','#adbee0','#6e80b4');
    // Handle behind the grip. A lip, foot, bottom shadow and reflected
    // highlight read as porcelain even in a small transparent window.
    oval(c,58,31,23,23,china,'#4a4773',2);
    oval(c,59,31,13,14,'#313564','#e8cf97',1.8);
    oval(c,0,70,31,5,'#3b32514d');
    box(c,-30,56,60,12,5,china,'#494571',1.8);
    shape(c,'M-56 0 C-54 45 -43 62 0 64 C43 62 54 45 56 0Z',china,'#37375c',2.2);
    shape(c,'M-53 12 Q0 32 53 12',null,'#b88242',3);
    shape(c,'M-53 11 Q0 30 53 11',null,'#ffe6a0',1.6);
    shape(c,'M-44 25 Q-42 43 -32 49',null,'#ffffffc9',3.6);
    const lip=12-6*sip;
    oval(c,0,0,56,lip,'#fcfaf3','#474569',2);
    oval(c,0,1,52,lip*.77,gradient(c,0,-lip,0,lip*2,'#814028','#bb7641','#ffcf88'),'#b78a5f',1.2);
    oval(c,-20,2,12,1.6,'#fff6d885');
    shape(c,'M-21 37 C-17 27 -6 26 3 35 Q13 42 16 31 Q10 30 10 25 Q16 25 18 29 Q21 24 25 25 Q24 31 20 32 C19 48 1 54 -13 47 Q-20 44 -21 37Z','#335dab',null);
    shape(c,'M-20 40 Q-10 41 -2 47 Q-13 48 -20 40Z','#f6fbff',null);
    oval(c,-11,36,2,2,'white');
    for(const x of [-30,28]) shape(c,'M'+x+' 31l2 5 4 1 -4 2 -2 5 -1 -5 -4 -2 4 -1 Z',gold,null);
    for (const [i,x] of [-24,10].entries()) {
        const phase=(time*.83+i*.5)%1;
        c.save();
        c.globalAlpha*=.61*Math.sin(Math.PI*phase)*(1-sip);
        c.translate(x+Math.sin(phase*5)*6,-lip-phase*35);
        shape(c,'M0 0 C-12 -12 13 -19 0 -35',null,'#fff8e8',3.4);
        c.restore();
    }
    c.restore();
}
// Sample the pen and the ink from one stroke. Finish the drawing before
// moving the tip back to the start of the next page.
const whale=[
    [-66,8],[-80,-49],[18,-52],[34,-7],
    [56,1],[46,-34],[83,-39],[88,-14],[64,-6],[53,-5],
    [43,33],[-55,39],[-66,8]
];
function strokePoint(draw,progress) {
    if(!draw) {
        const x=(progress*760)%190;
        return {x:-100+x,y:-34+Math.min(3,Math.floor(progress*4))*19+Math.sin(x*.51)*2+Math.sin(x*.25)*2.4};
    }
    const curve=Math.min(3,Math.floor(progress*4));
    const f=progress*4-curve;
    const [a,b,c,d]=whale.slice(curve*3,curve*3+4);
    const axis=i=>a[i]*(1-f)**3+3*b[i]*f*(1-f)**2+3*c[i]*f*f*(1-f)+d[i]*f**3;
    return {x:axis(0),y:axis(1)};
}
const pageTime=t=>Math.min(.9999,(t%5)/4.4);
export function penTip(action,t) {
    const {x,y}=strokePoint(action==='draw',pageTime(t));
    return {x:x*Math.cos(.06)+y*Math.sin(.06),y:147-x*Math.sin(.06)+y*Math.cos(.06)};
}
export function sketch(c,draw,t) {
    c.save();
    c.translate(0,147);
    c.rotate(-.06);
    box(c,-150,-53,300,102,9,'#654569');
    box(c,-142,-57,284,96,6,'#fffbf2');
    const path=new Path2D();
    for(let i=0;i<pageTime(t)*480;i++){
        const p=strokePoint(draw,i/480);
        if(!draw && i%120===0) path.moveTo(p.x,p.y);
        else path.lineTo(p.x,p.y);
    }
    shape(c,path,null,draw?'#3588df':'#505897',draw?5:2.5);
    if(draw && pageTime(t)>.21) oval(c,-35,-9,4,4,ink);
    c.restore();
}
export function pen(c, tip, draw) {
    c.save();
    c.translate(tip.x,tip.y);
    c.rotate(-.46);
    shape(c,'M0 0L-6 -21L6 -21Z',draw?'#2771b8':'#f5ceb0');
    box(c,-6,-112,12,94,5,draw?'#b98353':'#455490');
    box(c,-7,-30,14,12,2,gold);
    c.restore();
}
export function camera(c,time) {
    box(c,-99,25,198,102,15,gradient(c,0,25,0,100,'#838fbd','#313559','#232643'));
    box(c,-81,11,36,13,5,gold);
    box(c,42,36,37,17,5,'#daefff');
    for (const [r,col] of [[56,'#20203b'],[48,'#838fbd'],[43,ink],[32,'#427fc2'],[26,'#141838']])
        oval(c,-6,76,r,r,col,ink);
    oval(c,-16,63,10,8,'#b2eaff');
    oval(c,65,67,5,5,Math.sin(time*6)>0?'#ff787f':'#753143');
}
export function phone(c) {
    box(c,-40,22,80,128,13,gradient(c,-40,22,80,126,'#ddedff','#7996e4','#534e9e'));
    box(c,-34,30,29,29,6,'#454669');
    oval(c,-24,39,6,6,ink,'#80bcfa');
    oval(c,-14,49,6,6,ink,'#80bcfa');
    oval(c,0,93,9,9,'#d5e4ff');
}
export function effects(c, action, t) {
    if (action==='music') {
        for(let i=0;i<3;i++) note(c,(i%2?1:-1)*(250+18*i),-100+35*Math.sin(4*t+i*2),1.1);
    }
    if (['pat','heart','celebrate','highfive'].includes(action)) {
        for (let i=0;i<4;i++) {
            const p=(t*.78+i*.25)%1;
            c.save();
            c.translate((i%2?1:-1)*(199+i*18+Math.sin(t*4)*15),-84-180*p);
            c.rotate(Math.sin(i+t)*.32);
            c.scale(.65+p*.6,.65+p*.6);
            c.globalAlpha*=Math.sin(p*Math.PI);
            if (action==='heart'||action==='pat')
                shape(c,'M0 17C-41 -8 -10 -25 0 -11C11 -25 41 -8 0 17Z','#ff87a2','#fff3f5',3);
            else shape(c,'M0 -23Q3 -3 18 0Q3 3 0 23Q-3 3 -18 0Q-3 -3 0 -23','#ffce66','#fff3d0',3);
            c.restore();
        }
    }
}
// A hand-sized air bubble. Position is expressed in the same joint space
// as the hands, so the release stays attached while the torso is moving.
export function tideBubble(c,t,hands) {
    const rise=Math.max(0,t-1.03);
    const burst=Math.max(0,t-2.45);
    if (t<.32 || burst>.82) return;
    const x=(hands[0].wrist.x+hands[1].wrist.x)*.5-290*(1-Math.exp(-rise*4))*Math.sin(rise*1.55);
    const y=(hands[0].wrist.y+hands[1].wrist.y)*.5-64-rise*190-rise*rise*16;
    c.save();
    c.translate(x,y);
    function shine(x,y,r) {
        c.save(); c.translate(x,y); c.scale(r*.76,r);
        c.fillStyle='#fffde7';
        c.fill(new Path2D('M0 -1 Q.1 -.08 1 0 Q.1 .1 0 1 Q-.1 .1 -1 0 Q-.1 -.1 0 -1'));
        c.restore();
    }
    if(!burst) {
        const grow=Math.min(1,(t-.32)/.51);
        const r=67*grow*(1+.05*Math.sin(9*t));
        c.save();
        c.scale(r/65, r/65);
        const water=c.createRadialGradient(0,-6,7,0,0,65);
        for(const [p,col] of [[0,'#d5fcff4a'],[.66,'#6bcff5a1'],[.8,'#abeaffd9'],[.93,'#ffdef9de'],[1,'#f7ffff']]) water.addColorStop(p,col);
        c.fillStyle=water; c.strokeStyle='#4882b9'; c.lineWidth=1.8;
        c.beginPath(); c.arc(0,0,65,0,Math.PI*2); c.fill(); c.stroke();
        c.fillStyle='#fff';
        c.beginPath(); c.ellipse(-29,-37,17,6,-.62,0,Math.PI*2);c.fill();
        c.beginPath(); c.ellipse(-46,-19,4,4,0,0,Math.PI*2);c.fill();
        c.save();c.rotate(-.12+.13*Math.sin(t*5));
        c.fillStyle='#2459b3';
        c.fill(new Path2D('M-35 3 Q-26 -24 -5 -11 C9 -2 12 6 22 2 Q11 -9 22 -22 Q31 -19 31 -10 Q36 -17 46 -15 Q45 -2 30 1 C21 27 -32 30 -35 3'));
        c.fillStyle='#ecfbff'; c.fill(new Path2D('M-32 4 Q-8 21 18 9 Q-10 32 -32 4'));
        c.beginPath();c.arc(-20,-1,3,0,Math.PI*2);c.fill();c.restore();
        shine(46,36,17); shine(27,48,6);
        c.restore();
    }
    for(let i=0;i<8;i++) {
        const a=i*2.399+t*.35;
        const radius=80+16*Math.sin(t*3+i)+140*(1-Math.exp(-burst*4));
        const size=(6+(i%3)*4)*Math.min(1,t-.32)*(1-burst/.82);
        shine(radius*Math.cos(a),radius*Math.sin(a)+burst*142,size);
    }
    c.restore();
}
