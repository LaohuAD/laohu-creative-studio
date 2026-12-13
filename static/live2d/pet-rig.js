import * as T from '../vendor/js/three-0.160.0.module.js';
import {GLTFLoader} from './pet-model.js';

// Resolve humanoid names once at load time. Explicit bindings win over aliases.
const names = {hips:['hips','pelvis'],spine:['spine','chest'],neck:['neck'],head:['head']};
for (const side of ['left','right']) {
    for (const [slot,alias] of Object.entries({UpperArm:'arm',LowerArm:'forearm',Hand:'hand',
        UpperLeg:'upleg',LowerLeg:'leg',Foot:'foot'})) {
        names[side+slot]=[side+slot.toLowerCase(),side+alias,side[0]+slot.toLowerCase(),side[0]+alias];
    }
}
const normalize=name=>name.toLowerCase().replace(/[^a-z0-9]/g,'').replace(/^(mixamorig\d*|jbip|armature)/,'');

export async function loadRig({modelUrl,boneMap={}},signal) {
    const url=new URL(modelUrl,location.href);
    if (url.origin!==location.origin || !/^\/api\/materials\/mat_[\w-]+$/.test(url.pathname)) throw Error('仅支持本机素材库中的 GLB');
    const res=await fetch(url,{redirect:'error',signal});
    if (!res.ok) throw Error('桌宠模型读取失败，请核对素材编号');
    const buffer=await res.arrayBuffer();
    const header=new DataView(buffer);
    if (buffer.byteLength>67108864 || buffer.byteLength<20 || header.getUint32(0,true)!==0x46546c67 ||
        header.getUint32(4,true)!==2 || header.getUint32(8,true)!==buffer.byteLength ||
        header.getUint32(12,true)>8388608 || header.getUint32(16,true)!==0x4e4f534a) throw Error('需要内嵌资源的 GLB 2.0');
    const doc=JSON.parse(new TextDecoder().decode(new Uint8Array(buffer,20,header.getUint32(12,true))));
    if ([...(doc.buffers||[]),...(doc.images||[])].some(file=>'uri' in file)) throw Error('模型贴图和缓冲区需内嵌');
    const manager=new T.LoadingManager();
    manager.setURLModifier(value=>{
        if (!value.startsWith('blob:'+location.origin+'/')) throw Error('不支持模型中的外部资源');
        return value;
    });
    const gltf=await new GLTFLoader(manager).parseAsync(buffer,'');
    const scene=gltf.scene;
    const root=new T.Group(), bones={},nodes=new Map(),aliases=new Map(),morphs=[];
    root.add(scene);
    scene.traverse(node=>{
        if (node.isCamera || node.isLight) node.visible=false;
        if (node.name) {
            nodes.set(node.name,node);
            if(node.userData.name) nodes.set(node.userData.name,node);
            const key=normalize(node.name);
            if(!aliases.has(key)||node.isBone) aliases.set(key,node);
        }
        if(node.morphTargetInfluences && node.morphTargetDictionary) morphs.push(node);
    });
    const humanoid=doc.extensions?.VRMC_vrm?.humanoid?.humanBones;
    for (const [key,matches] of Object.entries(names)) {
        let node;
        if (boneMap[key]) {
            node=nodes.get(boneMap[key]);
            if (!node) throw Error('缺少映射关节 '+key);
        } else {
            const joint=humanoid?.[key]?.node;
            if (Number.isInteger(joint)) node=await gltf.parser.getDependency('node',joint);
            node??=matches.map(n=>aliases.get(n)).find(Boolean);
        }
        if (node) bones[key]=node;
    }
    if (!Object.keys(bones).length) throw Error('未识别到可动关节，请在 pet.boneMap 中指定骨骼名称');
    const bounds=new T.Box3().setFromObject(scene,true);
    const size=bounds.getSize(new T.Vector3()), center=bounds.getCenter(new T.Vector3());
    const scale=Math.min(2.93/size.y,2.3/size.x);
    if (!(scale>0 && Number.isFinite(scale))) throw Error('模型缺少有效网格');
    // Keep the pivot on the floor even when the asset was authored off-center.
    const mount=new T.Group();
    mount.add(scene);
    root.add(mount);
    mount.scale.setScalar(scale);
    mount.position.set(-center.x*scale,-bounds.min.y*scale,-center.z*scale);
    const bindings=[];
    for (const target of morphs) {
        for (const [key,index] of Object.entries(target.morphTargetDictionary)) {
            const id=normalize(key);
            const channel=/^(blink|blinkleft|blinkright|eyeblinkleft|eyeblinkright|blinkl|blinkr)$/.test(id)?'blink':
                /^(aa|a|mouthopen|jawopen|visemeaa)$/.test(id)?'mouth':
                /^(happy|joy|smile|mouthsmileleft|mouthsmileright)$/.test(id)?'happy':
                /^(angry|sad|surprised|sleepy)$/.test(id)?id:null;
            if(channel) bindings.push({target,index,channel});
        }
    }
    function expression(input,time) {
        const phase=time%4.7;
        const blink=input.blink??Math.max(0,1-Math.abs(phase-4.4)/.1);
        for(const {target,index,channel} of bindings) {
            const value=channel==='mouth'?input.mouth||0:channel==='blink'?blink:
                input.expression===channel?input.intensity??1:0;
            target.morphTargetInfluences[index]=Math.min(1,Math.max(0,value));
        }
    }
    return {root,bones,expression,eyes:[],locks:[],external:true};
}

