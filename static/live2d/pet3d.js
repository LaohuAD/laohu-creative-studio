import * as T from '../vendor/js/three-0.160.0.module.js';

export const PET_ACTIONS = Object.freeze({
  idle:'待机', walk:'走路', run:'跑步', wave:'挥手', jump:'跳跃', dance:'跳舞',
  sleep:'睡觉', think:'思考', work:'办公', draw:'画画', write:'写作', film:'拍摄',
  music:'听音乐', celebrate:'庆祝', sad:'难过', attention:'提醒', pat:'摸头',
  drag:'被提起', land:'落地', stretch:'伸懒腰',
});
export const PET_EXPRESSIONS = Object.freeze({
  neutral:'自然', happy:'开心', sad:'难过', angry:'生气', surprised:'惊讶', wink:'眨眼', sleepy:'困倦',
});
const clamp = (v, low = 0, high = 1) => Math.max(low, Math.min(high, v));
const color = (value, fallback) => /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
const sides = [['left',1], ['right',-1]];

function group(parent, name, x=0, y=0, z=0) {
  const joint = new T.Group();
  joint.name = name;
  joint.position.set(x,y,z);
  parent.add(joint);
  return joint;
}
function material(hex, roughness = 0.68) {
  return new T.MeshStandardMaterial({color:hex, roughness});
}
function mesh(parent, geometry, mat, x=0, y=0, z=0) {
  const object = new T.Mesh(geometry, mat);
  object.position.set(x,y,z);
  parent.add(object);
  return object;
}
function oval(parent, mat, x, y, z, rx, ry, rz) {
  const object = mesh(parent, new T.SphereGeometry(1,24,16), mat, x,y,z);
  object.scale.set(rx,ry,rz);
  return object;
}

// Elliptical sections along a profile build a fitted volume for each garment.
function profile(parent, mat, sections, x=0, y=0, z=0) {
  const positions = [], indices = [];
  const count = 32;
  for (const [i,[h,rx,rz,dx=0,dz=0]] of sections.entries()) {
    for (let j=0; j<count; j++) {
      const angle = j * Math.PI * 2 / count;
      positions.push(dx + rx * Math.sin(angle), h, dz + rz * Math.cos(angle));
      if (!i) continue;
      const a = (i-1)*count+j, b = (i-1)*count+(j+1)%count;
      indices.push(a,b,a+count,b,b+count,a+count);
    }
  }
  const geo = new T.BufferGeometry();
  geo.setAttribute('position', new T.Float32BufferAttribute(positions,3));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return mesh(parent,geo,mat,x,y,z);
}

function mannequin(config) {
  const root = new T.Group();
  const bones = {};
  function joint(parent,name,...position) {
    return bones[name] = group(parent,name,...position);
  }
  const skin = material(color(config.skinColor, '#e5ded3'));
  const hair = material(color(config.hairColor, '#6d747d'),0.5);
  const cloth = material(color(config.outfitColor, '#81909f'));
  const trim = material(color(config.accentColor, '#bdc8cb'));
  const ink = material('#262c34');
  const white = material('#fafaf8');
  const lower = material('#4c5560');
  const hips = joint(root,'hips',0,0.76,0);
  const spine = joint(hips,'spine',0,0.06,0);
  const neck = joint(spine,'neck',0,0.59,0);
  oval(neck,skin,0,.018,0,.165,.225,.158);
  const head = joint(neck,'head',0,0.04,0);
  const headSize = clamp(config.headScale ?? 1,0.8,1.2);
  const bodySize = clamp(config.bodyScale ?? 1,0.8,1.2);
  head.scale.setScalar(headSize);
  spine.scale.set(bodySize,1,bodySize);
  head.scale.x /= bodySize;
  head.scale.z /= bodySize;
  const dress = config.outfit === 'dress';
  const jacket = config.outfit === 'jacket';
  profile(spine,cloth,[
    [-0.14,0,0],[-0.13,dress?.47:.34,dress?.33:.26],[0.02,dress?.43:.35,.27],
    [.21,.31,.23],[.41,.35,.25],[.48,.34,.23],[.54,.26,.18],[.57,0,0],
  ]);
  profile(spine,trim,[[.46,.23,.18],[.5,.24,.205],[.6,.235,.19],[.65,.21,.18],[.65,0,0]]);
  if (jacket) {
    for (const [,sign] of sides) {
      const lapel = oval(spine,trim,sign*.106,.35,.228,.077,.19,.033);
      lapel.rotation.z = -sign*.35;
    }
    for (const y of [.1,.19,.28]) oval(spine,ink,0,y,.255,.023,.023,.018);
  }
  const eyes = [], locks = [];
  const face = group(head,'face',0,.63,0);
  profile(face,skin,[
    [-.62,0,0,0,.14],[-.59,.24,.26,0,.13],[-.53,.44,.4,0,.09],
    [-.43,.58,.51,0,.055],[-.29,.68,.6,0,.02],[-.11,.72,.65],
    [.1,.725,.64],[.36,.62,.55],[.54,.45,.39],[.64,0,0],
  ]);
  oval(face,hair,0,.105,-.115,.78,.705,.678);
  const style = config.hairStyle ?? 'short';
  for (const [side,sign] of sides) {
    const thigh = joint(hips,side+'UpperLeg',sign*.163,0,0);
    const shin = joint(thigh,side+'LowerLeg',0,-.312,0);
    const foot = joint(shin,side+'Foot',0,-.296,0);
    oval(thigh,lower,0,-.13,0,.151,.239,.146);
    oval(shin,trim,0,-.132,0,.121,.219,.113);
    profile(foot,lower,[[-.152,0,0],[-.152,.143,.2,0,.055],[-.12,.163,.223,0,.06],
      [-.035,.16,.221,0,.054],[.034,.13,.162,0,.018],[.105,.127,.132],[.109,0,0]]);
    const arm = joint(spine,side+'UpperArm',sign*.317,.435,0);
    const forearm = joint(arm,side+'LowerArm',0,-.273,0);
    const hand = joint(forearm,side+'Hand',0,-.24,0);
    oval(arm,cloth,0,-.097,0,.158,.227,.156);
    oval(forearm,cloth,0,-.08,0,.135,.186,.14);
    profile(forearm,trim,[[-.24,0,0],[-.236,.118,.114],[-.17,.127,.123],[-.166,0,0]]);
    oval(hand,skin,0,-.068,0,.106,.13,.098);
    oval(hand,skin,-sign*.075,-.04,.055,.048,.077,.045);
    const eye = group(face,side+'Eye',sign*.29,-.177,.587);
    eye.rotation.y = sign*.36;
    oval(eye,ink,0,0,0,.075,.117,.033);
    oval(eye,white,-.018,.043,.031,.021,.025,.008);
    const brow = oval(face,hair,sign*.285,.024,.609,.089,.019,.018);
    eyes.push({eye,brow,sign});
    oval(face,skin,sign*.69,-.19,-.005,.106,.141,.099);
    const length = style==='long' ? 1.08 : style==='bob' ? .69 : .42;
    const lock = group(face,side+'Hair',sign*.61,.258,-.135);
    profile(lock,hair,[[-length,.014,.018,sign*.095,-.12],[-length*.87,.094,.151,sign*.11,-.08],
      [-length*.49,.153,.268,sign*.03,.045],[-.02,.164,.275,0,.115],[.26,.046,.09,-sign*.11,.045]]);
    locks.push({lock,sign});
  }
  for (let i=-2;i<=2;i++) {
    const x=i*.222;
    const fringe=profile(face,hair,[
      [-.28,.006,.008,-.135,.118],[-.21,.084,.04,-.075,.114],[-.11,.164,.092,-.034,.104],
      [.048,.207,.141,0,.05],[.21,.174,.155,.025,-.062],[.305,.116,.103,.023,-.155],[.35,.01,.01,0,-.26],
    ],x,.401+Math.abs(i)*.028,.5-Math.abs(i)*.062);
    fringe.rotation.y=i*.285;
  }
  const mouth=oval(face,ink,0,-.39,.598,.06,.014,.012);
  return {root,bones,eyes,locks,mouth};
}

function poseAt(action, t) {
  const running = action === 'run';
  const moving = running || action === 'walk';
  const phase = t * (running ? 12 : 7.5);
  const stride = moving ? Math.sin(phase) * (running ? .93 : .57) : 0;
  const beat = Math.sin(t * 4.8);
  const breath = Math.sin(t * 2.2);
  const pose = {
    head:[.025 * breath,.06 * Math.sin(t * 1.2),.03 * Math.sin(t * 1.7)],
    spine:[running ? .16 : .025 * breath,0,.025 * Math.sin(t * 1.35)],
    lift: moving ? (running ? .095 : .045) * Math.sin(phase) ** 2 : 0,
  };
  for (const [side,sign] of sides) {
    pose[side+'UpperArm'] = [-stride*sign,0,sign*(.25+.04*Math.sin(t*2))];
    pose[side+'LowerArm'] = [running ? -1.05 : -.13,0,0];
    pose[side+'UpperLeg'] = [stride*sign,0,sign*.02];
    pose[side+'LowerLeg'] = [Math.max(0,stride*sign)*.8,0,0];
    pose[side+'Foot'] = [Math.min(0,stride*sign)*.34,0,0];
  }
  switch (action) {
    case 'wave':
      pose.leftUpperArm = [-.64,0,1.78];
      pose.leftLowerArm = [-.23,0,1.08+.44*Math.sin(t*7)];
      pose.leftHand = [0,.24*beat,.38*Math.sin(t*7-.59)];
      pose.head[2] = .12;
      break;
    case 'jump':
    case 'celebrate': {
      const rise = Math.max(0,Math.sin(t*(action==='jump'?4.3:6.2)));
      pose.lift = .31*rise;
      for (const [side,sign] of sides) {
        pose[side+'UpperArm'] = [-.52,0,sign*(1.5+.88*rise)];
        pose[side+'LowerArm'] = [-.54,0,sign*.26];
        pose[side+'LowerLeg'][0] = rise*.87;
      }
      pose.head[0] = -.12 * rise;
      break;
    }
    case 'dance':
      pose.spine = [.055,.22*beat,.14*beat];
      pose.head = [.14*Math.cos(t*4.8),-.14*beat,.08*beat];
      pose.lift = .058*beat*beat;
      for (const [side,sign] of sides) {
        pose[side+'UpperArm'] = [-.68,0,sign*1.04+beat*.72];
        pose[side+'LowerArm'] = [-.91,0,sign*.7];
        pose[side+'UpperLeg'][0] = -.48*Math.max(0,sign*beat);
      }
      break;
    case 'music':
      pose.spine=[0,.08*beat,.085*beat];
      pose.head=[.07*beat,.12*breath,.14*beat];
      for (const [side,sign] of sides) {
        pose[side+'UpperArm']=[-.2,0,sign*1.13];
        pose[side+'LowerArm']=[-.35,0,sign*1.55];
      }
      break;
    case 'sleep':
      pose.head = [.24+.045*breath,0,.26];
      pose.spine = [.14,0,.055];
      pose.leftUpperArm = pose.rightUpperArm = [-1,0,0];
      pose.leftLowerArm = [-1.5,0,-.68];
      pose.rightLowerArm = [-1.5,0,.68];
      break;
    case 'think':
      pose.head = [.09,-.22,.13+.05*breath];
      pose.rightUpperArm = [-.91,0,.05];
      pose.rightLowerArm = [-2.04,0,.61];
      pose.leftUpperArm = [-.77,0,-.12];
      pose.leftLowerArm = [-.49,0,-1.13];
      break;
    case 'draw':
      pose.head=[.12+.08*Math.sin(t*3),-.12,.075*breath];
      pose.spine=[.09,.08*beat,0];
      pose.rightUpperArm=[-1.21+.3*breath,.18*beat,-.21];
      pose.rightLowerArm=[-.56+.26*beat,.24*breath,.31*Math.cos(t*3)];
      pose.rightHand=[.12*beat,.27*beat,.3*Math.sin(t*8)];
      pose.leftUpperArm=[-.55,0,.16];
      pose.leftLowerArm=[-.72,0,-.28];
      break;
    case 'write':
      pose.head=[.32+.03*beat,.065*breath,-.07];
      pose.spine=[.16,-.07,0];
      pose.leftUpperArm=[-.76,0,.19];
      pose.leftLowerArm=[-.95,0,-.25];
      pose.rightUpperArm=[-.69,.14*breath,-.11];
      pose.rightLowerArm=[-1.14+.05*beat,0,.6+.12*Math.sin(4*t)];
      pose.rightHand=[.18*Math.sin(t*16),.14*beat,.13*beat];
      break;
    case 'work':
      pose.head = [.21+.035*beat,.09*breath,0];
      pose.spine = [.08,0,0];
      for (const [side,sign] of sides) {
        pose[side+'UpperArm'] = [-.81,0,sign*.08];
        pose[side+'LowerArm'] = [-.81+.19*Math.sin(t*9+sign*1.6),0,-sign*.42];
        pose[side+'Hand'] = [.12*beat,.11*beat,.22*beat];
      }
      break;
    case 'film':
      pose.head = [.07,.18*breath,-.06];
      pose.leftUpperArm = pose.rightUpperArm = [-1.35,0,0];
      pose.leftLowerArm = [-1.03,0,-.47];
      pose.rightLowerArm = [-1.03,0,.47];
      break;
    case 'sad':
      pose.head = [.34,.16*breath,-.075];
      pose.spine = [.13,0,0];
      pose.leftUpperArm = pose.rightUpperArm = [-.33,0,0];
      pose.leftLowerArm = [-.3,0,-.62];
      pose.rightLowerArm = [-.3,0,.62];
      break;
    case 'attention':
      pose.rightUpperArm = [-1.05,0,-1.23];
      pose.rightLowerArm = [-1,0,-1.16];
      pose.head[2] = -.085*beat;
      pose.lift = .09 * Math.max(0,Math.sin(t*6));
      break;
    case 'pat':
    case 'land': {
      const pulse = Math.sin(Math.min(1,t/(action==='land'?.41:.86))*Math.PI);
      pose.head = [.25*pulse,0,.14*pulse*beat];
      pose.spine = [.09*pulse,0,0];
      pose.lift = -.11*pulse;
      for (const [side] of sides) {
        pose[side+'UpperLeg'][0] = -.62*pulse;
        pose[side+'LowerLeg'][0] = 1.16*pulse;
      }
      break;
    }
    case 'drag':
      pose.head[2] = -.09*beat;
      pose.spine[2] = .1*beat;
      pose.leftUpperArm = [-.37,0,1.29+beat*.24];
      pose.rightUpperArm = [-.42,0,-1.29+beat*.24];
      pose.leftUpperLeg[0] = .39*beat;
      pose.rightUpperLeg[0] = -.39*beat;
      pose.lift = .12;
      break;
    case 'stretch':
      pose.spine[2] = .13*breath;
      pose.head[0] = -.18;
      for (const [side,sign] of sides) {
        pose[side+'UpperArm'] = [-.92,0,sign*(2.32+.15*breath)];
        pose[side+'LowerArm'] = [-.63,0,sign*.21];
      }
      break;
  }
  return pose;
}

function faceAt(rig,t,action,input) {
  const expression = input.expression || 'neutral';
  const sleepy = expression==='sleepy' || action==='sleep';
  const happy = expression==='happy' || ['pat','celebrate','dance'].includes(action);
  const sad = expression==='sad' || action==='sad';
  const blink = input.blink ?? Math.max(0,1-Math.abs((t%3.67)-2.87)*10);
  const surprised = expression==='surprised' || action==='attention';
  for (const {eye,brow,sign} of rig.eyes) {
    const closed = sleepy || (expression==='wink' && sign===1);
    eye.scale.y = closed ? .11 : Math.max(.11,(1-blink)*(happy?.67:surprised?1.28:1));
    eye.position.x = sign*.29 + .033*clamp(input.gazeX ?? 0,-1,1);
    eye.position.y = -.177 - .036*clamp(input.gazeY ?? 0,-1,1);
    brow.rotation.z = sign*(sad?-.4:expression==='angry'?.49:.04);
    brow.position.y = surprised?.081:happy?.055:.024;
  }
  for (const {lock,sign} of rig.locks) lock.rotation.z = .045*Math.sin(2.6*t+sign*.6);
  if (rig.mouth) {
    rig.mouth.scale.y = .013 + .074*clamp(input.mouth ?? (surprised?.88:happy?.37:0));
    rig.mouth.scale.x = surprised?.041:happy?.088:.059;
  }
}

function dispose(root) {
  const resources = new Set();
  root.traverse(object => {
    if (object.geometry) resources.add(object.geometry);
    if (object.skeleton) resources.add(object.skeleton);
    const materials = Array.isArray(object.material) ? object.material : [object.material];
    for (const mat of materials) {
      if (!mat) continue;
      resources.add(mat);
      for (const value of Object.values(mat)) if (value?.isTexture) resources.add(value);
    }
  });
  for (const item of resources) {
    item.dispose();
    item.image?.close?.();
  }
}

export class Pet3D {
  constructor(canvas,config={}) {
    this.canvas=canvas;
    this.config=config;
    this.renderer=new T.WebGLRenderer({canvas,alpha:true,antialias:true,preserveDrawingBuffer:true});
    this.renderer.setClearColor(0,0);
    this.scene=new T.Scene();
    this.camera=new T.OrthographicCamera(-1,1,3,0,.01,40);
    this.camera.position.z=8;
    this.pivot=group(this.scene,'stage');
    this.scene.add(new T.HemisphereLight(0xfff8ed,0xd3e0f1,1.87));
    const key=new T.DirectionalLight(0xfff4df,1.98);
    key.position.set(-3,5,5);
    const rim=new T.DirectionalLight(0xd7ecff,2.4);
    rim.position.set(2,3,-4);
    this.scene.add(key,rim);
    if (config.modelUrl) {
      this.request=new AbortController();
      this.ready=import('./pet-rig.js').then(({loadRig})=>loadRig(config,this.request.signal)).then(rig=>{
        if (this.disposed) dispose(rig.root);
        else this.install(rig);
        return this;
      });
    } else {
      this.install(mannequin(config));
      this.ready=Promise.resolve(this);
    }
  }
  install(rig) {
    this.rig=rig;
    this.pivot.add(rig.root);
    this.rest=new Map(Object.values(rig.bones).map(bone=>[bone,bone.quaternion.clone()]));
  }
  render(seconds,input={}) {
    if(this.disposed || !this.rig) return;
    const {width,height}=this.canvas;
    if(!width||!height) return;
    if(this.width!==width||this.height!==height) {
      this.width=width; this.height=height;
      this.renderer.setSize(width,height,false);
      const h=Math.max(3.65,2.43*height/width);
      Object.assign(this.camera,{left:-h*width/height/2,right:h*width/height/2,top:h*.92,bottom:-h*.08});
      this.camera.updateProjectionMatrix();
    }
    const t=input.actionTime ?? seconds;
    const action=input.action ?? 'idle';
    const strength=clamp(input.intensity ?? 1);
    const pose=poseAt(action,t);
    this.pivot.position.y = pose.lift * strength;
    pose.head[0] += .13*clamp(input.gazeY ?? 0,-1,1);
    pose.head[1] += .19*clamp(input.gazeX ?? 0,-1,1);
    faceAt(this.rig,seconds,action,input);
    this.pivot.rotation.y=(input.yaw ?? (input.facing ?? 0)*.96)+(this.config.yawOffset ?? 0);
    this.pivot.scale.setScalar(clamp(this.config.modelScale ?? 1,.8,1.15));
    for(const [name,bone] of Object.entries(this.rig.bones)) {
      const [x,y,z]=pose[name] ?? [0,0,0];
      bone.quaternion.copy(this.rest.get(bone)).multiply(new T.Quaternion().setFromEuler(new T.Euler(x*strength,y*strength,z*strength)));
    }
    this.rig.expression?.(input,seconds);
    this.renderer.render(this.scene,this.camera);
  }
  destroy() {
    if(this.disposed) return;
    this.disposed=true;
    this.request?.abort();
    dispose(this.scene);
    this.renderer.dispose();
  }
}
